#!/usr/bin/env bash
# Re-translate toàn bộ "Truyện Người Hồi Quy Tu Chân" (A Regressor's Tale of Cultivation)
# Chạy sau khi batch thử ch1-10 đạt QA. Log: /tmp/betterbox-regressor/
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

STORY_ID="1a1af87a-e85e-476f-87b7-1aeac2dadb1d"
PYTHON="${ROOT}/viterbox/venv/bin/python"
OLLAMA="${OLLAMA_URL:-http://127.0.0.1:11434}"
LOG_DIR="${LOG_DIR:-/tmp/betterbox-regressor}"
BATCH_SIZE="${BATCH_SIZE:-20}"
FROM_CH="${FROM_CHAPTER:-1}"
TO_CH="${TO_CHAPTER:-848}"

mkdir -p "$LOG_DIR"

echo "[RUN] story=$STORY_ID chapters=${FROM_CH}..${TO_CH} batch=$BATCH_SIZE"
echo "[RUN] log_dir=$LOG_DIR ollama=$OLLAMA"

# Char map refresh (best-effort, không chặn bulk nếu fail)
if [[ "${SKIP_CHAR_MAP:-0}" != "1" ]]; then
  echo "[CHAR_MAP] updating to chapter $TO_CH ..."
  "$PYTHON" -u scripts/story_pipeline/extract_char_map.py \
    --story-id "$STORY_ID" \
    --from-chapter "$FROM_CH" --to-chapter "$TO_CH" \
    --ollama-url "$OLLAMA" \
    2>&1 | tee "$LOG_DIR/charmap.log" || echo "[WARN] char map update failed — continuing"
fi

start=$FROM_CH
while [[ "$start" -le "$TO_CH" ]]; do
  end=$((start + BATCH_SIZE - 1))
  [[ "$end" -gt "$TO_CH" ]] && end=$TO_CH
  log="$LOG_DIR/retranslate-ch${start}-${end}.log"
  echo "[BATCH] chapters ${start}-${end} -> $log"
  PYTHONUNBUFFERED=1 "$PYTHON" -u scripts/story_pipeline/translate_chapters_from_db.py \
    --story-id "$STORY_ID" \
    --from-chapter "$start" --to-chapter "$end" \
    --overwrite-translation --overwrite-polish \
    --post-translate queue \
    --num-ctx 16384 \
    --prompt-profile full \
    --limit 0 \
    --ollama-url "$OLLAMA" \
    2>&1 | tee "$log"
  echo "[AUDIT] tier 0-2 dry-run ${start}-${end}"
  "$PYTHON" scripts/story_pipeline/quality_audit.py \
    --story-id "$STORY_ID" \
    --from-chapter "$start" --to-chapter "$end" \
    --tiers 0,1,2 \
    --judge-sample 10 \
    --editor-review off \
    --arc-review off \
    --dry-run \
    --ollama-url "$OLLAMA" \
    2>&1 | tee "$LOG_DIR/audit-ch${start}-${end}.json" || true
  start=$((end + 1))
done

echo "[DONE] full retranslate finished ${FROM_CH}-${TO_CH}"
