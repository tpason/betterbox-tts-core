#!/usr/bin/env bash
# Regressor — một lệnh: prepare → worker → pilot audit → bulk ch11-848 → chờ xong → báo cáo.
#
# Usage:
#   bash scripts/run_regressor_full_auto.sh
#   SKIP_PREPARE=1 bash scripts/run_regressor_full_auto.sh   # giữ context, chỉ restart orchestrator
#   PASS_THRESHOLD=0.6 bash scripts/run_regressor_full_auto.sh
#
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

STORY_ID="1a1af87a-e85e-476f-87b7-1aeac2dadb1d"
PYTHON="${ROOT}/viterbox/venv/bin/python"
OLLAMA="${OLLAMA_URL:-http://127.0.0.1:11434}"
LOG_DIR="${LOG_DIR:-/tmp/betterbox-regressor}"
PILOT_FROM="${PILOT_FROM:-1}"
PILOT_TO="${PILOT_TO:-10}"
BULK_FROM="${BULK_FROM:-11}"
BULK_TO="${BULK_TO:-848}"
PASS_THRESHOLD="${PASS_THRESHOLD:-0.6}"
IMPROVE_ON_FAIL="${IMPROVE_ON_FAIL:-1}"

mkdir -p "$LOG_DIR"
ORCH_LOG="$LOG_DIR/orchestrator.log"
WORKER_LOG="$LOG_DIR/polish-worker.log"
PID_FILE="$LOG_DIR/regressor-auto.pids"

log() { echo "[ORCH] $(date -Iseconds) $*" | tee -a "$ORCH_LOG"; }

stop_existing() {
  if [[ -f "$PID_FILE" ]]; then
    while read -r pid role; do
      if kill -0 "$pid" 2>/dev/null; then
        log "stop $role pid=$pid"
        kill "$pid" 2>/dev/null || true
      fi
    done < "$PID_FILE"
    rm -f "$PID_FILE"
  fi
  pkill -f "polish_worker.py.*${STORY_ID}" 2>/dev/null || true
  pkill -f "run_regressor_monitor_bulk.sh" 2>/dev/null || true
  sleep 2
}

db_pending_polish() {
  local from_ch="$1" to_ch="$2"
  "$PYTHON" - <<PY
import psycopg
from psycopg.rows import dict_row
conn=psycopg.connect("postgresql://betterbox:betterbox@127.0.0.1:54329/betterbox_story", row_factory=dict_row)
row=conn.execute("""
SELECT COUNT(*)::int n FROM story_jobs j
JOIN chapters c ON c.id=j.chapter_id
WHERE j.story_id=%s::uuid AND j.job_type='polish_chapter'
  AND j.status IN ('pending','running')
  AND c.chapter_number BETWEEN %s AND %s
""", ("$STORY_ID", $from_ch, $to_ch)).fetchone()
print(row["n"])
PY
}

db_polished_count() {
  local from_ch="$1" to_ch="$2"
  "$PYTHON" - <<PY
import psycopg
from psycopg.rows import dict_row
conn=psycopg.connect("postgresql://betterbox:betterbox@127.0.0.1:54329/betterbox_story", row_factory=dict_row)
row=conn.execute("""
SELECT COUNT(*)::int n FROM chapters
WHERE story_id=%s::uuid AND chapter_number BETWEEN %s AND %s AND is_polished = TRUE
""", ("$STORY_ID", $from_ch, $to_ch)).fetchone()
print(row["n"])
PY
}

run_audit() {
  local from_ch="$1" to_ch="$2" out="$3"
  log "audit ch${from_ch}-${to_ch} -> $out"
  "$PYTHON" scripts/story_pipeline/quality_audit.py \
    --story-id "$STORY_ID" \
    --from-chapter "$from_ch" --to-chapter "$to_ch" \
    --tiers 0,1,2 \
    --judge-sample "${JUDGE_SAMPLE:-3}" \
    --editor-review off \
    --arc-review off \
    --dry-run \
    --ollama-url "$OLLAMA" \
    > "$out" 2>&1 || true
}

audit_pass_rate() {
  local file="$1"
  "$PYTHON" - <<PY
import json, re, sys
text=open("$file").read()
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
}

