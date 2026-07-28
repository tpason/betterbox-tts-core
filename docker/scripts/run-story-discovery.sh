#!/bin/sh
# Periodic hot-story discovery → upsert into Postgres (no chapter download).
# Safe for small VPS: long interval + RAM/CPU gate; avoid Playwright-heavy sources.
set -eu

interval="${DISCOVERY_INTERVAL_SECONDS:-86400}"

python docker/scripts/wait_for_db.py

while true; do
  echo "[discovery] resource check $(date -Iseconds)"

  if ! python docker/scripts/check_resources.py \
      --max-workers 1 \
      --min-free-ram-gb "${DISCOVERY_MIN_FREE_RAM_GB:-1.2}" \
      --max-cpu-percent "${DISCOVERY_MAX_CPU_PERCENT:-80}" \
      --workers-only >/dev/null 2>&1; then
    echo "[discovery] resources too low — skip pass, sleep ${interval}s"
    sleep "${interval}"
    continue
  fi

  echo "[discovery] start $(date -Iseconds)"

  set -- python scripts/story_pipeline/discover_hot_stories.py \
    --pages "${DISCOVERY_PAGES:-2}" \
    --min-chapters "${DISCOVERY_MIN_CHAPTERS:-30}"

  if [ -n "${DISCOVERY_OUTPUT_DIR:-}" ]; then
    export DISCOVERY_OUTPUT_DIR
  fi

  if [ -n "${DISCOVERY_URL_SKIP_STATE:-}" ]; then
    export DISCOVERY_URL_SKIP_STATE
  fi

  if [ -n "${DISCOVERY_SOURCES:-}" ]; then
    # Env often uses commas; argparse expects separate tokens.
    # shellcheck disable=SC2086
    set -- "$@" --sources $(echo "${DISCOVERY_SOURCES}" | tr ',' ' ')
  fi

  if [ "${DISCOVERY_NO_URL_SKIP:-0}" = "1" ]; then
    set -- "$@" --no-url-skip
  fi

  if [ -n "${DISCOVERY_URL_SKIP_STATE:-}" ]; then
    set -- "$@" --url-skip-state "${DISCOVERY_URL_SKIP_STATE}"
  fi

  "$@" || echo "[discovery] run failed; will retry after ${interval}s"

  echo "[discovery] sleep ${interval}s"
  sleep "${interval}"
done
