#!/bin/sh
set -eu

interval="${ALTERNATE_INTERVAL_SECONDS:-21600}"

python docker/scripts/wait_for_db.py

while true; do
  sh docker/scripts/run-alternate-pass.sh || echo "[alternate] run failed; will retry after ${interval}s"

  echo "[alternate] sleep ${interval}s"
  sleep "${interval}"
done
