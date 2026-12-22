#!/usr/bin/env bash
# Soldier Track B soft-edit — best available literary polish.
# Prefer Gemini (GEMINI_API_KEY) escalate; else local qwen3.5:9b + IMPROVE.
# Does NOT enqueue audio. Usage:
#   bash scripts/story_pipeline/run_soldier_track_b_soft.sh --from-chapter 190 --to-chapter 204
#   bash scripts/story_pipeline/run_soldier_track_b_soft.sh --chapters 160,175,190,195
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"

SID="${SOLDIER_STORY_ID:-0f3e3695-cb82-4e51-bc60-9d766c206f4e}"
export STORY_DATABASE_URL="${STORY_DATABASE_URL:-postgresql://betterbox:betterbox@127.0.0.1:54329/betterbox_story}"
export OLLAMA_URL="${OLLAMA_URL:-http://127.0.0.1:11434}"
export SOFT_EDIT_MODEL="${SOFT_EDIT_MODEL:-qwen3.5:9b}"
export SOFT_EDIT_MIN_EDIT_RATIO="${SOFT_EDIT_MIN_EDIT_RATIO:-0.06}"
export SOFT_EDIT_PROSE_RATIO="${SOFT_EDIT_PROSE_RATIO:-0.22}"
export SOFT_EDIT_IMPROVE="${SOFT_EDIT_IMPROVE:-1}"
export SOFT_EDIT_GEMINI_MODEL="${SOFT_EDIT_GEMINI_MODEL:-gemini-2.5-flash}"
# Load root .env for GEMINI_API_KEY if present (without printing).
if [[ -f "$ROOT/.env" ]]; then
  set -a
  # shellcheck disable=SC1091
  source <(grep -E '^(GEMINI_API_KEY|SOFT_EDIT_GEMINI_MODEL)=' "$ROOT/.env" || true)
  set +a
fi

if [[ -n "${GEMINI_API_KEY:-}" ]]; then
  echo "[$(date -Is)] Track B: Gemini escalate ON model=$SOFT_EDIT_GEMINI_MODEL + local=$SOFT_EDIT_MODEL"
else
  echo "[$(date -Is)] Track B: local only ($SOFT_EDIT_MODEL). Set GEMINI_API_KEY for cloud jump."
fi

exec "$ROOT/viterbox/venv/bin/python" -u "$ROOT/scripts/story_pipeline/soft_edit_pass.py" \
  --story-id "$SID" \
  --edit-mode prose_soften \
  --max-edit-ratio "${SOFT_EDIT_MAX_EDIT_RATIO:-0.22}" \
  --vi-model "$SOFT_EDIT_MODEL" \
  --genre xuyen_khong \
  --overwrite \
  --force \
  "$@"
