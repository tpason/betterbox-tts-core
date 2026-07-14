#!/usr/bin/env bash
# Soft-edit pack improve: scan → propose → optional append → optional apply.
#
# Default: propose only (prints candidates).
#   bash scripts/run_regressor_soft_edit_improve.sh
#
# Grow pack + apply deterministic on DB:
#   APPEND=1 APPLY=1 bash scripts/run_regressor_soft_edit_improve.sh
#
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
export STORY_DATABASE_URL="${STORY_DATABASE_URL:-postgresql://betterbox:betterbox@127.0.0.1:54329/betterbox_story}"
STORY_ID="${STORY_ID:-1a1af87a-e85e-476f-87b7-1aeac2dadb1d}"
FROM_CHAPTER="${FROM_CHAPTER:-1}"
TO_CHAPTER="${TO_CHAPTER:-50}"
MIN_COUNT="${MIN_COUNT:-2}"
EXTRA=()
if [[ "${APPEND:-0}" == "1" ]]; then
  EXTRA+=(--append-surfaces)
fi
if [[ "${APPLY:-0}" == "1" ]]; then
  EXTRA+=(--apply-text --human-approved-overwrite)
fi
exec viterbox/venv/bin/python scripts/story_pipeline/soft_edit_improve_loop.py \
  --story-id "$STORY_ID" \
  --from-chapter "$FROM_CHAPTER" \
  --to-chapter "$TO_CHAPTER" \
  --min-count "$MIN_COUNT" \
  "${EXTRA[@]}"
