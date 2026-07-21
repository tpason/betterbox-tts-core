#!/usr/bin/env bash
# Daily local↔VPS sync wrapper for cron (00:00 local).
# Order (VPS crawl enabled):
#   1) pull-content  — new chapters from VPS → local
#   2) pull-reader   — users/bookmarks from VPS → local
#   3) push-content  — polished/local content → VPS
# Skips cleanly when VPS SSH is unreachable.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$REPO_ROOT"

SYNC_VPS_HOST="${SYNC_VPS_HOST:-root@167.233.211.214}"
LOG_DIR="$REPO_ROOT/story_data/sync"
LOG_FILE="$LOG_DIR/cron.log"
LOCK_FILE="${SYNC_CRON_LOCK:-/tmp/betterbox_sync_public.lock}"
mkdir -p "$LOG_DIR"

log() { echo "[$(date -Iseconds)] $*"; }

exec 9>"$LOCK_FILE"
if ! flock -n 9; then
  log "skip: another sync_public_cron is still running"
  exit 0
fi

{
  log "start daily sync host=$SYNC_VPS_HOST"
  if ! ssh -o BatchMode=yes -o ConnectTimeout=12 "$SYNC_VPS_HOST" 'true' 2>/dev/null; then
    log "skip: VPS unreachable (SSH $SYNC_VPS_HOST) — will retry tomorrow"
    exit 0
  fi

  log "pull-content"
  bash "$REPO_ROOT/docker/scripts/sync_public_stack.sh" pull-content
  log "pull-reader"
  bash "$REPO_ROOT/docker/scripts/sync_public_stack.sh" pull-reader
  log "push-content"
  bash "$REPO_ROOT/docker/scripts/sync_public_stack.sh" push-content
  log "done"
} >>"$LOG_FILE" 2>&1
