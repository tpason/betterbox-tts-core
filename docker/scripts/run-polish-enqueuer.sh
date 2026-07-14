#!/bin/sh
set -eu

interval="${POLISH_ENQUEUE_INTERVAL_SECONDS:-300}"

python docker/scripts/wait_for_db.py

while true; do
  echo "[polish-enqueuer] start $(date -Iseconds)"

  set -- python scripts/story_pipeline/polish_job_enqueue.py \
    --limit "${POLISH_ENQUEUE_LIMIT:-50}"

  if [ "${POLISH_ENQUEUE_NON_VI_ONLY:-1}" = "0" ]; then
    set -- "$@" --no-non-vi-only
  fi

  if [ -n "${POLISH_ENQUEUE_FROM:-}" ] && [ "${POLISH_ENQUEUE_FROM}" != "0" ]; then
    set -- "$@" --from-chapter "${POLISH_ENQUEUE_FROM}"
  fi

  if [ -n "${POLISH_ENQUEUE_TO:-}" ] && [ "${POLISH_ENQUEUE_TO}" != "0" ]; then
    set -- "$@" --to-chapter "${POLISH_ENQUEUE_TO}"
  fi

  "$@" || echo "[polish-enqueuer] run failed; will retry after ${interval}s"

  echo "[polish-enqueuer] sleep ${interval}s"
  sleep "${interval}"
done
