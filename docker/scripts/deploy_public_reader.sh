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
READER_BUILD_NETWORK="${READER_BUILD_NETWORK:-linhquyen-public_default}"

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

echo "[deploy-reader] rebuild story-reader (classic builder + postgres network for ISR)"
# BuildKit rejects --network=<compose network>; classic builder can join it so
# next build reaches hostname `postgres` and ISR pages bake with real data.
ssh -o BatchMode=yes "$SYNC_VPS_HOST" \
  "set -euo pipefail
   cd $(printf %q "$SYNC_VPS_PATH")
   PASS=\$(grep -E '^POSTGRES_PASSWORD=' $(printf %q "$SYNC_VPS_ENV") | head -1 | cut -d= -f2-)
   SITE=\$(grep -E '^NEXT_PUBLIC_SITE_URL=' $(printf %q "$SYNC_VPS_ENV") | head -1 | cut -d= -f2-)
   WS=\$(grep -E '^NEXT_PUBLIC_READER_WS_URL=' $(printf %q "$SYNC_VPS_ENV") | head -1 | cut -d= -f2- || true)
   export DOCKER_BUILDKIT=0
   docker build \
     --network=$(printf %q "$READER_BUILD_NETWORK") \
     --build-arg NEXT_PUBLIC_SITE_URL=\"\$SITE\" \
     --build-arg NEXT_PUBLIC_READER_WS_URL=\"\$WS\" \
     --build-arg STORY_DATABASE_URL=\"postgresql://betterbox:\${PASS}@postgres:5432/betterbox_story\" \
     -t linhquyen-public-story-reader:latest \
     -f story_reader/Dockerfile \
     story_reader
   docker compose -f $(printf %q "$SYNC_VPS_COMPOSE") --env-file $(printf %q "$SYNC_VPS_ENV") \
     up -d --no-deps --force-recreate story-reader
  "

echo "[deploy-reader] health"
ssh -o BatchMode=yes "$SYNC_VPS_HOST" 'curl -sf http://127.0.0.1:3000/api/health | head -c 200; echo'
echo "[deploy-reader] done"
