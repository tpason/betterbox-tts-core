#!/usr/bin/env bash
# Reconcile local ↔ VPS when the local machine is on.
#
# VPS is always-on (crawl + reader). Local is intermittent (polish/TTS).
# Policy: do NOT cron this continuously. Sync after translate/polish batches
# finish (push-content), or run --apply manually when idle.
# --apply skips while cover --write or translate/polish jobs are running.
#
# Usage:
#   bash docker/scripts/sync_public_reconcile.sh --check          # print diff; exit 1 if drift
#   bash docker/scripts/sync_public_reconcile.sh --apply          # sync if drift (default)
#   bash docker/scripts/sync_public_reconcile.sh --apply --force  # sync even if equal / override skips
#set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$REPO_ROOT"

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

SYNC_RETRY_MAX="${SYNC_RETRY_MAX:-6}"
SYNC_RETRY_SLEEP="${SYNC_RETRY_SLEEP:-300}"

LOG_DIR="$REPO_ROOT/story_data/sync"
LOG_FILE="$LOG_DIR/reconcile.log"
LOCK_FILE="${SYNC_CRON_LOCK:-/tmp/betterbox_sync_public.lock}"
SNAP_FILE="$LOG_DIR/last_reconcile.json"
mkdir -p "$LOG_DIR"

MODE="apply" # check | apply
FORCE=0
for arg in "$@"; do
  case "$arg" in
    --check) MODE="check" ;;
    --apply) MODE="apply" ;;
    --force) FORCE=1 ;;
    -h|--help)
      sed -n '2,16p' "$0" | sed 's/^# \?//'
      exit 0
      ;;
    *)
      echo "unknown arg: $arg" >&2
      exit 2
      ;;
  esac
done

log() { echo "[$(date -Iseconds)] $*"; }

