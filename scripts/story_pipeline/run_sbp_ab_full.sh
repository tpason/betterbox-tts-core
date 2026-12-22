#!/usr/bin/env bash
# Full SBP A/B: translate spine vs sbp → deepread → report
# Exit nonzero if any stage is incomplete (do not promote from partial data).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"
export PYTHONPATH=".:scripts/story_pipeline"
PY=viterbox/venv/bin/python
STAMP="${STAMP:-$(date -u +%Y%m%dT%H%M%SZ)}"
OUT="${OUT:-/tmp/betterbox-benchmark/sbp_ab/$STAMP}"
STORIES="${STORIES:-0f3e3695-cb82-4e51-bc60-9d766c206f4e,d8bcc486-b7ad-427f-958f-185f75df451e}"
FROM="${FROM:-1}"
TO="${TO:-3}"
MODEL="${MODEL:-qwen3:14b}"

mkdir -p "$OUT"
echo "[SBP_AB] out=$OUT stories=$STORIES ch=$FROM-$TO model=$MODEL" | tee "$OUT/driver.log"

# Default: fail-fast on first story error. Set CONTINUE_ON_ERROR=1 to keep going
# (report will still mark insufficient_data if matrix incomplete).
RUN_EXTRA=()
if [[ "${CONTINUE_ON_ERROR:-0}" == "1" ]]; then
  RUN_EXTRA+=(--continue-on-error)
fi

$PY scripts/story_pipeline/run_sbp_ab_deepread.py run \
  --stories "$STORIES" \
  --from-chapter "$FROM" \
  --to-chapter "$TO" \
  --model "$MODEL" \
  --output-dir "$OUT" \
  "${RUN_EXTRA[@]}" \
  2>&1 | tee -a "$OUT/driver.log"

$PY scripts/story_pipeline/run_sbp_ab_deepread.py deepread \
  --run-dir "$OUT" \
  --from-chapter "$FROM" \
  --to-chapter "$TO" \
  --model "$MODEL" \
  2>&1 | tee -a "$OUT/driver.log"

$PY scripts/story_pipeline/run_sbp_ab_deepread.py report --run-dir "$OUT" \
  2>&1 | tee -a "$OUT/driver.log"

echo "[SBP_AB] done → $OUT/AB_REPORT.md"