wait_range() {
  local from_ch="$1" to_ch="$2" label="$3"
  local need=$((to_ch - from_ch + 1))
  local stalled_polls=0
  local last_polished=-1
  for _ in $(seq 1 1440); do
    pending=$(db_pending_polish "$from_ch" "$to_ch")
    polished=$(db_polished_count "$from_ch" "$to_ch")
    dead=$("$PYTHON" - <<PY
import psycopg
from psycopg.rows import dict_row
conn=psycopg.connect("postgresql://betterbox:betterbox@127.0.0.1:54329/betterbox_story", row_factory=dict_row)
row=conn.execute("""
SELECT COUNT(*)::int n FROM story_jobs j
JOIN chapters c ON c.id=j.chapter_id
WHERE j.story_id=%s::uuid AND j.job_type='polish_chapter'
  AND j.status='failed' AND j.attempts >= j.max_attempts
  AND c.chapter_number BETWEEN %s AND %s
""", ("$STORY_ID", $from_ch, $to_ch)).fetchone()
print(row["n"])
PY
)
    log "${label} pending=${pending} polished=${polished}/${need} dead_jobs=${dead}"
    health=$("$PYTHON" scripts/story_pipeline/pipeline_watchdog.py \
      --story-id "$STORY_ID" --from-chapter "$from_ch" --to-chapter "$to_ch" \
      --worker-log "$LOG_DIR/polish-worker.log" \
      --chapter-max-minutes "${POLISH_CHAPTER_MAX_MINUTES:-120}" 2>/dev/null || echo '{"anomalies":[]}')
    if echo "$health" | "$PYTHON" -c "import json,sys; d=json.load(sys.stdin); sys.exit(0 if not d.get('anomalies') else 1)" 2>/dev/null; then
      :
    else
      log "${label} WATCHDOG $(echo "$health" | "$PYTHON" -c "import json,sys; print('; '.join(json.load(sys.stdin).get('anomalies',[])))")"
      "$PYTHON" scripts/story_pipeline/pipeline_watchdog.py \
        --story-id "$STORY_ID" --from-chapter "$from_ch" --to-chapter "$to_ch" \
        --worker-log "$LOG_DIR/polish-worker.log" \
        --chapter-max-minutes "${POLISH_CHAPTER_MAX_MINUTES:-120}" --fail-stalled || true
      stalled_polls=$((stalled_polls + 5))
    fi
    if [[ "$pending" -eq 0 && "$polished" -ge "$need" ]]; then
      return 0
    fi
    if [[ "$dead" -gt 0 && "$polished" -eq "$last_polished" ]]; then
      stalled_polls=$((stalled_polls + 1))
      if [[ "$stalled_polls" -ge 30 ]]; then
        log "${label} STALL: ${dead} job(s) exhausted attempts, no progress 30min — abort"
        return 1
      fi
    else
      stalled_polls=0
    fi
    last_polished=$polished
    sleep 60
  done
  log "${label} TIMEOUT"
  return 1
}

start_verify() {
  log "start auto quality verify (no-repair) -> $LOG_DIR/quality-verdict.jsonl"
  PYTHONUNBUFFERED=1 "$PYTHON" -u scripts/story_pipeline/regressor_auto_verify.py \
    --from-chapter "$PILOT_FROM" --to-chapter "$PILOT_TO" \
    --ollama-url "$OLLAMA" --judge-sample 0 --pilot --no-repair --watch --interval 90 \
    >> "$LOG_DIR/verify.log" 2>&1 &
  echo "$! verify" >> "$PID_FILE"
}

start_watch() {
  log "start pipeline watch -> $LOG_DIR/watch.log"
  WATCH_INTERVAL_SECONDS="${WATCH_INTERVAL_SECONDS:-120}" \
    bash "$ROOT/scripts/run_regressor_watch.sh" >> "$LOG_DIR/watch.log" 2>&1 &
  echo "$! watch" >> "$PID_FILE"
}

start_worker() {
  log "start polish_worker -> $WORKER_LOG"
  : > "$WORKER_LOG"
  PYTHONUNBUFFERED=1 "$PYTHON" -u scripts/story_pipeline/polish_worker.py \
    --workers 1 \
    --story-id "$STORY_ID" \
    --claim-order fifo \
    --quality-gate strict \
    --term-fix-pass auto \
    --editor-pass sample \
    --auto-quality-repair \
    --auto-quality-loop \
    --quality-inline-retries 1 \
    --chapter-quality-retries 2 \
    --auto-enqueue-pending \
    --timeout 600 \
    --num-ctx 16384 \
    --ollama-url "$OLLAMA" \
    >> "$WORKER_LOG" 2>&1 &
  echo "$! worker" >> "$PID_FILE"
}