# One TSV line:
# stories chapters polished chapters_updated polished_at covers_local reader_users reader_updated
FINGERPRINT_SQL=$(cat <<'SQL'
SELECT
  (SELECT count(*)::text FROM stories),
  (SELECT count(*)::text FROM chapters),
  (SELECT count(*)::text FROM chapters WHERE COALESCE(is_polished, false)),
  (SELECT COALESCE(to_char(max(updated_at) AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"'), '') FROM chapters),
  (SELECT COALESCE(to_char(max(polished_at) AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"'), '') FROM chapters),
  (SELECT count(*)::text FROM stories WHERE cover_image_url LIKE '/covers/%'),
  (SELECT count(*)::text FROM reader_users),
  (SELECT COALESCE(to_char(max(updated_at) AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"'), '') FROM reader_users);
SQL
)

cover_job_running() {
  # Avoid pull/push racing local Comfy cover writes (lost cover_image_url).
  pgrep -f 'generate_story_cover_comfy.py.*--write' >/dev/null 2>&1
}

# Translate/polish in flight — do not pull-content (clobber) or push half-done chapters.
# Sync only after a full batch finishes (e.g. run_soldier_bulk_gated.sh push-content).
polish_job_running() {
  pgrep -f 'run_novel_bulk_gated\.py|run_soldier_bulk_gated\.sh|run_novel_translation\.py' >/dev/null 2>&1 \
    || pgrep -f 'polish_worker\.py|repolish_story_from_db\.py|translate_chapters_from_db\.py' >/dev/null 2>&1
}

local_fp() {
  psql -h "$LOCAL_PGHOST" -p "$LOCAL_PGPORT" -U "$LOCAL_PGUSER" -d "$LOCAL_PGDATABASE" \
    -v ON_ERROR_STOP=1 -tA -F $'\t' -c "$FINGERPRINT_SQL" | head -n1 | tr -d '\r'
}

vps_ssh() {
  ssh -o BatchMode=yes -o ConnectTimeout=15 "$SYNC_VPS_HOST" "$@"
}

vps_ready() {
  ssh -o BatchMode=yes -o ConnectTimeout=12 "$SYNC_VPS_HOST" \
    "cd $(printf %q "$SYNC_VPS_PATH") && \
     docker compose -f $(printf %q "$SYNC_VPS_COMPOSE") --env-file $(printf %q "$SYNC_VPS_ENV") \
       exec -T postgres pg_isready -U betterbox -d betterbox_story" >/dev/null 2>&1
}

vps_fp() {
  local qsql
  qsql="$(printf %q "$FINGERPRINT_SQL")"
  vps_ssh "cd $(printf %q "$SYNC_VPS_PATH") && \
    docker compose -f $(printf %q "$SYNC_VPS_COMPOSE") --env-file $(printf %q "$SYNC_VPS_ENV") \
      exec -T postgres psql -U betterbox -d betterbox_story -v ON_ERROR_STOP=1 -tA -F \$'\\t' -c $qsql" \
    | head -n1 | tr -d '\r'
}

parse_fp() {
  # sets: *_stories *_chapters *_polished *_ch_upd *_pol_at *_covers *_readers *_r_upd
  local prefix="$1" line="$2"
  IFS=$'\t' read -r \
    "${prefix}_stories" "${prefix}_chapters" "${prefix}_polished" \
    "${prefix}_ch_upd" "${prefix}_pol_at" "${prefix}_covers" \
    "${prefix}_readers" "${prefix}_r_upd" \
    <<<"$line"
}

write_snap() {
  local need_content="$1" need_reader="$2" action="$3"
  cat >"$SNAP_FILE" <<EOF
{
  "at": "$(date -u +%Y-%m-%dT%H:%M:%SZ)",
  "action": $(python3 -c 'import json,sys; print(json.dumps(sys.argv[1]))' "$action"),
  "need_content": $need_content,
  "need_reader": $need_reader,
  "local": {
    "stories": $L_stories, "chapters": $L_chapters, "polished": $L_polished,
    "covers_local": $L_covers,
    "chapters_updated": $(python3 -c 'import json,sys; print(json.dumps(sys.argv[1]))' "$L_ch_upd"),
    "polished_at_max": $(python3 -c 'import json,sys; print(json.dumps(sys.argv[1]))' "$L_pol_at"),
    "reader_users": $L_readers,
    "reader_updated": $(python3 -c 'import json,sys; print(json.dumps(sys.argv[1]))' "$L_r_upd")
  },
  "vps": {
    "stories": $V_stories, "chapters": $V_chapters, "polished": $V_polished,
    "covers_local": $V_covers,
    "chapters_updated": $(python3 -c 'import json,sys; print(json.dumps(sys.argv[1]))' "$V_ch_upd"),
    "polished_at_max": $(python3 -c 'import json,sys; print(json.dumps(sys.argv[1]))' "$V_pol_at"),
    "reader_users": $V_readers,
    "reader_updated": $(python3 -c 'import json,sys; print(json.dumps(sys.argv[1]))' "$V_r_upd")
  },
  "vps_host": "$SYNC_VPS_HOST:$SYNC_VPS_PATH"
}
EOF
}

run_steps() {
  local need_content="$1" need_reader="$2"
  if [ "$need_content" -eq 1 ]; then
    log "pull-content (VPS crawl → local)"
    bash "$REPO_ROOT/docker/scripts/sync_public_stack.sh" pull-content || return $?
  fi
  if [ "$need_reader" -eq 1 ]; then
    log "pull-reader (VPS reader → local)"
    bash "$REPO_ROOT/docker/scripts/sync_public_stack.sh" pull-reader || return $?
  fi
  if [ "$need_content" -eq 1 ]; then
    log "push-content (local polish → VPS)"
    bash "$REPO_ROOT/docker/scripts/sync_public_stack.sh" push-content || return $?
  fi
  return 0
}

exec 9>"$LOCK_FILE"
if ! flock -n 9; then
  log "skip: another sync_public reconcile/cron is still running"
  # check must not look like "in sync"
  [ "$MODE" = "check" ] && exit 3
  exit 0
fi

# --check prints to stdout; --apply logs to reconcile.log (and stdout when interactive).
if [ "$MODE" = "apply" ]; then
  exec >>"$LOG_FILE" 2>&1
fi

log "reconcile mode=$MODE host=$SYNC_VPS_HOST"

if [ "$MODE" = "apply" ] && [ "$FORCE" -eq 0 ] && cover_job_running; then
  log "skip: local cover job running (generate_story_cover_comfy.py --write) — avoid racing cover_image_url"
  exit 0
fi

if [ "$MODE" = "apply" ] && [ "$FORCE" -eq 0 ] && polish_job_running; then
  log "skip: local translate/polish running — sync only after batch done (push-content / --force)"
  exit 0
fi

if ! vps_ready; then
  log "ERROR: VPS not ready (SSH or postgres)"
  exit 1
fi

L_LINE="$(local_fp)"
V_LINE="$(vps_fp)"
if [ -z "$L_LINE" ] || [ -z "$V_LINE" ]; then
  log "ERROR: empty fingerprint local='${L_LINE}' vps='${V_LINE}'"
  exit 1
fi

parse_fp L "$L_LINE"
parse_fp V "$V_LINE"

need_content=0
need_reader=0
if [ "$L_stories" != "$V_stories" ] || [ "$L_chapters" != "$V_chapters" ] \
  || [ "$L_polished" != "$V_polished" ] || [ "$L_ch_upd" != "$V_ch_upd" ] \
  || [ "$L_pol_at" != "$V_pol_at" ] || [ "$L_covers" != "$V_covers" ]; then
  need_content=1
fi
if [ "$L_readers" != "$V_readers" ] || [ "$L_r_upd" != "$V_r_upd" ]; then
  need_reader=1
fi

log "local stories=$L_stories chapters=$L_chapters polished=$L_polished covers=$L_covers ch_upd=$L_ch_upd pol_at=$L_pol_at readers=$L_readers r_upd=$L_r_upd"
log "vps   stories=$V_stories chapters=$V_chapters polished=$V_polished covers=$V_covers ch_upd=$V_ch_upd pol_at=$V_pol_at readers=$V_readers r_upd=$V_r_upd"
log "drift content=$need_content reader=$need_reader"

if [ "$MODE" = "check" ]; then
  if cover_job_running; then
    log "note: local cover job running — --apply would skip until it finishes"
  fi
  if polish_job_running; then
    log "note: local translate/polish running — --apply would skip until batch finishes"
  fi
  write_snap "$need_content" "$need_reader" "check"
  if [ "$need_content" -eq 0 ] && [ "$need_reader" -eq 0 ]; then
    log "in sync"
    exit 0
  fi
  log "drift detected"
  exit 1
fi

if [ "$FORCE" -eq 0 ] && [ "$need_content" -eq 0 ] && [ "$need_reader" -eq 0 ]; then
  write_snap 0 0 "skip-in-sync"
  log "skip: already in sync"
  exit 0
fi

if [ "$FORCE" -eq 1 ]; then
  need_content=1
  need_reader=1
  log "force: full pull-content → pull-reader → push-content"
  if cover_job_running; then
    log "WARN: --force while cover job running; race possible on cover_image_url"
  fi
  if polish_job_running; then
    log "WARN: --force while translate/polish running; pull may clobber in-progress chapters"
  fi
fi

attempt=1
while [ "$attempt" -le "$SYNC_RETRY_MAX" ]; do
  if ! vps_ready; then
    log "attempt $attempt/$SYNC_RETRY_MAX: VPS not ready — retry in ${SYNC_RETRY_SLEEP}s"
  else
    set +e
    run_steps "$need_content" "$need_reader"
    rc=$?
    set -e
    if [ "$rc" -eq 0 ]; then
      # Refresh fingerprints after sync for the stamp.
      L_LINE="$(local_fp)"; V_LINE="$(vps_fp)"
      parse_fp L "$L_LINE"; parse_fp V "$V_LINE"
      write_snap "$need_content" "$need_reader" "synced"
      log "done"
      exit 0
    fi
    # Merge upsert / natural-key conflicts are permanent until code fix — do not
    # re-download dumps 6× (fills story_data/sync and can OOM staging PG).
    if [ "$rc" -eq 3 ]; then
      log "attempt $attempt/$SYNC_RETRY_MAX: permanent merge failure rc=3 — stop retries"
      break
    fi
    log "attempt $attempt/$SYNC_RETRY_MAX: sync failed rc=$rc — retry in ${SYNC_RETRY_SLEEP}s"
  fi
  if [ "$attempt" -ge "$SYNC_RETRY_MAX" ]; then
    break
  fi
  sleep "$SYNC_RETRY_SLEEP"
  attempt=$((attempt + 1))
done

write_snap "$need_content" "$need_reader" "failed"
log "FAILED after $SYNC_RETRY_MAX attempts"
exit 1
