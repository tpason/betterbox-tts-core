#!/usr/bin/env bash
# Fast-fail staged pilot: default ch1-2, then next-stage ch3-4, … before bulk.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
export PYTHONPATH="${ROOT}:${PYTHONPATH:-}"

LOG_DIR="${LOG_DIR:-/tmp/betterbox-regressor}"
OLLAMA="${OLLAMA_URL:-http://127.0.0.1:11434}"
STORY_ID="1a1af87a-e85e-476f-87b7-1aeac2dadb1d"
PY="${ROOT}/viterbox/venv/bin/python"
# Default enqueue/verify range from DB pilot metadata (not hardcoded ch1-2).
if [[ -z "${PILOT_FROM:-}" && -z "${PILOT_TO:-}" ]]; then
  read -r PILOT_FROM PILOT_TO <<< "$("$PY" -c "
from story_db.story_pipeline_db import repository as repo
m = (repo.get_story_by_id('${STORY_ID}') or {}).get('metadata') or {}
print(int(m.get('quality_pilot_from') or 1), int(m.get('quality_pilot_to') or 2))
")"
else
  PILOT_FROM="${PILOT_FROM:-1}"
  PILOT_TO="${PILOT_TO:-2}"
fi
QUALITY_GATE="${QUALITY_GATE:-block}"
TERM_FIX_PASS="${TERM_FIX_PASS:-auto}"
export REGRESSOR_PILOT_SOFT_SAVE="${REGRESSOR_PILOT_SOFT_SAVE:-1}"
export POLISH_CHAPTER_MAX_MINUTES="${POLISH_CHAPTER_MAX_MINUTES:-180}"
INLINE_RETRIES="${QUALITY_INLINE_RETRIES:-0}"
AUTO_ENQUEUE_LIMIT="${AUTO_ENQUEUE_LIMIT:-20}"
# Honor POLISH_AUTO_QUALITY_REPAIR=0 for bulk (avoid retranslate wipe on gate fail).
if [[ "${POLISH_AUTO_QUALITY_REPAIR:-1}" =~ ^(0|false|no)$ ]]; then
  AUTO_QUALITY_REPAIR_FLAG=(--no-auto-quality-repair)
else
  AUTO_QUALITY_REPAIR_FLAG=(--auto-quality-repair)
fi
mkdir -p "$LOG_DIR"

echo "[PHASE1] prepare ch${PILOT_FROM}-${PILOT_TO} gate=${QUALITY_GATE} soft_save=${REGRESSOR_PILOT_SOFT_SAVE} term_fix=${TERM_FIX_PASS}"
if [[ "${SKIP_PREPARE:-0}" != "1" ]]; then
  PREP=(--ollama-url "$OLLAMA" prepare --from-chapter "$PILOT_FROM" --to-chapter "$PILOT_TO")
  [[ "${SKIP_CHAR_MAP:-1}" == "1" ]] && PREP+=(--skip-char-map)
  "${ROOT}/viterbox/venv/bin/python" scripts/story_pipeline/regressor_quality_pilot.py "${PREP[@]}"
else
  echo "[PHASE1] SKIP_PREPARE=1"
fi

OLD_PID=$(pgrep -f "polish_worker.py.*${STORY_ID}" | head -1 || true)
if [[ -n "$OLD_PID" ]]; then
  echo "[PHASE1] stop old worker pid=$OLD_PID"
  kill "$OLD_PID" 2>/dev/null || true
  sleep 2
fi

WORKER_LOG="$LOG_DIR/polish-worker.log"
echo "[PHASE1] worker log → $WORKER_LOG"
: >> "$WORKER_LOG"

