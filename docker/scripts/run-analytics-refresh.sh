#!/bin/sh
set -eu

interval="${ANALYTICS_REFRESH_INTERVAL_SECONDS:-3600}"
days="${ANALYTICS_REFRESH_DAYS:-30}"

python docker/scripts/wait_for_db.py

while true; do
  echo "[analytics] refresh start $(date -Iseconds)"

  python scripts/story_pipeline/refresh_story_analytics.py --days "${days}" \
    || echo "[analytics] refresh failed; will retry after ${interval}s"

  python scripts/story_pipeline/consolidate_agent_memory.py --write \
    || echo "[analytics] agent memory consolidate skipped/failed"

  echo "[analytics] sleep ${interval}s"
  sleep "${interval}"
done
