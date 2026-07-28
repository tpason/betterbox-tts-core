#!/usr/bin/env bash
# Local DocLN crawl (home IP) → optional discovery → sync content to VPS.
#
# Why local: DocLN sits behind Cloudflare; Hetzner/VPS datacenter IPs get
# "Just a moment..." / 403. Home IPs usually pass with plain requests.
#
# Usage:
#   bash docker/scripts/run_local_docln_crawl.sh
#   DOCLN_LIMIT_STORIES=5 DOCLN_SYNC=0 bash docker/scripts/run_local_docln_crawl.sh
#   DOCLN_DISCOVER=1 bash docker/scripts/run_local_docln_crawl.sh
#
# Env: DOCLN_WORKERS=2 DOCLN_CHAPTER_DELAY=2.0 DOCLN_MIN_CATALOG_CHECK_HOURS=6
#      DOCLN_LIMIT_STORIES=0 DOCLN_ONLY_INCOMPLETE=1 DOCLN_NO_ENQUEUE_POLISH=0
#      DOCLN_DISCOVER=0 DOCLN_DISCOVER_PAGES=2 DOCLN_SYNC=1 DOCLN_SYNC_FORCE=0
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$REPO_ROOT"

PYTHON="${PYTHON:-$REPO_ROOT/viterbox/venv/bin/python}"
LOCK_FILE="${DOCLN_CRAWL_LOCK:-/tmp/betterbox_local_docln.lock}"
LOG_DIR="${DOCLN_LOG_DIR:-$REPO_ROOT/story_db/logs}"
mkdir -p "$LOG_DIR"
export PYTHONPATH="${REPO_ROOT}:${REPO_ROOT}/scripts/story_pipeline:${PYTHONPATH:-}"
export PYTHONUNBUFFERED=1

stamp() { date -Iseconds; }
log() { echo "[docln-local] $(stamp) $*"; }

if ! command -v flock >/dev/null 2>&1; then
  echo "[docln-local] flock not found; refusing to run without overlap protection" >&2
  exit 1
fi

exec 9>"$LOCK_FILE"
if ! flock -n 9; then
  log "skip: another DocLN crawl is still running ($LOCK_FILE)"
  exit 0
fi

workers="${DOCLN_WORKERS:-2}"
chapter_delay="${DOCLN_CHAPTER_DELAY:-2.0}"
min_catalog_hours="${DOCLN_MIN_CATALOG_CHECK_HOURS:-6}"
limit_stories="${DOCLN_LIMIT_STORIES:-0}"
only_incomplete="${DOCLN_ONLY_INCOMPLETE:-1}"
no_enqueue_polish="${DOCLN_NO_ENQUEUE_POLISH:-0}"
do_discover="${DOCLN_DISCOVER:-0}"
discover_pages="${DOCLN_DISCOVER_PAGES:-2}"
do_sync="${DOCLN_SYNC:-1}"
sync_force="${DOCLN_SYNC_FORCE:-0}"

if [ "$do_discover" = "1" ]; then
  log "discover docln pages=${discover_pages}"
  "$PYTHON" scripts/story_pipeline/discover_hot_stories.py \
    --sources docln \
    --pages "$discover_pages" \
    --min-chapters "${DOCLN_DISCOVER_MIN_CHAPTERS:-30}" \
    2>&1 | tee -a "$LOG_DIR/docln_discover.log"
fi

log "crawl docln workers=${workers} limit=${limit_stories} min_catalog_h=${min_catalog_hours}"
set -- "$PYTHON" scripts/story_pipeline/crawl_stories_from_db.py \
  --sources docln \
  --prefer-vi \
  --workers "$workers" \
  --chapter-delay "$chapter_delay" \
  --min-catalog-check-hours "$min_catalog_hours" \
  --claim-finished-cooldown-minutes "${DOCLN_CLAIM_COOLDOWN_MINUTES:-60}" \
  --empty-backoff-hours "${DOCLN_EMPTY_BACKOFF_HOURS:-12}" \
  --failed-backoff-hours "${DOCLN_FAILED_BACKOFF_HOURS:-2}" \
  --chapter-workers "${DOCLN_CHAPTER_WORKERS:-1}"

if [ "$only_incomplete" = "1" ]; then
  set -- "$@" --only-incomplete
fi
if [ "$no_enqueue_polish" = "1" ]; then
  set -- "$@" --no-enqueue-polish
fi
if [ "$limit_stories" != "0" ]; then
  set -- "$@" --limit-stories "$limit_stories"
fi

"$@" 2>&1 | tee -a "$LOG_DIR/docln_crawl.log"
log "crawl done"

if [ "$do_sync" = "1" ]; then
  if [ "$sync_force" = "1" ]; then
    log "sync → VPS (reconcile --apply --force)"
    bash "$REPO_ROOT/docker/scripts/sync_public_reconcile.sh" --apply --force
  else
    log "sync → VPS (reconcile --apply)"
    bash "$REPO_ROOT/docker/scripts/sync_public_reconcile.sh" --apply
  fi
  log "sync done"
else
  log "skip sync (DOCLN_SYNC=0)"
fi