setsid env PYTHONUNBUFFERED=1 PYTHONPATH="$ROOT" \
  POLISH_VI_MODEL="${POLISH_VI_MODEL:-qwen3:14b}" \
  POLISH_TRANSLATE_MODEL="${POLISH_TRANSLATE_MODEL:-qwen3:14b}" \
  BULK_MODE="${BULK_MODE:-0}" \
  ENTITY_PLACEHOLDERS="${ENTITY_PLACEHOLDERS:-0}" \
  QUALITY_VERIFIER="${QUALITY_VERIFIER:-warn}" \
  BACKTRANSLATE_EVERY_N="${BACKTRANSLATE_EVERY_N:-0}" \
  NOVEL_VOICE_REWRITE="${NOVEL_VOICE_REWRITE:-0}" \
  NOVEL_TRANSLATE_MODE="${NOVEL_TRANSLATE_MODE-}" \
  QUALITY_BLOCK_READING_VOICE="${QUALITY_BLOCK_READING_VOICE:-1}" \
  NOVEL_FAST_PROFILE="${NOVEL_FAST_PROFILE:-0}" \
  ${NOVEL_VOICE_REWRITE_MODE:+NOVEL_VOICE_REWRITE_MODE="$NOVEL_VOICE_REWRITE_MODE"} \
  ${NOVEL_EN_BLOCK_RECOVER:+NOVEL_EN_BLOCK_RECOVER="$NOVEL_EN_BLOCK_RECOVER"} \
  ${NOVEL_SPINE_PROFILE:+NOVEL_SPINE_PROFILE="$NOVEL_SPINE_PROFILE"} \
  ${NOVEL_SKIP_POLISH:+NOVEL_SKIP_POLISH="$NOVEL_SKIP_POLISH"} \
  ${NOVEL_SKIP_FINAL_QA:+NOVEL_SKIP_FINAL_QA="$NOVEL_SKIP_FINAL_QA"} \
  ${NOVEL_SKIP_LLM_QA:+NOVEL_SKIP_LLM_QA="$NOVEL_SKIP_LLM_QA"} \
  ${NOVEL_SKIP_TAR:+NOVEL_SKIP_TAR="$NOVEL_SKIP_TAR"} \
  ${NOVEL_TAR_MAX_ITER:+NOVEL_TAR_MAX_ITER="$NOVEL_TAR_MAX_ITER"} \
  ${NOVEL_RESOLVER_RISKS:+NOVEL_RESOLVER_RISKS="$NOVEL_RESOLVER_RISKS"} \
  ${QUALITY_BLOCK_RELATION_REGISTER:+QUALITY_BLOCK_RELATION_REGISTER="$QUALITY_BLOCK_RELATION_REGISTER"} \
  ${NOVEL_RELATION_FORBIDDEN_MOP:+NOVEL_RELATION_FORBIDDEN_MOP="$NOVEL_RELATION_FORBIDDEN_MOP"} \
  ${NUM_CTX:+NUM_CTX="$NUM_CTX"} \
  REGRESSOR_PILOT_SOFT_SAVE="$REGRESSOR_PILOT_SOFT_SAVE" \
  POLISH_CHAPTER_MAX_MINUTES="$POLISH_CHAPTER_MAX_MINUTES" \
  "${ROOT}/viterbox/venv/bin/python" -u scripts/story_pipeline/polish_worker.py \
  --workers 1 \
  --story-id "$STORY_ID" \
  --claim-order fifo \
  --quality-gate "$QUALITY_GATE" \
  --term-fix-pass "$TERM_FIX_PASS" \
  --editor-pass sample \
  "${AUTO_QUALITY_REPAIR_FLAG[@]}" \
  --auto-quality-loop \
  --quality-inline-retries "$INLINE_RETRIES" \
  --chapter-quality-retries 1 \
  --llm-judge warn \
  --auto-enqueue-pending \
  --auto-enqueue-limit "$AUTO_ENQUEUE_LIMIT" \
  --enqueue-from-chapter "$PILOT_FROM" \
  --enqueue-to-chapter "$PILOT_TO" \
  --translate-model "${POLISH_TRANSLATE_MODEL:-qwen3:14b}" \
  --vi-model "${POLISH_VI_MODEL:-qwen3:14b}" \
  --timeout 600 \
  --num-ctx "${NUM_CTX:-16384}" \
  --ollama-url "$OLLAMA" \
  >> "$WORKER_LOG" 2>&1 < /dev/null &
WORKER_PID=$!
echo "[PHASE1] worker pid=$WORKER_PID"
echo "[PHASE1] env ENTITY_PLACEHOLDERS=${ENTITY_PLACEHOLDERS:-0} QUALITY_VERIFIER=${QUALITY_VERIFIER:-warn} BULK_MODE=${BULK_MODE:-0} SPINE=${NOVEL_SPINE_PROFILE:-0} SKIP_POLISH=${NOVEL_SKIP_POLISH:-0}"

if [[ "${START_VERIFY:-1}" == "1" ]]; then
  pkill -f "regressor_auto_verify.py.*watch" 2>/dev/null || true
  sleep 1
  nohup "${ROOT}/viterbox/venv/bin/python" -u scripts/story_pipeline/regressor_auto_verify.py \
    --from-chapter "$PILOT_FROM" --to-chapter "$PILOT_TO" \
    --ollama-url "$OLLAMA" --pilot --no-repair --watch --interval 90 \
    >> "$LOG_DIR/verify.log" 2>&1 &
  echo "[PHASE1] verify watch pid=$!"
fi

if [[ "${START_SUPERVISOR:-1}" == "1" ]]; then
  pkill -f "regressor_auto_supervisor.py" 2>/dev/null || true
  sleep 1
  if ! "$PY" scripts/story_pipeline/regressor_quality_pilot.py preflight \
      --skip-process-check --seed-office 2>/dev/null; then
    echo "[PHASE1] WARN: preflight (infra) failed — fix before expecting pilot pass"
  fi
  setsid env PYTHONUNBUFFERED=1 LOG_DIR="$LOG_DIR" OLLAMA_URL="$OLLAMA" \
    SUPERVISOR_INTERVAL="${SUPERVISOR_INTERVAL:-90}" \
    "$PY" -u scripts/story_pipeline/regressor_auto_supervisor.py \
    >> "$LOG_DIR/supervisor.log" 2>&1 < /dev/null &
  SUP_PID=$!
  echo "[PHASE1] auto-supervisor pid=$SUP_PID (verify → repair → next-stage)"
  sleep 2
  if ! "$PY" scripts/story_pipeline/regressor_quality_pilot.py preflight --skip-tests; then
    echo "[PHASE1] ERROR: post-start preflight failed (worker/supervisor not healthy)"
    exit 1
  fi
  echo "[PHASE1] post-start preflight OK"
fi

echo "[PHASE1] done — tail -f $WORKER_LOG"
echo "[PHASE1] status: viterbox/venv/bin/python scripts/story_pipeline/regressor_quality_pilot.py status"