# --- main ---
: > "$ORCH_LOG"
: > "$PID_FILE"

if [[ "${RESTART:-1}" == "1" ]]; then
  stop_existing
fi

if [[ "${SKIP_PREPARE:-0}" != "1" ]]; then
  log "prepare pilot ch${PILOT_FROM}-${PILOT_TO}"
  PREP=(prepare --from-chapter "$PILOT_FROM" --to-chapter "$PILOT_TO")
  [[ "${SKIP_CHAR_MAP:-1}" == "1" ]] && PREP+=(--skip-char-map)
  "$PYTHON" scripts/story_pipeline/regressor_quality_pilot.py "${PREP[@]}"
fi

start_worker

start_verify
start_watch

log "wait pilot ch${PILOT_FROM}-${PILOT_TO}"
wait_range "$PILOT_FROM" "$PILOT_TO" "pilot"

PILOT_AUDIT="$LOG_DIR/pilot-audit-ch${PILOT_FROM}-${PILOT_TO}.json"
run_audit "$PILOT_FROM" "$PILOT_TO" "$PILOT_AUDIT"
pass_rate=$(audit_pass_rate "$PILOT_AUDIT")
log "pilot pass_rate=${pass_rate} threshold=${PASS_THRESHOLD}"

if ! awk "BEGIN {exit !($pass_rate >= $PASS_THRESHOLD)}"; then
  if [[ "$IMPROVE_ON_FAIL" == "1" ]]; then
    log "pilot below threshold — auto improve + re-run pilot once"
    "$PYTHON" scripts/story_pipeline/regressor_quality_pilot.py improve \
      --from-chapter "$PILOT_FROM" --to-chapter "$PILOT_TO" --repair || true
    "$PYTHON" scripts/story_pipeline/regressor_quality_pilot.py prepare \
      --from-chapter "$PILOT_FROM" --to-chapter "$PILOT_TO" --skip-char-map
    wait_range "$PILOT_FROM" "$PILOT_TO" "pilot-retry"
    run_audit "$PILOT_FROM" "$PILOT_TO" "$PILOT_AUDIT"
    pass_rate=$(audit_pass_rate "$PILOT_AUDIT")
    log "pilot retry pass_rate=${pass_rate}"
  fi
fi

if ! awk "BEGIN {exit !($pass_rate >= $PASS_THRESHOLD)}"; then
  log "STOP pilot failed — see $PILOT_AUDIT and $WORKER_LOG"
  "$PYTHON" scripts/story_pipeline/regressor_quality_pilot.py status | tee -a "$ORCH_LOG"
  exit 1
fi

log "pilot PASSED — bulk enqueue ch${BULK_FROM}-${BULK_TO}"
"$PYTHON" - <<PY
from story_db.story_pipeline_db import repository as repo
repo.update_story_metadata("$STORY_ID", {
    "quality_pilot_status": "passed",
    "quality_pilot_pass_rate": float("$pass_rate"),
    "quality_pilot_from": $BULK_FROM,
    "quality_pilot_to": $BULK_TO,
})
PY

FROM_CHAPTER="$BULK_FROM" TO_CHAPTER="$BULK_TO" SKIP_CHAR_MAP="${SKIP_CHAR_MAP:-1}" \
  bash "$ROOT/scripts/run_regressor_retranslate.sh" 2>&1 | tee -a "$LOG_DIR/bulk-retranslate.log"

log "wait full story polish ch${BULK_FROM}-${BULK_TO}"
wait_range "$BULK_FROM" "$BULK_TO" "bulk"

FINAL_AUDIT="$LOG_DIR/final-audit-ch${BULK_FROM}-${BULK_TO}-sample.json"
SAMPLE_TO=$((BULK_FROM + 49))
[[ "$SAMPLE_TO" -gt "$BULK_TO" ]] && SAMPLE_TO=$BULK_TO
run_audit "$BULK_FROM" "$SAMPLE_TO" "$FINAL_AUDIT"
final_rate=$(audit_pass_rate "$FINAL_AUDIT")
log "final sample pass_rate=${final_rate} (ch${BULK_FROM}-${SAMPLE_TO})"

"$PYTHON" scripts/story_pipeline/regressor_quality_pilot.py status | tee -a "$ORCH_LOG"
log "DONE — orchestrator finished"
stop_existing
