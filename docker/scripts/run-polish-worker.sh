#!/bin/sh
set -eu

interval="${POLISH_INTERVAL_SECONDS:-30}"

python docker/scripts/wait_for_db.py

while true; do
  echo "[polish] resource check $(date -Iseconds)"

  if ! WORKERS=$(python docker/scripts/check_resources.py \
      --max-workers "${POLISH_WORKERS:-1}" \
      --min-free-ram-gb "${POLISH_MIN_FREE_RAM_GB:-2.0}" \
      --max-cpu-percent "${POLISH_MAX_CPU_PERCENT:-80}" \
      --workers-only 2>/dev/null); then
    echo "[polish] resources too low - skip batch, sleep ${interval}s"
    sleep "${interval}"
    continue
  fi

  set -- python scripts/story_pipeline/polish_worker.py \
    --workers "${WORKERS}" \
    --batch-size "${WORKERS}" \
    --once \
    --ollama-url "${OLLAMA_URL:-http://host.docker.internal:11434}" \
    --vi-model "${POLISH_VI_MODEL:-qwen3:14b}" \
    --translate-model "${POLISH_TRANSLATE_MODEL:-qwen3:14b}" \
    --post-translate "${POLISH_POST_TRANSLATE:-polish}" \
    --claim-order "${POLISH_CLAIM_ORDER:-non-vi-rank-tier}" \
    --char-map-text-source "${POLISH_CHAR_MAP_TEXT_SOURCE:-auto}" \
    --char-map-min-frequency "${POLISH_CHAR_MAP_MIN_FREQUENCY:-1}" \
    --char-map-create-cooldown "${POLISH_CHAR_MAP_CREATE_COOLDOWN:-30}"

  if [ -n "${POLISH_STORY_MEMORY_DIR:-}" ]; then
    set -- "$@" --story-memory-dir "${POLISH_STORY_MEMORY_DIR}"
  fi

  if [ "${POLISH_FAIL_ON_STORY_MEMORY_ISSUES:-0}" = "1" ]; then
    set -- "$@" --fail-on-story-memory-issues
  fi

  if [ -n "${POLISH_SOURCE_CODES:-}" ]; then
    for source_code in ${POLISH_SOURCE_CODES}; do
      set -- "$@" --source-code "$source_code"
    done
  fi

  if [ -n "${POLISH_NUM_CTX:-}" ]; then
    set -- "$@" --num-ctx "${POLISH_NUM_CTX}"
  fi

  if [ -n "${POLISH_TERM_FIX_PASS:-}" ]; then
    set -- "$@" --term-fix-pass "${POLISH_TERM_FIX_PASS}"
  fi

  if [ -n "${POLISH_QUALITY_GATE:-}" ]; then
    set -- "$@" --quality-gate "${POLISH_QUALITY_GATE}"
  fi

  if [ "${POLISH_AUTO_QUALITY_REPAIR:-1}" = "0" ]; then
    set -- "$@" --no-auto-quality-repair
  fi

  if [ "${POLISH_AUTO_QUALITY_LOOP:-1}" = "0" ]; then
    set -- "$@" --no-auto-quality-loop
  fi

  if [ -n "${POLISH_QUALITY_INLINE_RETRIES:-}" ]; then
    set -- "$@" --quality-inline-retries "${POLISH_QUALITY_INLINE_RETRIES}"
  fi

  if [ -n "${POLISH_CHAPTER_QUALITY_RETRIES:-}" ]; then
    set -- "$@" --chapter-quality-retries "${POLISH_CHAPTER_QUALITY_RETRIES}"
  fi

  if [ "${POLISH_AUTO_ENQUEUE:-1}" = "0" ]; then
    set -- "$@" --no-auto-enqueue-pending
  fi

  if [ -n "${POLISH_ENQUEUE_FROM:-}" ] && [ "${POLISH_ENQUEUE_FROM}" != "0" ]; then
    set -- "$@" --enqueue-from-chapter "${POLISH_ENQUEUE_FROM}"
  fi

  if [ -n "${POLISH_ENQUEUE_TO:-}" ] && [ "${POLISH_ENQUEUE_TO}" != "0" ]; then
    set -- "$@" --enqueue-to-chapter "${POLISH_ENQUEUE_TO}"
  fi

  if [ -n "${POLISH_AUTO_ENQUEUE_LIMIT:-}" ]; then
    set -- "$@" --auto-enqueue-limit "${POLISH_AUTO_ENQUEUE_LIMIT}"
  fi

  if [ -n "${POLISH_LLM_JUDGE:-}" ]; then
    set -- "$@" --llm-judge "${POLISH_LLM_JUDGE}"
  fi

  if [ "${POLISH_NO_SAVE_FILES:-1}" = "1" ]; then
    set -- "$@" --no-save-files
  fi

  "$@" || echo "[polish] batch failed; will retry after ${interval}s"

  echo "[polish] sleep ${interval}s"
  sleep "${interval}"
done
