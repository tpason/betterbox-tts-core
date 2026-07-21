#!/usr/bin/env bash
# Deploy story_reader image on the public VPS (manual or CI).
# Env: SYNC_VPS_HOST SYNC_VPS_PATH SYNC_VPS_COMPOSE SYNC_VPS_ENV
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
SYNC_VPS_HOST="${SYNC_VPS_HOST:-root@167.233.211.214}"
SYNC_VPS_PATH="${SYNC_VPS_PATH:-/opt/linhquyen}"
SYNC_VPS_COMPOSE="${SYNC_VPS_COMPOSE:-docker-compose.public.yml}"
SYNC_VPS_ENV="${SYNC_VPS_ENV:-.env.public}"
READER_SRC="${READER_SRC:-$REPO_ROOT/story_reader}"

if [ ! -f "$READER_SRC/Dockerfile" ] && [ ! -f "$READER_SRC/package.json" ]; then
  echo "[deploy-reader] missing reader tree at $READER_SRC (nested repo not in this checkout?)" >&2
  echo "[deploy-reader] use story_reader's deploy-public workflow, or set READER_SRC=/path/to/story_reader" >&2
  exit 1
fi

echo "[deploy-reader] rsync $READER_SRC → $SYNC_VPS_HOST:$SYNC_VPS_PATH/story_reader"
rsync -az --delete \
  --exclude node_modules --exclude .next --exclude .git \
  --exclude .claude --exclude .agent --exclude .agents \
  --exclude test-results --exclude e2e-report --exclude .cache \
  "$READER_SRC/" "$SYNC_VPS_HOST:$SYNC_VPS_PATH/story_reader/"

echo "[deploy-reader] rebuild story-reader"
ssh -o BatchMode=yes "$SYNC_VPS_HOST" \
  "cd $(printf %q "$SYNC_VPS_PATH") && docker compose -f $(printf %q "$SYNC_VPS_COMPOSE") --env-file $(printf %q "$SYNC_VPS_ENV") up -d --build story-reader"

echo "[deploy-reader] health"
ssh -o BatchMode=yes "$SYNC_VPS_HOST" 'curl -sf http://127.0.0.1:3000/api/health | head -c 200; echo'
echo "[deploy-reader] done"
