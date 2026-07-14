#!/usr/bin/env bash
# Pipeline re-translate + polish có quality gate cho "Truyện Người Hồi Quy Tu Chân"
# Chỉ bộ này — bulk ch11-848 chỉ khi batch1 pass ≥60%.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

STORY_ID="1a1af87a-e85e-476f-87b7-1aeac2dadb1d"
PYTHON="${ROOT}/viterbox/venv/bin/python"
OLLAMA="${OLLAMA_URL:-http://127.0.0.1:11434}"
LOG_DIR="/tmp/betterbox-regressor"
PASS_THRESHOLD="${PASS_THRESHOLD:-0.6}"
BATCH1_FROM=1
BATCH1_TO=10
SKIP_PREPARE="${SKIP_PREPARE:-0}"

mkdir -p "$LOG_DIR"

if [[ "$SKIP_PREPARE" != "1" ]]; then
  echo "[PREPARE] context repair + reset pilot ch${BATCH1_FROM}-${BATCH1_TO}"
  PREP_ARGS=(--ollama-url "$OLLAMA" prepare --from-chapter "$BATCH1_FROM" --to-chapter "$BATCH1_TO")
  if [[ "${SKIP_CHAR_MAP:-0}" == "1" ]]; then
    PREP_ARGS+=(--skip-char-map)
  fi
  "$PYTHON" scripts/story_pipeline/regressor_quality_pilot.py "${PREP_ARGS[@]}"
fi

worker_log="$LOG_DIR/polish-worker.log"
echo "[WORKER] starting polish_worker (strict QA) -> $worker_log"
PYTHONUNBUFFERED=1 "$PYTHON" -u scripts/story_pipeline/polish_worker.py \
  --workers 1 \
  --story-id "$STORY_ID" \
  --quality-gate strict \
  --term-fix-pass auto \
  --editor-pass sample \
  --auto-quality-repair \
  --num-ctx 16384 \
  --ollama-url "$OLLAMA" \
  >> "$worker_log" 2>&1 &
WORKER_PID=$!
echo "[WORKER] pid=$WORKER_PID"

cleanup() {
  kill "$WORKER_PID" 2>/dev/null || true
}
trap cleanup EXIT

batch1_log="$LOG_DIR/batch1-ch1-10-translate.log"
echo "[BATCH1] translate+enqueue polish ch${BATCH1_FROM}-${BATCH1_TO} -> $batch1_log"
PYTHONUNBUFFERED=1 "$PYTHON" -u scripts/story_pipeline/translate_chapters_from_db.py \
  --story-id "$STORY_ID" \
  --from-chapter "$BATCH1_FROM" --to-chapter "$BATCH1_TO" \
  --overwrite-translation --overwrite-polish \
  --post-translate queue \
  --num-ctx 16384 \
  --prompt-profile full \
  --limit 0 \
  --stop-on-error \
  --ollama-url "$OLLAMA" \
  2>&1 | tee "$batch1_log"

echo "[WAIT] polish jobs for ch${BATCH1_FROM}-${BATCH1_TO} ..."
for _ in $(seq 1 360); do
  pending=$("$PYTHON" - <<PY
import psycopg
from psycopg.rows import dict_row
sid="$STORY_ID"
conn=psycopg.connect("postgresql://betterbox:betterbox@127.0.0.1:54329/betterbox_story", row_factory=dict_row)
row=conn.execute("""
SELECT COUNT(*)::int n FROM story_jobs j
JOIN chapters c ON c.id=j.chapter_id
WHERE j.story_id=%s::uuid AND j.job_type='polish_chapter'
  AND j.status IN ('pending','running')
  AND c.chapter_number BETWEEN %s AND %s
""", (sid, $BATCH1_FROM, $BATCH1_TO)).fetchone()
print(row['n'])
PY
)
  if [[ "$pending" -eq 0 ]]; then
    echo "[WAIT] batch1 polish queue empty"
    break
  fi
  echo "[WAIT] pending polish jobs: $pending"
  sleep 30
done

audit_log="$LOG_DIR/batch1-audit-summary.json"
echo "[AUDIT] ch${BATCH1_FROM}-${BATCH1_TO} ..."
"$PYTHON" scripts/story_pipeline/quality_audit.py \
  --story-id "$STORY_ID" \
  --from-chapter "$BATCH1_FROM" --to-chapter "$BATCH1_TO" \
  --tiers 0,1,2 \
  --judge-sample 3 \
  --editor-review off \
  --arc-review off \
  --dry-run \
  --ollama-url "$OLLAMA" \
  > "$audit_log" 2>&1

pass_rate=$("$PYTHON" - <<PY
import json, re
text=open("$audit_log").read()
m=re.search(r'\{[\s\S]*\}\s*$', text)
if not m:
    print(0); raise SystemExit
d=json.loads(m.group())
audited=d.get('audited',0) or 0
passed=d.get('passed',0) or 0
print(passed/audited if audited else 0)
print(f"audited={audited} passed={passed} failed={d.get('failed',0)}", file=__import__('sys').stderr)
PY
)

echo "[AUDIT] pass_rate=$pass_rate threshold=$PASS_THRESHOLD"
if awk "BEGIN {exit !($pass_rate >= $PASS_THRESHOLD)}"; then
  echo "[OK] Batch1 passed — bulk retranslate ch11-848 (worker stays up)"
  trap - EXIT
  FROM_CHAPTER=11 TO_CHAPTER=848 SKIP_CHAR_MAP=0 \
    bash "$ROOT/scripts/run_regressor_retranslate.sh" \
    2>&1 | tee "$LOG_DIR/full-retranslate.log"
  echo "[WAIT] remaining polish jobs ..."
  while true; do
    pending=$("$PYTHON" - <<PY
import psycopg
from psycopg.rows import dict_row
conn=psycopg.connect("postgresql://betterbox:betterbox@127.0.0.1:54329/betterbox_story", row_factory=dict_row)
row=conn.execute("""
SELECT COUNT(*)::int n FROM story_jobs
WHERE story_id=%s::uuid AND job_type='polish_chapter' AND status IN ('pending','running')
""", ("$STORY_ID",)).fetchone()
print(row['n'])
PY
)
    [[ "$pending" -eq 0 ]] && break
    echo "[WAIT] pending=$pending"
    sleep 60
  done
  kill "$WORKER_PID" 2>/dev/null || true
  echo "[DONE] full pipeline complete"
else
  echo "[STOP] Batch1 below threshold — xem $audit_log và $worker_log"
  exit 1
fi
