#!/usr/bin/env bash
# Sync BetterBox public stack between local pipeline DB and VPS reader DB.
#
#   push-content   local CONTENT tables + covers → VPS
#   pull-content   VPS CONTENT tables → local (after VPS crawl)
#   pull-reader    VPS READER tables → local
#   pull-full      VPS full dump → local (confirm with --yes; before canceling VPS)
#   push-media     covers + story_reader public assets → VPS
#
# Env (defaults match current Hetzner public stack):
#   SYNC_VPS_HOST=root@167.233.211.214
#   SYNC_VPS_PATH=/opt/linhquyen
#   SYNC_VPS_COMPOSE=docker-compose.public.yml
#   SYNC_VPS_ENV=.env.public
#   LOCAL_PGHOST=127.0.0.1 LOCAL_PGPORT=54329 LOCAL_PGUSER=betterbox
#   LOCAL_PGDATABASE=betterbox_story LOCAL_PGPASSWORD=betterbox
#
# Usage:
#   bash docker/scripts/sync_public_stack.sh push-content [--dry-run]
#   bash docker/scripts/sync_public_stack.sh pull-content [--dry-run]
#   bash docker/scripts/sync_public_stack.sh pull-reader [--dry-run]
#   bash docker/scripts/sync_public_stack.sh pull-full --yes
#   bash docker/scripts/sync_public_stack.sh push-media
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$REPO_ROOT"
# shellcheck source=sync_table_sets.sh
source "$REPO_ROOT/docker/scripts/sync_table_sets.sh"

SYNC_VPS_HOST="${SYNC_VPS_HOST:-root@167.233.211.214}"
SYNC_VPS_PATH="${SYNC_VPS_PATH:-/opt/linhquyen}"
SYNC_VPS_COMPOSE="${SYNC_VPS_COMPOSE:-docker-compose.public.yml}"
SYNC_VPS_ENV="${SYNC_VPS_ENV:-.env.public}"
LOCAL_PGHOST="${LOCAL_PGHOST:-127.0.0.1}"
LOCAL_PGPORT="${LOCAL_PGPORT:-54329}"
LOCAL_PGUSER="${LOCAL_PGUSER:-betterbox}"
LOCAL_PGDATABASE="${LOCAL_PGDATABASE:-betterbox_story}"
LOCAL_PGPASSWORD="${LOCAL_PGPASSWORD:-betterbox}"
export PGPASSWORD="$LOCAL_PGPASSWORD"

SYNC_DIR="$REPO_ROOT/story_data/sync"
mkdir -p "$SYNC_DIR"

CMD="${1:-}"
shift || true
DRY_RUN=0
FORCE_YES=0
while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run) DRY_RUN=1 ;;
    --yes) FORCE_YES=1 ;;
    *) echo "unknown arg: $1" >&2; exit 2 ;;
  esac
  shift
done

if [ -z "$CMD" ]; then
  echo "usage: $0 {push-content|pull-content|pull-reader|pull-full|push-media} [--dry-run] [--yes]" >&2
  exit 2
fi

ts_utc() { date -u +%Y%m%d-%H%M%SZ; }
log() { echo "[sync] $*"; }

write_last_sync() {
  local direction="$1" ok="$2" detail="${3:-}"
  mkdir -p "$SYNC_DIR"
  cat > "$SYNC_DIR/last_sync.json" <<EOF
{
  "direction": "$direction",
  "ok": $ok,
  "detail": $(python3 -c 'import json,sys; print(json.dumps(sys.argv[1]))' "$detail"),
  "at": "$(date -u +%Y-%m-%dT%H:%M:%SZ)",
  "vps": "$SYNC_VPS_HOST:$SYNC_VPS_PATH"
}
EOF
}

table_args() {
  # stdin: whitespace-separated table names → pg_dump --table flags
  local t
  for t in $1; do
    printf -- '--table=%s ' "$t"
  done
}

local_psql() {
  psql -h "$LOCAL_PGHOST" -p "$LOCAL_PGPORT" -U "$LOCAL_PGUSER" -d "$LOCAL_PGDATABASE" "$@"
}

local_pg_dump() {
  # Prefer host client (local PG often not in a running named container).
  pg_dump -h "$LOCAL_PGHOST" -p "$LOCAL_PGPORT" -U "$LOCAL_PGUSER" -d "$LOCAL_PGDATABASE" "$@"
}

local_pg_restore() {
  pg_restore -h "$LOCAL_PGHOST" -p "$LOCAL_PGPORT" -U "$LOCAL_PGUSER" -d "$LOCAL_PGDATABASE" "$@"
}

