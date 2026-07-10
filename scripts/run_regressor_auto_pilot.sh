#!/usr/bin/env bash
# Closed-loop Regressor pilot: polish worker + verify + term-fix + auto next-stage.
#
# Usage:
#   bash scripts/run_regressor_auto_pilot.sh              # resume current stage from DB metadata
#   PILOT_FROM=11 PILOT_TO=12 bash scripts/run_regressor_auto_pilot.sh   # (re)prepare range first
#   SKIP_PREPARE=1 bash scripts/run_regressor_auto_pilot.sh              # supervisor only
#
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
export PYTHONPATH="${ROOT}:${PYTHONPATH:-}"

LOG_DIR="${LOG_DIR:-/tmp/betterbox-regressor}"
OLLAMA="${OLLAMA_URL:-http://127.0.0.1:11434}"
PILOT_FROM="${PILOT_FROM:-}"
PILOT_TO="${PILOT_TO:-}"
SUPERVISOR_INTERVAL="${SUPERVISOR_INTERVAL:-90}"
mkdir -p "$LOG_DIR"

PYTHON="${ROOT}/viterbox/venv/bin/python"

if [[ "${SKIP_PREPARE:-0}" != "1" && -n "$PILOT_FROM" && -n "$PILOT_TO" ]]; then
  echo "[AUTO] prepare ch${PILOT_FROM}-${PILOT_TO}"
  "$PYTHON" scripts/story_pipeline/regressor_quality_pilot.py prepare \
    --from-chapter "$PILOT_FROM" --to-chapter "$PILOT_TO" --skip-char-map
fi

# Initial worker + verify (supervisor will keep them alive)
FROM_TO=$("$PYTHON" - <<'PY'
import os, sys
sys.path.insert(0, ".")
from story_db.story_pipeline_db import repository as repo
STORY_ID = "1a1af87a-e85e-476f-87b7-1aeac2dadb1d"
s = repo.get_story_by_id(STORY_ID) or {}
m = s.get("metadata") or {}
f = int(m.get("quality_pilot_from") or os.environ.get("PILOT_FROM", 11))
t = int(m.get("quality_pilot_to") or os.environ.get("PILOT_TO", 12))
print(f"{f} {t}")
PY
)
read -r STAGE_FROM STAGE_TO <<< "$FROM_TO"

echo "[AUTO] stage ch${STAGE_FROM}-${STAGE_TO} → worker + supervisor"
if [[ "${SKIP_WORKER:-0}" != "1" ]]; then
  PILOT_FROM="$STAGE_FROM" PILOT_TO="$STAGE_TO" SKIP_PREPARE=1 START_VERIFY=0 \
    bash scripts/start_regressor_phase1_worker.sh
else
  echo "[AUTO] SKIP_WORKER=1 — keeping existing polish worker"
fi

pkill -f "regressor_auto_supervisor.py" 2>/dev/null || true
sleep 1

echo "[AUTO] supervisor → $LOG_DIR/supervisor.log"
nohup env PYTHONUNBUFFERED=1 LOG_DIR="$LOG_DIR" OLLAMA_URL="$OLLAMA" \
  SUPERVISOR_INTERVAL="$SUPERVISOR_INTERVAL" \
  "$PYTHON" -u scripts/story_pipeline/regressor_auto_supervisor.py \
  >> "$LOG_DIR/supervisor.log" 2>&1 &

echo "[AUTO] supervisor pid=$!"
echo "[AUTO] tail -f $LOG_DIR/supervisor.log $LOG_DIR/polish-worker.log"
echo "[AUTO] status: $PYTHON scripts/story_pipeline/regressor_quality_pilot.py status"
