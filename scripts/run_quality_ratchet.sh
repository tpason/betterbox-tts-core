#!/usr/bin/env bash
# Generic quality ratchet: learn from chapter(s) → mop → backfill earlier chapters.
# Works for any story (no DocLN required).
#
# Usage:
#   bash scripts/run_quality_ratchet.sh <story_id> 5
#   bash scripts/run_quality_ratchet.sh <story_id> 1 5
#   DOCLN=1 bash scripts/run_quality_ratchet.sh <story_id> 1 5   # optional DocLN plugin
#
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
export PYTHONPATH="${ROOT}:${ROOT}/scripts/story_pipeline:${PYTHONPATH:-}"
PY="${ROOT}/viterbox/venv/bin/python"

STORY_ID="${1:?story_id required}"
FROM="${2:?chapter or from required}"
TO="${3:-$FROM}"
ARGS=(--story-id "$STORY_ID" --from-chapter "$FROM" --to-chapter "$TO" --write --apply-mop --catchup-from "${CATCHUP_FROM:-1}")
[[ "${DOCLN:-0}" == "1" ]] && ARGS+=(--with-docln-curriculum)
exec "$PY" scripts/story_pipeline/quality_ratchet.py "${ARGS[@]}"
