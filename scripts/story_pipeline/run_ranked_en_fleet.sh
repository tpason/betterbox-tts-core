#!/usr/bin/env bash
# Translate/polish ranked EN novels (text only) with gated fast profile.
# Skips RR captcha junk titles. TTS/audio is not enqueued.
#
# Usage:
#   bash scripts/story_pipeline/run_ranked_en_fleet.sh              # canary-first (default)
#   MAX_CHAPTERS=0 WINDOW=5 bash ...                               # uncapped (avoid until canary OK)
#   FAIL_FAST=0 bash ...                                           # continue queue after STOP
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"
PY="${ROOT}/viterbox/venv/bin/python"
export STORY_DATABASE_URL="${STORY_DATABASE_URL:-postgresql://betterbox:betterbox@127.0.0.1:54329/betterbox_story}"
export PYTHONPATH="${ROOT}:${ROOT}/scripts/story_pipeline:${PYTHONPATH:-}"
export ENTITY_PLACEHOLDERS="${ENTITY_PLACEHOLDERS:-1}"
export QUALITY_VERIFIER="${QUALITY_VERIFIER:-warn}"
export NOVEL_EN_BLOCK_RECOVER="${NOVEL_EN_BLOCK_RECOVER:-1}"
export OLLAMA_URL="${OLLAMA_URL:-http://127.0.0.1:11434}"
LOG_DIR="${LOG_DIR:-/tmp/betterbox-fleet}"
mkdir -p "$LOG_DIR"
# Canary-first: short window + hard chapter cap so we fix blockers before bulk burn.
WINDOW="${WINDOW:-2}"
MAX_CHAPTERS="${MAX_CHAPTERS:-3}"
FAIL_FAST="${FAIL_FAST:-1}"
PROFILE="${PROFILE:-fast}"

# Rank order: real titles only (no RR captcha shells)
QUEUE=(
  "be8ac5f8-302f-4400-8bbb-24bbc2b63600|Blessed by Death|130"
  "f4b929ce-67cc-42c2-b9bf-dfeaf43a46a5|The Omnimancer|34"
  "a83931af-5b51-42bb-a2d0-08d64898898c|Voidwalker|33"
  "dffa2ca8-d37a-4582-89d3-beda5fbcc8db|Savant Barbarian|121"
  "c57f1fbd-efd4-4ea1-98b5-e2ee9c873f56|Sky Pride|423"
)

echo "[fleet] profile=$PROFILE window=$WINDOW max_chapters=$MAX_CHAPTERS fail_fast=$FAIL_FAST log=$LOG_DIR"
for entry in "${QUEUE[@]}"; do
  IFS='|' read -r SID TITLE RAW <<<"$entry"
  LOG="$LOG_DIR/gated_${SID}.log"
  echo "[fleet] START $TITLE ($SID) raw~$RAW → $LOG"
  EXTRA=()
  if [[ "$MAX_CHAPTERS" -gt 0 ]]; then
    EXTRA+=(--max-chapters "$MAX_CHAPTERS")
  fi
  set +e
  "$PY" -u scripts/story_pipeline/run_novel_bulk_gated.py \
    --story-id "$SID" \
    --require-raw-lang en \
    --exclude-raw-lang vi \
    --profile "$PROFILE" \
    --require-contract \
    --window "$WINDOW" \
    --model qwen3:14b \
    --ollama-url "$OLLAMA_URL" \
    --progress-jsonl "$LOG_DIR/progress_${SID}.jsonl" \
    "${EXTRA[@]}" \
    2>&1 | tee -a "$LOG"
  rc=${PIPESTATUS[0]}
  set -e
  echo "[fleet] END $TITLE rc=$rc"
  # Localize metadata after text window (title/desc; chapters titles if any polished)
  "$PY" -u scripts/story_pipeline/translate_story_metadata_ollama.py \
    --story-id "$SID" \
    --fields title,description,chapters \
    --write \
    2>&1 | tee -a "$LOG_DIR/meta_${SID}.log" || true
  if [[ "$rc" -ne 0 && "$FAIL_FAST" == "1" ]]; then
    echo "[fleet] FAIL_FAST stop after $TITLE (rc=$rc) — fix quality before next story"
    exit "$rc"
  fi
done
echo "[fleet] queue complete"
