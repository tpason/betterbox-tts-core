#!/usr/bin/env bash
# Wait for ch1 (pre-Phase-1 worker) to finish → snapshot BEFORE → reset ch1 → restart worker → wait AFTER → compare.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
export PYTHONPATH="${ROOT}:${PYTHONPATH:-}"

STORY_ID="1a1af87a-e85e-476f-87b7-1aeac2dadb1d"
PYTHON="${ROOT}/viterbox/venv/bin/python"
LOG_DIR="${LOG_DIR:-/tmp/betterbox-regressor}"
POLL_SEC="${POLL_SEC:-60}"
WORKER_LOG="$LOG_DIR/polish-worker.log"
BEFORE_JSON="$LOG_DIR/ch1-before-phase1.json"
AFTER_JSON="$LOG_DIR/ch1-after-phase1.json"
COMPARE_MD="$LOG_DIR/ch1-before-after.md"
STATE_FILE="$LOG_DIR/ch1-restart-state.json"

log() { echo "[CH1-RESTART] $(date -Iseconds) $*" | tee -a "$LOG_DIR/ch1-restart.log"; }

is_ch1_job_terminal() {
  cd "$ROOT"
  PYTHONPATH="$ROOT" "$PYTHON" - <<'PY'
import sys
from story_db.story_pipeline_db.db import connect
SID = "1a1af87a-e85e-476f-87b7-1aeac2dadb1d"
with connect() as c:
    row = c.execute("""
        SELECT j.status, ch.is_polished
        FROM story_jobs j
        JOIN chapters ch ON ch.id = j.chapter_id
        WHERE j.story_id = %s::uuid AND j.job_type = 'polish_chapter' AND ch.chapter_number = 1
    """, (SID,)).fetchone()
if not row:
    sys.exit(1)
status, polished = row["status"], row["is_polished"]
# Terminal: job left running state (done/failed/pending) OR polished saved
if polished:
    sys.exit(0)
if status in ("done", "failed", "pending"):
    sys.exit(0)
sys.exit(1)
PY
}

wait_ch1_terminal() {
  log "Waiting for ch1 job to finish (pre-Phase-1 worker)… poll=${POLL_SEC}s"
  while true; do
    if is_ch1_job_terminal; then
      log "ch1 job terminal"
      return 0
    fi
    prog=$("$PYTHON" scripts/story_pipeline/capture_ch1_snapshot.py \
      --label progress --out "$LOG_DIR/ch1-progress-tmp.json" 2>&1 | tail -1 || true)
    log "still running — $prog"
    sleep "$POLL_SEC"
  done
}

write_compare_stub() {
  cat > "$COMPARE_MD" <<EOF
# ch1 Before/After Phase-1 Wiring

| Field | BEFORE (pre-Phase-1) | AFTER (post-Phase-1) |
|-------|----------------------|----------------------|
| See JSON | \`$BEFORE_JSON\` | \`$AFTER_JSON\` |

Full diff generated when AFTER snapshot is ready.
EOF
}

log "=== Phase 1 restart orchestrator started ==="

# Progress snapshot while waiting (optional marker)
"$PYTHON" scripts/story_pipeline/capture_ch1_snapshot.py \
  --label before-phase1-in-progress \
  --out "$LOG_DIR/ch1-before-in-progress.json" || true

wait_ch1_terminal

# Preserve pre-Phase-1 worker log
cp -f "$WORKER_LOG" "$LOG_DIR/polish-worker-before-phase1.log"
log "Saved worker log → polish-worker-before-phase1.log"

"$PYTHON" scripts/story_pipeline/capture_ch1_snapshot.py \
  --label before-phase1 \
  --out "$BEFORE_JSON"

log "BEFORE snapshot → $BEFORE_JSON"

# Stop old worker only (keep verify/orchestrator if running)
OLD_PID=$(pgrep -f "polish_worker.py.*${STORY_ID}" | head -1 || true)
if [[ -n "$OLD_PID" ]]; then
  log "Stopping old polish_worker pid=$OLD_PID"
  kill "$OLD_PID" 2>/dev/null || true
  sleep 3
  kill -9 "$OLD_PID" 2>/dev/null || true
fi

# Reset ch1 for fair re-run with new code
log "Reset ch1 for Phase-1 re-run"
FROM_CHAPTER=1 TO_CHAPTER=1 SKIP_CHAR_MAP=1 "$PYTHON" scripts/story_pipeline/regressor_quality_pilot.py \
  --ollama-url "${OLLAMA_URL:-http://127.0.0.1:11434}" \
  prepare --from-chapter 1 --to-chapter 1 --skip-char-map

# Rotate worker log for AFTER run
mv -f "$WORKER_LOG" "$LOG_DIR/polish-worker-phase1-start.log" 2>/dev/null || true
: > "$WORKER_LOG"

log "Starting worker with Phase-1 code"
nohup env PYTHONUNBUFFERED=1 SKIP_PREPARE=1 LOG_DIR="$LOG_DIR" \
  bash scripts/run_regressor_polish_worker.sh --claim-order fifo --timeout 600 \
  >> "$WORKER_LOG" 2>&1 &
NEW_PID=$!
echo "{\"restarted_at\":\"$(date -Iseconds)\",\"worker_pid\":$NEW_PID,\"before\":\"$BEFORE_JSON\",\"after_pending\":\"$AFTER_JSON\"}" \
  > "$STATE_FILE"
log "New worker pid=$NEW_PID log=$WORKER_LOG"

write_compare_stub

log "Waiting for ch1 AFTER (Phase-1 worker)…"
while true; do
  if is_ch1_job_terminal; then
    cp -f "$WORKER_LOG" "$LOG_DIR/polish-worker-after-phase1.log" 2>/dev/null || true
    "$PYTHON" scripts/story_pipeline/capture_ch1_snapshot.py \
      --label after-phase1 \
      --out "$AFTER_JSON"
    log "AFTER snapshot → $AFTER_JSON"
    "$PYTHON" scripts/story_pipeline/compare_ch1_snapshots.py \
      --before "$BEFORE_JSON" \
      --after "$AFTER_JSON" \
      --out "$COMPARE_MD" || true
    log "Comparison → $COMPARE_MD"
    log "=== DONE ==="
    exit 0
  fi
  sleep "$POLL_SEC"
done
