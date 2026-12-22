#!/usr/bin/env bash
# Local FanMTL crawl (home IP) → write into VPS Postgres via SSH tunnel.
#
# Why local: FanMTL often returns 403 on novel/chapter URLs from VPS/datacenter
# IPs while the homepage still looks fine. Home IPs usually pass.
#
# Usage:
#   bash docker/scripts/vps_db_tunnel.sh start
#   bash docker/scripts/run_local_fanmtl_crawl.sh
#   FANMTL_LIMIT_STORIES=5 bash docker/scripts/run_local_fanmtl_crawl.sh
#
# Env: FANMTL_WORKERS=2 FANMTL_CHAPTER_DELAY=1.5 FANMTL_MIN_CATALOG_CHECK_HOURS=0
#      FANMTL_LIMIT_STORIES=0 FANMTL_ONLY_INCOMPLETE=1 FANMTL_NO_ENQUEUE_POLISH=1
#      USE_VPS_DB=1 FANMTL_WORKER_ID=local-fanmtl
#      FANMTL_HOST_UNAVAILABLE_REPROBE_HOURS=0  # claim stories VPS marked unavailable
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$REPO_ROOT"

PYTHON="${PYTHON:-$REPO_ROOT/viterbox/venv/bin/python}"
LOCK_FILE="${FANMTL_CRAWL_LOCK:-/tmp/betterbox_local_fanmtl.lock}"
LOG_DIR="${FANMTL_LOG_DIR:-$REPO_ROOT/story_db/logs}"
mkdir -p "$LOG_DIR"
export PYTHONPATH="${REPO_ROOT}:${REPO_ROOT}/scripts/story_pipeline:${PYTHONPATH:-}"
export PYTHONUNBUFFERED=1

stamp() { date -Iseconds; }
log() { echo "[fanmtl-local] $(stamp) $*"; }

if ! command -v flock >/dev/null 2>&1; then
  echo "[fanmtl-local] flock not found; refusing to run without overlap protection" >&2
  exit 1
fi

exec 9>"$LOCK_FILE"
if ! flock -n 9; then
  log "skip: another FanMTL crawl is still running ($LOCK_FILE)"
  exit 0
fi

use_vps_db="${USE_VPS_DB:-1}"
workers="${FANMTL_WORKERS:-2}"
chapter_delay="${FANMTL_CHAPTER_DELAY:-1.5}"
min_catalog_hours="${FANMTL_MIN_CATALOG_CHECK_HOURS:-0}"
limit_stories="${FANMTL_LIMIT_STORIES:-0}"
# 0: many FanMTL rows are is_completed but still missing raw downloads.
only_incomplete="${FANMTL_ONLY_INCOMPLETE:-0}"
no_enqueue_polish="${FANMTL_NO_ENQUEUE_POLISH:-1}"
worker_id="${FANMTL_WORKER_ID:-local-fanmtl}"
# Default 0: VPS marks these unavailable; local must reclaim immediately.
host_reprobe_hours="${FANMTL_HOST_UNAVAILABLE_REPROBE_HOURS:-0}"

if [ "$use_vps_db" = "1" ]; then
  if [ -f "$REPO_ROOT/.env.vps-remote" ]; then
    set -a
    # shellcheck disable=SC1091
    source "$REPO_ROOT/.env.vps-remote"
    set +a
  fi
  if [ -z "${STORY_DATABASE_URL:-}" ]; then
    log "ERROR: USE_VPS_DB=1 requires STORY_DATABASE_URL (copy .env.vps-remote.example → .env.vps-remote)"
    exit 1
  fi
  export STORY_DATABASE_URL
  log "USE_VPS_DB=1 — ensuring SSH tunnel"
  bash "$REPO_ROOT/docker/scripts/vps_db_tunnel.sh" start
  bash "$REPO_ROOT/docker/scripts/vps_db_tunnel.sh" check
  log "STORY_DATABASE_URL → tunnel"
else
  log "USE_VPS_DB=0 — local Postgres"
fi

log "crawl fanmtl workers=${workers} limit=${limit_stories} min_catalog_h=${min_catalog_hours} host_reprobe_h=${host_reprobe_hours} worker_id=${worker_id}"
set -- "$PYTHON" scripts/story_pipeline/crawl_stories_from_db.py \
  --sources fanmtl \
  --workers "$workers" \
  --worker-id "$worker_id" \
  --chapter-delay "$chapter_delay" \
  --min-catalog-check-hours "$min_catalog_hours" \
  --claim-finished-cooldown-minutes "${FANMTL_CLAIM_COOLDOWN_MINUTES:-30}" \
  --empty-backoff-hours "${FANMTL_EMPTY_BACKOFF_HOURS:-6}" \
  --failed-backoff-hours "${FANMTL_FAILED_BACKOFF_HOURS:-2}" \
  --chapter-workers "${FANMTL_CHAPTER_WORKERS:-1}" \
  --host-unavailable-reprobe-hours "$host_reprobe_hours"

if [ "$only_incomplete" = "1" ]; then
  set -- "$@" --only-incomplete
fi
if [ "$no_enqueue_polish" = "1" ]; then
  set -- "$@" --no-enqueue-polish
fi
if [ "$limit_stories" != "0" ]; then
  set -- "$@" --limit-stories "$limit_stories"
fi

"$@" 2>&1 | tee -a "$LOG_DIR/fanmtl_crawl.log"
log "crawl done"