vps_ssh() {
  ssh -o BatchMode=yes -o ConnectTimeout=15 "$SYNC_VPS_HOST" "$@"
}

vps_compose() {
  vps_ssh "cd $(printf %q "$SYNC_VPS_PATH") && docker compose -f $(printf %q "$SYNC_VPS_COMPOSE") --env-file $(printf %q "$SYNC_VPS_ENV") $*"
}

vps_pg_exec() {
  # Run a command inside VPS postgres container; quote each arg for nested ssh.
  local qargs="" a
  for a in "$@"; do
    qargs="$qargs $(printf %q "$a")"
  done
  vps_ssh "cd $(printf %q "$SYNC_VPS_PATH") && docker compose -f $(printf %q "$SYNC_VPS_COMPOSE") --env-file $(printf %q "$SYNC_VPS_ENV") exec -T postgres$qargs"
}

rsync_to_vps() {
  rsync -avz --progress "$@"
}

# Remove VPS /tmp sync artifacts after successful transfer/merge.
# Keep remote dumps on failure so operators can inspect. Local SYNC_DIR dumps are unchanged.
vps_rm_remote_dumps() {
  local path
  [ "$#" -eq 0 ] && return 0
  for path in "$@"; do
    vps_ssh "rm -f $(printf %q "$path")" || true
  done
}

# Keep newest N local dumps matching glob (relative to SYNC_DIR). Avoid disk fill on retries.
prune_local_dumps() {
  local pattern="$1"
  local keep="${2:-2}"
  local f
  local n=0
  # Newest first
  while IFS= read -r f; do
    [ -z "$f" ] && continue
    n=$((n + 1))
    if [ "$n" -gt "$keep" ]; then
      rm -f -- "$f" || true
    fi
  done < <(ls -t "$SYNC_DIR"/$pattern 2>/dev/null || true)
}

push_media() {
  log "push-media → R2 covers + VPS assets"
  if [ "$DRY_RUN" -eq 1 ]; then
    log "dry-run: would upload story_data/covers to R2 and rsync story_reader/public/{assets,background-audio}"
    return 0
  fi
  vps_ssh "mkdir -p $(printf %q "$SYNC_VPS_PATH/story_reader/public")"
  if [ -d "$REPO_ROOT/story_data/covers" ]; then
    "$REPO_ROOT/viterbox/venv/bin/python" "$REPO_ROOT/scripts/story_pipeline/cover_r2.py" \
      --upload-dir "$REPO_ROOT/story_data/covers"
  fi
  if [ -d "$REPO_ROOT/story_reader/public/assets" ]; then
    rsync_to_vps "$REPO_ROOT/story_reader/public/assets/" "$SYNC_VPS_HOST:$SYNC_VPS_PATH/story_reader/public/assets/"
  fi
  if [ -d "$REPO_ROOT/story_reader/public/background-audio" ]; then
    rsync_to_vps \
      "$REPO_ROOT/story_reader/public/background-audio/" \
      "$SYNC_VPS_HOST:$SYNC_VPS_PATH/story_reader/public/background-audio/"
  fi
  write_last_sync "push-media" true "covers+assets"
  log "push-media done"
}

