#!/usr/bin/env bash
# Live monitor: status + watchdog + recent quality events.
# Default: verify WITHOUT auto-repair (monitor-only). Repair wiped polished chapters
# in bulk and caused ch13↔ch15 ping-pong. Set VERIFY_REPAIR=1 only for intentional pilot repair.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

STORY_ID="1a1af87a-e85e-476f-87b7-1aeac2dadb1d"
PYTHON="${ROOT}/viterbox/venv/bin/python"
LOG_DIR="${LOG_DIR:-/tmp/betterbox-regressor}"
WATCH_INTERVAL_SECONDS="${WATCH_INTERVAL_SECONDS:-120}"
INTERVAL="${INTERVAL:-$WATCH_INTERVAL_SECONDS}"
FROM_CH="${FROM_CHAPTER:-1}"
TO_CH="${TO_CHAPTER:-10}"
# Monitor-only by default — never wipe polished text from the watch loop.
VERIFY_REPAIR="${VERIFY_REPAIR:-0}"
OUT="$LOG_DIR/watch.log"
WORKER_LOG="$LOG_DIR/polish-worker.log"

mkdir -p "$LOG_DIR"

log() { echo "[WATCH] $(date -Iseconds) $*" | tee -a "$OUT"; }

log "start interval=${INTERVAL}s pilot=${FROM_CH}-${TO_CH} verify_repair=${VERIFY_REPAIR}"

while true; do
  {
    echo "======== $(date -Iseconds) ========"
    "$PYTHON" scripts/story_pipeline/regressor_quality_pilot.py status \
      --from-chapter "$FROM_CH" --to-chapter "$TO_CH" 2>/dev/null || true
    echo "--- watchdog ---"
    "$PYTHON" scripts/story_pipeline/pipeline_watchdog.py \
      --story-id "$STORY_ID" \
      --from-chapter "$FROM_CH" --to-chapter "$TO_CH" \
      --worker-log "$WORKER_LOG" \
      --chapter-max-minutes "${POLISH_CHAPTER_MAX_MINUTES:-120}" 2>/dev/null || true
    if [[ -f "$WORKER_LOG" ]]; then
      echo "--- recent events ---"
      grep -E '\[DONE\]|\[ERROR\]|\[QUALITY_FAIL\]|\[QUALITY_LEARN\]|\[AUTO_REPAIR\]|\[WATCHDOG\]|\[CHUNK\]|\[NOVEL\]' "$WORKER_LOG" 2>/dev/null | tail -8 || true
    fi
    # Quality verify (monitor). Default --no-repair so FAIL does not enqueue retranslate/wipe.
    VERIFY_ARGS=(
      --from-chapter "$FROM_CH" --to-chapter "$TO_CH"
      --ollama-url "${OLLAMA_URL:-http://127.0.0.1:11434}"
      --judge-sample "${VERIFY_JUDGE_SAMPLE:-0}"
      --pilot
    )
    if [[ "${VERIFY_REPAIR}" != "1" ]]; then
      VERIFY_ARGS+=(--no-repair)
    fi
    "$PYTHON" scripts/story_pipeline/regressor_auto_verify.py \
      "${VERIFY_ARGS[@]}" \
      2>&1 | tail -5 || true
  } >>"$OUT" 2>&1

  # Alert on anomalies → trigger improve (glossary/char-map) without stopping worker
  anomalies=$("$PYTHON" -c "
import json, subprocess, sys
p=subprocess.run([
  sys.executable, 'scripts/story_pipeline/pipeline_watchdog.py',
  '--story-id', '$STORY_ID', '--from-chapter', '$FROM_CH', '--to-chapter', '$TO_CH',
  '--worker-log', '$WORKER_LOG',
], capture_output=True, text=True, cwd='$ROOT')
try:
  d=json.loads(p.stdout)
except Exception:
  sys.exit(0)
for a in d.get('anomalies') or []:
  print(a)
for j in d.get('dead_jobs') or []:
  print(f\"dead job ch{j.get('chapter_number')}: {j.get('err','')}\")
" 2>/dev/null || true)

  if [[ -n "$anomalies" ]]; then
    log "ANOMALY detected:"
    echo "$anomalies" | while read -r line; do log "  $line"; done
    log "auto improve (glossary/char-map, no repair enqueue)"
    "$PYTHON" scripts/story_pipeline/regressor_quality_pilot.py improve \
      --from-chapter "$FROM_CH" --to-chapter "$TO_CH" 2>>"$OUT" || true
  fi

  sleep "$INTERVAL"
done
