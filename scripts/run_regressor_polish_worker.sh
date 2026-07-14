#!/usr/bin/env bash
# Regressor pilot: chỉ cần chạy polish_worker — auto-enqueue + quality loop đến khi pass.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

STORY_ID="1a1af87a-e85e-476f-87b7-1aeac2dadb1d"
PYTHON="${ROOT}/viterbox/venv/bin/python"
OLLAMA="${OLLAMA_URL:-http://127.0.0.1:11434}"

if [[ "${SKIP_PREPARE:-0}" != "1" ]]; then
  PREP_ARGS=(--ollama-url "$OLLAMA" prepare --from-chapter "${FROM_CHAPTER:-1}" --to-chapter "${TO_CHAPTER:-10}")
  if [[ "${SKIP_CHAR_MAP:-1}" == "1" ]]; then
    PREP_ARGS+=(--skip-char-map)
  fi
  "$PYTHON" scripts/story_pipeline/regressor_quality_pilot.py "${PREP_ARGS[@]}"
fi

exec env PYTHONUNBUFFERED=1 "$PYTHON" -u scripts/story_pipeline/polish_worker.py \
  --workers 1 \
  --story-id "$STORY_ID" \
  --quality-gate strict \
  --term-fix-pass auto \
  --editor-pass sample \
  --auto-quality-repair \
  --auto-quality-loop \
  --quality-inline-retries 1 \
  --chapter-quality-retries 2 \
  --auto-enqueue-pending \
  --num-ctx 16384 \
  --ollama-url "$OLLAMA" \
  "$@"
