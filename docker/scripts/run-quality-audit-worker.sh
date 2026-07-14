#!/bin/sh
# Auto quality audit: scan pending chapters → catchup learn → enqueue repair.
set -eu

interval="${QUALITY_AUDIT_IDLE_SECONDS:-60}"

python docker/scripts/wait_for_db.py

while true; do
  echo "[quality-audit] cycle $(date -Iseconds)"

  set -- python scripts/story_pipeline/quality_audit_worker.py \
    --once \
    --limit "${QUALITY_AUDIT_CHAPTER_LIMIT:-30}" \
    --story-limit "${QUALITY_AUDIT_STORY_LIMIT:-20}" \
    --judge-sample "${QUALITY_JUDGE_SAMPLE:-2}" \
    --idle-sleep "${interval}" \
    --ollama-url "${OLLAMA_URL:-http://host.docker.internal:11434}" \
    --judge-model "${QUALITY_JUDGE_MODEL:-qwen3:14b}"

  if [ "${QUALITY_AUDIT_NO_REPAIR:-0}" = "1" ]; then
    set -- "$@" --no-repair
  fi
  if [ "${QUALITY_AUDIT_NO_JUDGE:-0}" = "1" ]; then
    set -- "$@" --no-judge
  else
    if [ -n "${QUALITY_EDITOR_REVIEW:-}" ]; then
      set -- "$@" --editor-review "${QUALITY_EDITOR_REVIEW}"
    fi
    if [ -n "${QUALITY_EDITOR_MODEL:-}" ]; then
      set -- "$@" --editor-model "${QUALITY_EDITOR_MODEL}"
    fi
    if [ -n "${QUALITY_ARC_REVIEW:-}" ]; then
      set -- "$@" --arc-review "${QUALITY_ARC_REVIEW}"
    fi
    if [ -n "${QUALITY_ARC_WINDOW:-}" ]; then
      set -- "$@" --arc-window "${QUALITY_ARC_WINDOW}"
    fi
  fi

  "$@" || echo "[quality-audit] cycle failed; retry after ${interval}s"

  echo "[quality-audit] sleep ${interval}s"
  sleep "${interval}"
done
