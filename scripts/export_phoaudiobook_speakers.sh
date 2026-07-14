#!/usr/bin/env bash
# Export PhoAudiobook narrator banks via parquet shard scan (no full dataset download).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PY="${ROOT}/viterbox/venv/bin/python"
OUT="${ROOT}/voice_bank/phoaudiobook"
export HF_HUB_DOWNLOAD_TIMEOUT="${HF_HUB_DOWNLOAD_TIMEOUT:-600}"
export PYTHONUNBUFFERED=1

speakers=("$@")
if ((${#speakers[@]} == 0)); then
  speakers=("Lát_Radio" "Trần_Vân" "Hoàng_Vinh")
fi

for sp in "${speakers[@]}"; do
  slug="$(echo "$sp" | tr '[:upper:]' '[:lower:]' | sed 's/[^a-z0-9à-ỹ]/_/g' | sed 's/^_*//;s/_*$//')"
  log="${OUT}/export_${slug}.log"
  echo "=== Export ${sp} -> ${log}"
  "$PY" -u "${ROOT}/scripts/download_vieneu_voice_bank.py" \
    --dataset phoaudiobook \
    --speaker "$sp" \
    --out-dir "$OUT" \
    --target-min-minutes 20 \
    --profile-max-minutes 25 \
    --max-clips 150 \
    --selection audiobook \
    2>&1 | tee "$log"
done

echo "Done. Preview: $PY scripts/story_pipeline/preview_vieneu_presets.py --profiles phoaudiobook_lat_radio,phoaudiobook_tran_van,phoaudiobook_hoang_vinh"
