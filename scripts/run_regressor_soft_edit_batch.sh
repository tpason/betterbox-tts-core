#!/usr/bin/env bash
# One-way soft-edit batch for Regressor (or any story_id).
# Default: dry-run + export. Pass APPLY=1 to write auto-gate passers.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
export STORY_DATABASE_URL="${STORY_DATABASE_URL:-postgresql://betterbox:betterbox@127.0.0.1:54329/betterbox_story}"
export SOFT_EDIT_MODEL="${SOFT_EDIT_MODEL:-qwen3.5:9b}"
STORY_ID="${STORY_ID:-1a1af87a-e85e-476f-87b7-1aeac2dadb1d}"
FROM_CHAPTER="${FROM_CHAPTER:-1}"
TO_CHAPTER="${TO_CHAPTER:-10}"
EXPORT_DIR="${EXPORT_DIR:-/tmp/soft_edit_batch_${STORY_ID:0:8}_${FROM_CHAPTER}_${TO_CHAPTER}}"
EXTRA=()
if [[ "${APPLY:-0}" == "1" ]]; then
  EXTRA+=(--apply-passers --human-approved-overwrite)
fi
if [[ "${SCAN_ONLY:-0}" == "1" ]]; then
  EXTRA+=(--scan-only)
fi
if [[ "${DETERMINISTIC_ONLY:-0}" == "1" ]]; then
  EXTRA+=(--deterministic-only)
fi
exec viterbox/venv/bin/python scripts/story_pipeline/soft_edit_batch_pilot.py \
  --story-id "$STORY_ID" \
  --from-chapter "$FROM_CHAPTER" \
  --to-chapter "$TO_CHAPTER" \
  --edit-mode stiff_paragraphs \
  --retry-colder \
  --voice-match-mode "${VOICE_MATCH_MODE:-warn}" \
  --export-dir "$EXPORT_DIR" \
  "${EXTRA[@]}"
