#!/usr/bin/env bash
# Health probe for public reader. Exit 0 = healthy, 1 = unhealthy.
# Optional: AUTO_RESTART=1 restarts story-reader when checks fail.
# Optional: CRITICAL_ASSET defaults to a GLB that must exist for desktop WebGL.
set -euo pipefail

BASE_URL="${BASE_URL:-http://127.0.0.1:3000}"
CRITICAL_ASSET="${CRITICAL_ASSET:-/assets/xianxia/models/stork.glb}"
AUTO_RESTART="${AUTO_RESTART:-0}"
COMPOSE_FILE="${COMPOSE_FILE:-docker-compose.public.yml}"
ENV_FILE="${ENV_FILE:-.env.public}"
DEPLOY_DIR="${DEPLOY_DIR:-/opt/linhquyen}"

fail() {
  echo "[reader-health] FAIL: $*" >&2
  if [ "$AUTO_RESTART" = "1" ]; then
    echo "[reader-health] restarting story-reader…" >&2
    cd "$DEPLOY_DIR"
    docker compose -f "$COMPOSE_FILE" --env-file "$ENV_FILE" restart story-reader || true
    sleep 5
    if curl -sf "$BASE_URL/api/health" >/dev/null \
      && code=$(curl -s -o /dev/null -w "%{http_code}" "$BASE_URL$CRITICAL_ASSET") \
      && [ "$code" = "200" ]; then
      echo "[reader-health] recovered after restart"
      exit 0
    fi
    echo "[reader-health] still unhealthy after restart" >&2
  fi
  exit 1
}

health=$(curl -sf "$BASE_URL/api/health" || true)
echo "$health" | grep -q '"ok":true' || fail "api/health not ok ($health)"

home_code=$(curl -s -o /dev/null -w "%{http_code}" "$BASE_URL/")
[ "$home_code" = "200" ] || fail "homepage HTTP $home_code"

asset_code=$(curl -s -o /dev/null -w "%{http_code}" "$BASE_URL$CRITICAL_ASSET")
[ "$asset_code" = "200" ] || fail "critical asset $CRITICAL_ASSET HTTP $asset_code"

echo "[reader-health] ok websocket=$(echo "$health" | grep -o '"websocket":[^,]*' || true)"
