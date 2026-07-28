#!/bin/sh
# Unified chapter update loop: re-crawl primary sources + periodic alternate-source merge.
set -eu

crawler_interval="${CRAWLER_INTERVAL_SECONDS:-300}"
alternate_interval="${ALTERNATE_INTERVAL_SECONDS:-21600}"
alternate_enabled="${CHAPTER_UPDATE_ALTERNATE:-1}"
last_alternate_file="${CHAPTER_UPDATE_ALTERNATE_STATE:-/tmp/betterbox-last-alternate}"

python docker/scripts/wait_for_db.py

while true; do
  echo "[chapter-update] resource check $(date -Iseconds)"

  if ! WORKERS=$(python docker/scripts/check_resources.py \
      --max-workers "${CRAWLER_WORKERS:-4}" \
      --min-free-ram-gb "${CRAWLER_MIN_FREE_RAM_GB:-1.0}" \
      --max-cpu-percent "${CRAWLER_MAX_CPU_PERCENT:-85}" \
      --workers-only 2>/dev/null); then
    echo "[chapter-update] resources too low — skip primary pass, sleep ${crawler_interval}s"
    sleep "${crawler_interval}"
    continue
  fi

  echo "[chapter-update] primary crawl workers=${WORKERS} $(date -Iseconds)"

  set -- python scripts/story_pipeline/crawl_stories_from_db.py \
    --workers "${WORKERS}" \
    --min-catalog-check-hours "${CRAWLER_MIN_CATALOG_CHECK_HOURS:-1}" \
    --claim-finished-cooldown-minutes "${CRAWLER_CLAIM_COOLDOWN_MINUTES:-60}" \
    --host-unavailable-reprobe-hours "${CRAWLER_HOST_UNAVAILABLE_REPROBE_HOURS:-12}" \
    --empty-backoff-hours "${CRAWLER_EMPTY_BACKOFF_HOURS:-12}" \
    --failed-backoff-hours "${CRAWLER_FAILED_BACKOFF_HOURS:-2}" \
    --failed-backoff-max-hours "${CRAWLER_FAILED_BACKOFF_MAX_HOURS:-48}" \
    --timeout "${CRAWLER_TIMEOUT:-30}" \
    --retries "${CRAWLER_RETRIES:-5}" \
    --retry-sleep "${CRAWLER_RETRY_SLEEP:-2.0}" \
    --chapter-delay "${CRAWLER_CHAPTER_DELAY:-1.5}" \
    --chapter-workers "${CRAWLER_CHAPTER_WORKERS:-2}" \
    --max-consecutive-content-misses "${CRAWLER_MAX_CONSECUTIVE_CONTENT_MISSES:-1}" \
    --post-translate "${CRAWLER_POST_TRANSLATE:-polish}"

  if [ "${CRAWLER_ONLY_INCOMPLETE:-1}" = "1" ]; then
    set -- "$@" --only-incomplete
  fi

  # Crawl-first mode: raw into DB only; polish later via local/offline worker.
  if [ "${CRAWLER_NO_ENQUEUE_POLISH:-0}" = "1" ]; then
    set -- "$@" --no-enqueue-polish
  fi

  if [ "${CRAWLER_PREFER_VI:-0}" = "1" ]; then
    set -- "$@" --prefer-vi
  fi

  if [ -n "${CRAWLER_SOURCES:-}" ]; then
    # Env often uses commas; argparse expects separate tokens.
    # shellcheck disable=SC2086
    set -- "$@" --sources $(echo "${CRAWLER_SOURCES}" | tr ',' ' ')
  fi

  if [ "${CRAWLER_LIMIT_STORIES:-0}" != "0" ]; then
    set -- "$@" --limit-stories "${CRAWLER_LIMIT_STORIES}"
  fi

  if [ "${CRAWLER_MAX_CHAPTERS:-0}" != "0" ]; then
    set -- "$@" --max-chapters "${CRAWLER_MAX_CHAPTERS}"
  fi

  "$@" || echo "[chapter-update] primary crawl failed; will retry after ${crawler_interval}s"

  if [ "${alternate_enabled}" = "1" ]; then
    now=$(date +%s)
    last=0
    if [ -f "${last_alternate_file}" ]; then
      last=$(cat "${last_alternate_file}")
    fi
    if [ $((now - last)) -ge "${alternate_interval}" ]; then
      sh docker/scripts/run-alternate-pass.sh || true
      date +%s > "${last_alternate_file}"
    fi
  fi

  echo "[chapter-update] sleep ${crawler_interval}s"
  sleep "${crawler_interval}"
done
