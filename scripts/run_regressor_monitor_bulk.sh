#!/usr/bin/env bash
# Chờ pilot ch1-10 xong → audit → nếu pass ≥ threshold thì bulk ch11-848 (worker phải đang chạy).
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

STORY_ID="1a1af87a-e85e-476f-87b7-1aeac2dadb1d"
PYTHON="${ROOT}/viterbox/venv/bin/python"
OLLAMA="${OLLAMA_URL:-http://127.0.0.1:11434}"
LOG_DIR="${LOG_DIR:-/tmp/betterbox-regressor}"
FROM_CH="${FROM_CHAPTER:-1}"
TO_CH="${TO_CHAPTER:-10}"
PASS_THRESHOLD="${PASS_THRESHOLD:-0.6}"
BULK_FROM="${BULK_FROM_CHAPTER:-11}"
BULK_TO="${BULK_TO_CHAPTER:-848}"

mkdir -p "$LOG_DIR"
exec >>"$LOG_DIR/monitor.log" 2>&1
echo "[MONITOR] start $(date -Iseconds) pilot=${FROM_CH}-${TO_CH} threshold=${PASS_THRESHOLD}"

wait_pilot_queue() {
  for i in $(seq 1 720); do
    pending=$("$PYTHON" - <<PY
import psycopg
from psycopg.rows import dict_row
conn=psycopg.connect("postgresql://betterbox:betterbox@127.0.0.1:54329/betterbox_story", row_factory=dict_row)
row=conn.execute("""
SELECT COUNT(*)::int n FROM story_jobs j
JOIN chapters c ON c.id=j.chapter_id
WHERE j.story_id=%s::uuid AND j.job_type='polish_chapter'
  AND j.status IN ('pending','running')
  AND c.chapter_number BETWEEN %s AND %s
""", ("$STORY_ID", $FROM_CH, $TO_CH)).fetchone()
print(row["n"])
PY
)
    polished=$("$PYTHON" - <<PY
import psycopg
from psycopg.rows import dict_row
conn=psycopg.connect("postgresql://betterbox:betterbox@127.0.0.1:54329/betterbox_story", row_factory=dict_row)
row=conn.execute("""
SELECT COUNT(*)::int n FROM chapters
WHERE story_id=%s::uuid AND chapter_number BETWEEN %s AND %s AND is_polished = TRUE
""", ("$STORY_ID", $FROM_CH, $TO_CH)).fetchone()
print(row["n"])
PY
)
    echo "[MONITOR] $(date -Iseconds) pending=${pending} polished=${polished}/${TO_CH}"
    if [[ "$pending" -eq 0 && "$polished" -ge $((TO_CH - FROM_CH + 1)) ]]; then
      return 0
    fi
    sleep 60
  done
  echo "[MONITOR] timeout waiting pilot queue"
  return 1
}

wait_pilot_queue

audit_log="$LOG_DIR/pilot-audit-ch${FROM_CH}-${TO_CH}.json"
echo "[AUDIT] ch${FROM_CH}-${TO_CH} -> $audit_log"
"$PYTHON" scripts/story_pipeline/quality_audit.py \
  --story-id "$STORY_ID" \
  --from-chapter "$FROM_CH" --to-chapter "$TO_CH" \
  --tiers 0,1,2 \
  --judge-sample 3 \
  --editor-review off \
  --arc-review off \
  --dry-run \
  --ollama-url "$OLLAMA" \
  > "$audit_log" 2>&1 || true

pass_rate=$("$PYTHON" - <<PY
import json, re, sys
text=open("$audit_log").read()
m=re.search(r'\{[\s\S]*\}\s*$', text)
if not m:
    print(0); sys.exit(0)
d=json.loads(m.group())
audited=d.get("audited",0) or 0
passed=d.get("passed",0) or 0
rate=passed/audited if audited else 0
print(rate)
print(f"audited={audited} passed={passed} failed={d.get('failed',0)}", file=sys.stderr)
PY
)

echo "[AUDIT] pass_rate=${pass_rate} threshold=${PASS_THRESHOLD}"
if awk "BEGIN {exit !($pass_rate >= $PASS_THRESHOLD)}"; then
  echo "[BULK] pilot passed — enqueue retranslate ch${BULK_FROM}-${BULK_TO}"
  "$PYTHON" - <<PY
from story_db.story_pipeline_db import repository as repo
repo.update_story_metadata("$STORY_ID", {
    "quality_pilot_status": "passed",
    "quality_pilot_pass_rate": float("$pass_rate"),
    "quality_pilot_from": $BULK_FROM,
    "quality_pilot_to": $BULK_TO,
})
print("[BULK] metadata updated pilot range -> ${BULK_FROM}-${BULK_TO}")
PY
  FROM_CHAPTER="$BULK_FROM" TO_CHAPTER="$BULK_TO" SKIP_CHAR_MAP="${SKIP_CHAR_MAP:-1}" \
    bash "$ROOT/scripts/run_regressor_retranslate.sh"
  echo "[BULK] done $(date -Iseconds)"
else
  echo "[STOP] pilot below threshold — xem $audit_log và $LOG_DIR/polish-worker.log"
  exit 1
fi
