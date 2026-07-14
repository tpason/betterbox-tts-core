#!/usr/bin/env bash
# Fully automated Regressor context bootstrap (no Cursor manual step).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PY="${ROOT}/viterbox/venv/bin/python"
FROM_CH="${FROM_CH:-1}"
TO_CH="${TO_CH:-20}"
SKIP_INBOX="${SKIP_INBOX:-1}"

cd "$ROOT"

EXTRA=()
if [[ "$SKIP_INBOX" == "1" ]]; then
  EXTRA+=(--skip-inbox)
fi

echo "[bootstrap-auto] repair + glossary + office seed + ollama catchup …"
"$PY" scripts/story_pipeline/regressor_quality_pilot.py bootstrap-auto \
  --from-chapter "$FROM_CH" --to-chapter "$TO_CH" "${EXTRA[@]}"

echo "[bootstrap-auto] audit override risks:"
"$PY" scripts/story_pipeline/cursor_context_bootstrap.py \
  --story-id 1a1af87a-e85e-476f-87b7-1aeac2dadb1d audit
