#!/usr/bin/env bash
# SSH local-forward to VPS Postgres (loopback-only publish on the server).
#
# Prerequisites on VPS (docker-compose.public.yml):
#   ports:
#     - "127.0.0.1:5432:5432"
#
# Usage:
#   bash docker/scripts/vps_db_tunnel.sh start   # default
#   bash docker/scripts/vps_db_tunnel.sh status
#   bash docker/scripts/vps_db_tunnel.sh stop
#   bash docker/scripts/vps_db_tunnel.sh check   # pg_isready via tunnel
#
# Env: SYNC_VPS_HOST, VPS_DB_TUNNEL_LOCAL_PORT (default 15432),
#      VPS_DB_TUNNEL_REMOTE_PORT (default 5432), VPS_DB_TUNNEL_PIDFILE
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$REPO_ROOT"

# Optional local secrets (STORY_DATABASE_URL, SYNC_VPS_HOST override).
if [ -f "$REPO_ROOT/.env.vps-remote" ]; then
  set -a
  # shellcheck disable=SC1091
  source "$REPO_ROOT/.env.vps-remote"
  set +a
fi

SYNC_VPS_HOST="${SYNC_VPS_HOST:-root@167.233.211.214}"
LOCAL_PORT="${VPS_DB_TUNNEL_LOCAL_PORT:-15432}"
REMOTE_PORT="${VPS_DB_TUNNEL_REMOTE_PORT:-5432}"
PIDFILE="${VPS_DB_TUNNEL_PIDFILE:-/tmp/betterbox_vps_db_tunnel.pid}"

log() { echo "[vps-db-tunnel] $*"; }

tunnel_running() {
  if [ -f "$PIDFILE" ]; then
    local pid
    pid="$(cat "$PIDFILE" 2>/dev/null || true)"
    if [ -n "${pid:-}" ] && kill -0 "$pid" 2>/dev/null; then
      return 0
    fi
  fi
  # Fallback: detect matching ssh -L (pidfile lost after reboot / kill -9).
  pgrep -f "ssh .* -L 127.0.0.1:${LOCAL_PORT}:127.0.0.1:${REMOTE_PORT} ${SYNC_VPS_HOST}" >/dev/null 2>&1
}

cmd_status() {
  if tunnel_running; then
    local pid
    pid="$(cat "$PIDFILE" 2>/dev/null || pgrep -f "ssh .* -L 127.0.0.1:${LOCAL_PORT}:127.0.0.1:${REMOTE_PORT}" | head -1 || true)"
    log "up pid=${pid:-?} local=127.0.0.1:${LOCAL_PORT} → ${SYNC_VPS_HOST}:127.0.0.1:${REMOTE_PORT}"
    return 0
  fi
  log "down (no tunnel on 127.0.0.1:${LOCAL_PORT})"
  return 1
}

cmd_stop() {
  if [ -f "$PIDFILE" ]; then
    local pid
    pid="$(cat "$PIDFILE" 2>/dev/null || true)"
    if [ -n "${pid:-}" ] && kill -0 "$pid" 2>/dev/null; then
      kill "$pid" 2>/dev/null || true
      # Wait briefly for ssh to exit
      for _ in 1 2 3 4 5; do
        kill -0 "$pid" 2>/dev/null || break
        sleep 0.2
      done
      kill -9 "$pid" 2>/dev/null || true
      log "stopped pid=$pid"
    fi
    rm -f "$PIDFILE"
  fi
  # Clean stray matching tunnels
  pkill -f "ssh .* -L 127.0.0.1:${LOCAL_PORT}:127.0.0.1:${REMOTE_PORT} ${SYNC_VPS_HOST}" 2>/dev/null || true
  log "stop done"
}

cmd_start() {
  if tunnel_running; then
    cmd_status
    return 0
  fi
  rm -f "$PIDFILE"
  log "starting ssh -N -L 127.0.0.1:${LOCAL_PORT}:127.0.0.1:${REMOTE_PORT} ${SYNC_VPS_HOST}"
  # BatchMode: fail fast if key auth missing (no password prompt hang).
  ssh -f -N \
    -o BatchMode=yes \
    -o ExitOnForwardFailure=yes \
    -o ServerAliveInterval=30 \
    -o ServerAliveCountMax=3 \
    -o ConnectTimeout=15 \
    -L "127.0.0.1:${LOCAL_PORT}:127.0.0.1:${REMOTE_PORT}" \
    "$SYNC_VPS_HOST"
  # Resolve pid of the backgrounded ssh
  local pid=""
  sleep 0.3
  pid="$(pgrep -f "ssh .* -L 127.0.0.1:${LOCAL_PORT}:127.0.0.1:${REMOTE_PORT} ${SYNC_VPS_HOST}" | head -1 || true)"
  if [ -z "$pid" ]; then
    log "ERROR: ssh tunnel failed to start (check SSH keys / VPS postgres bind 127.0.0.1:${REMOTE_PORT})"
    exit 1
  fi
  echo "$pid" >"$PIDFILE"
  log "up pid=$pid local=127.0.0.1:${LOCAL_PORT}"
}

cmd_check() {
  if ! tunnel_running; then
    log "ERROR: tunnel down — run: bash docker/scripts/vps_db_tunnel.sh start"
    exit 1
  fi
  if command -v pg_isready >/dev/null 2>&1; then
    if pg_isready -h 127.0.0.1 -p "$LOCAL_PORT" -d betterbox_story >/dev/null 2>&1; then
      log "ok: pg_isready 127.0.0.1:${LOCAL_PORT}"
      return 0
    fi
    log "ERROR: tunnel up but pg_isready failed (is postgres published on VPS 127.0.0.1:${REMOTE_PORT}?)"
    exit 1
  fi
  # Fallback: TCP connect
  if (echo >/dev/tcp/127.0.0.1/"$LOCAL_PORT") >/dev/null 2>&1; then
    log "ok: TCP 127.0.0.1:${LOCAL_PORT} open (pg_isready not installed)"
    return 0
  fi
  log "ERROR: cannot reach 127.0.0.1:${LOCAL_PORT}"
  exit 1
}

CMD="${1:-start}"
case "$CMD" in
  start) cmd_start ;;
  stop) cmd_stop ;;
  status) cmd_status ;;
  check) cmd_check ;;
  restart) cmd_stop; cmd_start ;;
  *)
    echo "usage: $0 {start|stop|status|check|restart}" >&2
    exit 2
    ;;
esac