push_content() {
  local stamp dump remote_dump merge_script
  stamp="$(ts_utc)"
  dump="$SYNC_DIR/content_${stamp}.dump"
  remote_dump="/tmp/betterbox_content_${stamp}.dump"
  merge_script="$REPO_ROOT/docker/scripts/sync_merge_content_from_staging.sh"
  log "push-content: dump local CONTENT tables → $dump"
  # shellcheck disable=SC2046
  local_pg_dump -Fc --no-owner --no-acl $(table_args "$CONTENT_TABLES") -f "$dump"
  local bytes
  bytes="$(stat -c %s "$dump")"
  log "dump size=$((bytes / 1000000))MB"
  if [ "$DRY_RUN" -eq 1 ]; then
    log "dry-run: skip scp/restore; dump kept at $dump"
    write_last_sync "push-content" true "dry-run bytes=$bytes"
    return 0
  fi
  log "upload dump + merge script → VPS"
  rsync_to_vps "$dump" "$SYNC_VPS_HOST:$remote_dump"
  rsync_to_vps "$merge_script" "$SYNC_VPS_HOST:/tmp/sync_merge_content_from_staging.sh"
  log "restore CONTENT into staging DB, upsert into live (reader FKs preserved)"
  vps_ssh "set -euo pipefail
    cd $(printf %q "$SYNC_VPS_PATH")
    COMPOSE='docker compose -f $(printf %q "$SYNC_VPS_COMPOSE") --env-file $(printf %q "$SYNC_VPS_ENV")'
    PGID=\$(\$COMPOSE ps -q postgres)
    docker cp $(printf %q "$remote_dump") \"\$PGID\":/tmp/content.dump
    docker cp /tmp/sync_merge_content_from_staging.sh \"\$PGID\":/tmp/sync_merge_content_from_staging.sh
    \$COMPOSE exec -T postgres psql -U betterbox -d postgres -v ON_ERROR_STOP=1 -c \"SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = 'betterbox_push_staging' AND pid <> pg_backend_pid();\" || true
    \$COMPOSE exec -T postgres psql -U betterbox -d postgres -v ON_ERROR_STOP=1 -c 'DROP DATABASE IF EXISTS betterbox_push_staging;'
    \$COMPOSE exec -T postgres psql -U betterbox -d postgres -v ON_ERROR_STOP=1 -c 'CREATE DATABASE betterbox_push_staging OWNER betterbox;'
    set +e
    \$COMPOSE exec -T postgres pg_restore -U betterbox -d betterbox_push_staging --no-owner --no-acl /tmp/content.dump
    rc=\$?
    set -e
    # Exit 1 can be warnings; merge script preflight aborts if any CONTENT table is missing/empty.
    if [ \"\$rc\" -gt 1 ]; then echo \"pg_restore staging failed rc=\$rc\" >&2; exit \"\$rc\"; fi
    if [ \"\$rc\" -eq 1 ]; then echo \"[sync] pg_restore staging returned warnings (1); preflight will validate tables\" >&2; fi
    \$COMPOSE exec -T postgres sh /tmp/sync_merge_content_from_staging.sh
    \$COMPOSE exec -T postgres psql -U betterbox -d postgres -v ON_ERROR_STOP=1 -c 'DROP DATABASE IF EXISTS betterbox_push_staging;'
    # Avoid filling the 75G VPS root: dumps inside the postgres container survive host /tmp rm.
    \$COMPOSE exec -T postgres sh -c 'rm -f /tmp/content.dump /tmp/content_pull.dump /tmp/reader.dump /tmp/full.dump /tmp/sync_merge_content_from_staging.sh' || true
  "
  push_media
  local sc cc ru
  sc="$(vps_pg_exec psql -U betterbox -d betterbox_story -tAc 'SELECT count(*) FROM stories;' | tr -d '[:space:]')"
  cc="$(vps_pg_exec psql -U betterbox -d betterbox_story -tAc 'SELECT count(*) FROM chapters;' | tr -d '[:space:]')"
  ru="$(vps_pg_exec psql -U betterbox -d betterbox_story -tAc 'SELECT count(*) FROM reader_users;' | tr -d '[:space:]')"
  log "VPS counts stories=$sc chapters=$cc reader_users=$ru"
  vps_rm_remote_dumps "$remote_dump" /tmp/sync_merge_content_from_staging.sh
  # content_YYYYMMDD dumps only — do not match content_from_vps_*.dump
  prune_local_dumps 'content_[0-9]*.dump' 2
  write_last_sync "push-content" true "bytes=$bytes stories=$sc chapters=$cc reader_users=$ru"
  log "push-content done"
}

pull_reader() {
  local stamp dump remote_dump
  stamp="$(ts_utc)"
  dump="$SYNC_DIR/reader_${stamp}.dump"
  remote_dump="/tmp/betterbox_reader_${stamp}.dump"
  log "pull-reader: dump READER tables on VPS"
  if [ "$DRY_RUN" -eq 1 ]; then
    log "dry-run: would dump READER_TABLES on VPS and restore locally"
    write_last_sync "pull-reader" true "dry-run"
    return 0
  fi
  # Build pg_dump table flags on remote
  local tflags=""
  local t
  for t in $READER_TABLES; do
    tflags="$tflags --table=$t"
  done
  vps_ssh "set -e; cd $(printf %q "$SYNC_VPS_PATH"); \
    docker compose -f $(printf %q "$SYNC_VPS_COMPOSE") --env-file $(printf %q "$SYNC_VPS_ENV") exec -T postgres \
      pg_dump -U betterbox -d betterbox_story -Fc --no-owner --no-acl $tflags -f /tmp/reader.dump; \
    PGID=\$(docker compose -f $(printf %q "$SYNC_VPS_COMPOSE") --env-file $(printf %q "$SYNC_VPS_ENV") ps -q postgres); \
    docker cp \"\$PGID\":/tmp/reader.dump $(printf %q "$remote_dump")"
  rsync -avz --progress "$SYNC_VPS_HOST:$remote_dump" "$dump"
  # Remote copy no longer needed once local dump is intact.
  vps_rm_remote_dumps "$remote_dump"
  local bytes
  bytes="$(stat -c %s "$dump")"
  log "restore READER → local ($((bytes / 1000))KB)"
  set +e
  local_pg_restore --clean --if-exists --no-owner --no-acl "$dump"
  local rc=$?
  set -e
  if [ "$rc" -gt 1 ]; then
    write_last_sync "pull-reader" false "pg_restore_exit=$rc dump=$dump"
    echo "[sync] ERROR: pg_restore failed (exit $rc). Dump kept at $dump" >&2
    echo "[sync] Tip: if local Postgres is older than VPS, upgrade local or restore dump with matching major." >&2
    exit "$rc"
  fi
  write_last_sync "pull-reader" true "bytes=$bytes"
  log "pull-reader done"
}

pull_full() {
  local stamp dump remote_dump
  stamp="$(ts_utc)"
  dump="$SYNC_DIR/full_${stamp}.dump"
  remote_dump="/tmp/betterbox_full_${stamp}.dump"
  if [ "$FORCE_YES" -ne 1 ] && [ "$DRY_RUN" -ne 1 ]; then
    echo "[sync] pull-full overwrites local DB objects from VPS dump." >&2
    echo "[sync] Re-run with --yes to confirm." >&2
    exit 2
  fi
  log "pull-full: dump entire DB on VPS → $dump"
  if [ "$DRY_RUN" -eq 1 ]; then
    log "dry-run: would full-dump VPS and restore locally"
    write_last_sync "pull-full" true "dry-run"
    return 0
  fi
  vps_ssh "set -e; cd $(printf %q "$SYNC_VPS_PATH"); \
    docker compose -f $(printf %q "$SYNC_VPS_COMPOSE") --env-file $(printf %q "$SYNC_VPS_ENV") exec -T postgres \
      pg_dump -U betterbox -d betterbox_story -Fc --no-owner --no-acl -f /tmp/full.dump; \
    PGID=\$(docker compose -f $(printf %q "$SYNC_VPS_COMPOSE") --env-file $(printf %q "$SYNC_VPS_ENV") ps -q postgres); \
    docker cp \"\$PGID\":/tmp/full.dump $(printf %q "$remote_dump")"
  rsync -avz --progress "$SYNC_VPS_HOST:$remote_dump" "$dump"
  vps_rm_remote_dumps "$remote_dump"
  # Also pull media from VPS
  mkdir -p "$REPO_ROOT/story_data/covers"
  rsync_to_vps "$SYNC_VPS_HOST:$SYNC_VPS_PATH/story_data/covers/" "$REPO_ROOT/story_data/covers/" || true
  # Secrets backup
  vps_ssh "test -f /root/linhquyen-db.secret && cat /root/linhquyen-db.secret" \
    > "$SYNC_DIR/vps_secrets_${stamp}.txt" 2>/dev/null || true
  chmod 600 "$SYNC_DIR/vps_secrets_${stamp}.txt" 2>/dev/null || true
  local bytes
  bytes="$(stat -c %s "$dump")"
  log "restore full dump → local ($((bytes / 1000000))MB)"
  set +e
  local_pg_restore --clean --if-exists --no-owner --no-acl "$dump"
  local rc=$?
  set -e
  if [ "$rc" -gt 1 ]; then
    write_last_sync "pull-full" false "pg_restore_exit=$rc dump=$dump"
    echo "[sync] ERROR: pg_restore failed (exit $rc). Dump kept at $dump — safe offline copy even if restore failed." >&2
    exit "$rc"
  fi
  write_last_sync "pull-full" true "bytes=$bytes dump=$dump"
  log "pull-full done — verify: SELECT count(*) FROM stories; reader_users;"
}

pull_content() {
  local stamp dump remote_dump
  stamp="$(ts_utc)"
  dump="$SYNC_DIR/content_from_vps_${stamp}.dump"
  remote_dump="/tmp/betterbox_content_pull_${stamp}.dump"
  log "pull-content: dump CONTENT tables on VPS"
  if [ "$DRY_RUN" -eq 1 ]; then
    log "dry-run: would dump VPS CONTENT and upsert into local"
    write_last_sync "pull-content" true "dry-run"
    return 0
  fi
  local tflags="" t
  for t in $CONTENT_TABLES; do
    tflags="$tflags --table=$t"
  done
  vps_ssh "set -e; cd $(printf %q "$SYNC_VPS_PATH"); \
    docker compose -f $(printf %q "$SYNC_VPS_COMPOSE") --env-file $(printf %q "$SYNC_VPS_ENV") exec -T postgres \
      pg_dump -U betterbox -d betterbox_story -Fc --no-owner --no-acl $tflags -f /tmp/content_pull.dump; \
    PGID=\$(docker compose -f $(printf %q "$SYNC_VPS_COMPOSE") --env-file $(printf %q "$SYNC_VPS_ENV") ps -q postgres); \
    docker cp \"\$PGID\":/tmp/content_pull.dump $(printf %q "$remote_dump")"
  rsync -avz --progress "$SYNC_VPS_HOST:$remote_dump" "$dump"
  vps_rm_remote_dumps "$remote_dump"

  # Staging on local Postgres 18 container (VPS dumps are PG18).
  # Use globals for EXIT trap — bash unsets `local` before trap runs on failure.
  PULL_STAGE_NAME="betterbox-sync-stage-$$"
  PULL_STAGE_PORT=54330
  # -v: postgres image declares VOLUME /var/lib/postgresql/data. Without -v,
  # docker rm leaves a ~1–2GB anonymous volume after every pull-content.
  # -v: postgres image declares VOLUME /var/lib/postgresql/data. Without -v,
  # docker rm leaves a ~1–2GB anonymous volume after every pull-content.
  docker rm -fv "$PULL_STAGE_NAME" >/dev/null 2>&1 || true
  docker ps -aq --filter name='betterbox-sync-stage-' | while read -r old; do
    [ -n "$old" ] && docker rm -fv "$old" >/dev/null 2>&1 || true
  done
  docker run -d --name "$PULL_STAGE_NAME" \
    -e POSTGRES_USER=betterbox \
    -e POSTGRES_PASSWORD=betterbox \
    -e POSTGRES_DB=betterbox_push_staging \
    -p "127.0.0.1:${PULL_STAGE_PORT}:5432" \
    postgres:18-alpine >/dev/null
  cleanup_pull_stage() { docker rm -fv "${PULL_STAGE_NAME:-}" >/dev/null 2>&1 || true; }
  trap cleanup_pull_stage EXIT
  stage_ready=0
  for _ in $(seq 1 60); do
    if docker exec "$PULL_STAGE_NAME" pg_isready -U betterbox -d betterbox_push_staging >/dev/null 2>&1; then
      stage_ready=1
      break
    fi
    sleep 1
  done
  if [ "$stage_ready" -ne 1 ]; then
    write_last_sync "pull-content" false "staging_not_ready"
    log "ERROR: staging postgres on :${PULL_STAGE_PORT} not ready"
    exit 2
  fi
  docker cp "$dump" "$PULL_STAGE_NAME":/tmp/content.dump
  set +e
  docker exec "$PULL_STAGE_NAME" pg_restore -U betterbox -d betterbox_push_staging --no-owner --no-acl /tmp/content.dump
  local rc=$?
  set -e
  if [ "$rc" -gt 1 ]; then
    write_last_sync "pull-content" false "pg_restore_staging=$rc"
    prune_local_dumps 'content_from_vps_*.dump' 2
    exit "$rc"
  fi

  set +e
  STAGE_PGHOST=127.0.0.1 STAGE_PGPORT="$PULL_STAGE_PORT" STAGE_DB=betterbox_push_staging \
  LIVE_PGHOST="$LOCAL_PGHOST" LIVE_PGPORT="$LOCAL_PGPORT" LIVE_DB="$LOCAL_PGDATABASE" \
  MERGE_MODE=pull \
  PGPASSWORD=betterbox \
    bash "$REPO_ROOT/docker/scripts/sync_merge_content_from_staging.sh"
  rc=$?
  set -e
  if [ "$rc" -ne 0 ]; then
    write_last_sync "pull-content" false "merge_rc=$rc"
    prune_local_dumps 'content_from_vps_*.dump' 2
    exit "$rc"
  fi

  cleanup_pull_stage
  trap - EXIT
  local bytes
  bytes="$(stat -c %s "$dump")"
  prune_local_dumps 'content_from_vps_*.dump' 2
  write_last_sync "pull-content" true "bytes=$bytes"
  log "pull-content done"
}

case "$CMD" in
  push-content) push_content ;;
  pull-content) pull_content ;;
  pull-reader) pull_reader ;;
  pull-full) pull_full ;;
  push-media) push_media ;;
  *)
    echo "unknown command: $CMD" >&2
    exit 2
    ;;
esac
