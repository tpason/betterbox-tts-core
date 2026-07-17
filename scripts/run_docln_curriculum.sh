#!/usr/bin/env bash
# DocLN curriculum: after polished chapters exist, learn surfaces from DocLN diffs.
#
# Usage:
#   bash scripts/run_docln_curriculum.sh 1 5
#   WRITE=0 bash scripts/run_docln_curriculum.sh 1   # dry-run one chapter
#
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
export PYTHONPATH="${ROOT}:${ROOT}/scripts/story_pipeline:${PYTHONPATH:-}"
PY="${ROOT}/viterbox/venv/bin/python"
FROM="${1:-1}"
TO="${2:-$FROM}"
WRITE="${WRITE:-1}"
MOP="${MOP:-1}"
ARGS=(--from-chapter "$FROM" --to-chapter "$TO" --pairwise-quick)
[[ "$WRITE" == "1" ]] && ARGS+=(--write)
[[ "$MOP" == "1" ]] && ARGS+=(--apply-mop)
exec "$PY" scripts/story_pipeline/docln_quality_curriculum.py "${ARGS[@]}"
