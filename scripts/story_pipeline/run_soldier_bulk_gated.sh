#!/usr/bin/env bash
# Soldier gated translate/polish — zsh-safe wrapper.
# Never auto-enqueues audio. Pause audio workers for this story before running.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"

export STORY_DATABASE_URL="${STORY_DATABASE_URL:-postgresql://betterbox:betterbox@127.0.0.1:54329/betterbox_story}"
export OLLAMA_URL="${OLLAMA_URL:-http://127.0.0.1:11434}"
export NOVEL_VOICE_REWRITE="${NOVEL_VOICE_REWRITE:-1}"
# always = stronger literary rewrite (slower); stiff_only = cheaper bulk default
export NOVEL_VOICE_REWRITE_MODE="${NOVEL_VOICE_REWRITE_MODE:-stiff_only}"
export NOVEL_TRANSLATE_MODE="${NOVEL_TRANSLATE_MODE:-voice_draft}"
export VOICE_REWRITE_MAX_EDIT_RATIO="${VOICE_REWRITE_MAX_EDIT_RATIO:-}"
export NOVEL_SPINE_PROFILE=1
export NOVEL_SKIP_POLISH=0
export NOVEL_SKIP_FINAL_QA=0
export NOVEL_SKIP_LLM_QA=0
export NOVEL_SKIP_TAR=0
export NOVEL_TAR_MAX_ITER=2
export NOVEL_RESOLVER_RISKS=medium,high
# Bulk: relation hits mop + warn (not STOP). Pre-audio gate re-enables block.
export QUALITY_BLOCK_RELATION_REGISTER="${QUALITY_BLOCK_RELATION_REGISTER:-0}"
export NOVEL_RELATION_FORBIDDEN_MOP=1
export NOVEL_EN_BLOCK_RECOVER=1
export ENTITY_PLACEHOLDERS=1
export NOVEL_SAVE_LLM_JUDGE=warn
export CLEAR_AUDIO_ON_SAVE=1
# Persist when FINAL_QA + chapter checks pass even if one chunk has blocking QA.
# Needed after curly-dialogue classify (more high-risk chunks); Phase A remake 2026-10-05.
export REGRESSOR_PILOT_SOFT_SAVE="${REGRESSOR_PILOT_SOFT_SAVE:-1}"
# Codex two-mode: bulk SAVE = objective blockers only; style → mop/warn.
# Before audio: QUALITY_GATE_MODE=pre_audio run_pre_audio_quality_gate.py
export QUALITY_GATE_MODE="${QUALITY_GATE_MODE:-bulk}"
export NUM_CTX="${NUM_CTX:-8192}"
export PYTHONPATH=".:scripts/story_pipeline:story_db${PYTHONPATH:+:$PYTHONPATH}"
# Auto glossary mop after each saved_clean chapter (CAS). Sync/TTS stay manual.
export AUTO_MOP_AFTER_SAVE="${AUTO_MOP_AFTER_SAVE:-1}"
# Default: no VPS push until user opts in (SYNC_PUSH_AFTER=1).
export SYNC_PUSH_AFTER="${SYNC_PUSH_AFTER:-0}"

SID="${SOLDIER_STORY_ID:-0f3e3695-cb82-4e51-bc60-9d766c206f4e}"
LOG="${SOLDIER_GATED_LOG:-/tmp/soldier_bulk_gated.log}"
PROGRESS="${SOLDIER_GATED_PROGRESS:-/tmp/soldier_bulk_gated_progress.jsonl}"

echo "[$(date -Is)] Soldier gated bulk → log=$LOG progress=$PROGRESS auto_mop=$AUTO_MOP_AFTER_SAVE sync_push=$SYNC_PUSH_AFTER"
exec > >(tee -a "$LOG") 2>&1

set +e
viterbox/venv/bin/python -u scripts/story_pipeline/run_novel_bulk_gated.py \
  --story-id "$SID" \
  --window "${WINDOW:-5}" \
  --max-remake "${MAX_REMAKE:-1}" \
  --progress-jsonl "$PROGRESS" \
  --genre xuyen_khong \
  --require-contract \
  "$@"
ec=$?
set -e

# Sync only when explicitly enabled AND full pass clean (TTS/sync deferred by default).
if [ "${SYNC_PUSH_AFTER}" = "1" ] && [ "$ec" -eq 0 ]; then
  echo "[$(date -Is)] push-content → VPS (polish batch complete)"
  bash "$ROOT/docker/scripts/sync_public_stack.sh" push-content \
    || echo "[$(date -Is)] WARN: push-content failed — re-run manually when idle"
fi

exit "$ec"
