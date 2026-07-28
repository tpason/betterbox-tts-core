#!/usr/bin/env bash
# Deploy public VPS stack files (compose, crawler pipeline code, Caddy) + rebuild services.
# Does not replace .env.public or Postgres volume.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
SYNC_VPS_HOST="${SYNC_VPS_HOST:-root@167.233.211.214}"
SYNC_VPS_PATH="${SYNC_VPS_PATH:-/opt/linhquyen}"
SYNC_VPS_COMPOSE="${SYNC_VPS_COMPOSE:-docker-compose.public.yml}"
SYNC_VPS_ENV="${SYNC_VPS_ENV:-.env.public}"
WITH_READER="${WITH_READER:-1}"
WITH_CRAWL="${WITH_CRAWL:-1}"

echo "[deploy-stack] sync compose + pipeline code → $SYNC_VPS_HOST:$SYNC_VPS_PATH"
ssh -o BatchMode=yes "$SYNC_VPS_HOST" "mkdir -p \
  $(printf %q "$SYNC_VPS_PATH/docker/scripts") \
  $(printf %q "$SYNC_VPS_PATH/scripts/story_pipeline") \
  $(printf %q "$SYNC_VPS_PATH/story_db") \
  $(printf %q "$SYNC_VPS_PATH/story_data")"

# .env.public lives only on the VPS (secrets). Do not rsync .env*.example — often gitignored.
rsync -az \
  "$REPO_ROOT/docker-compose.public.yml" \
  "$SYNC_VPS_HOST:$SYNC_VPS_PATH/"

rsync -az \
  "$REPO_ROOT/docker/Caddyfile.public" \
  "$SYNC_VPS_HOST:$SYNC_VPS_PATH/docker/"

rsync -az \
  "$REPO_ROOT/docker/scripts/" \
  "$SYNC_VPS_HOST:$SYNC_VPS_PATH/docker/scripts/"

rsync -az \
  "$REPO_ROOT/docker/story-pipeline.Dockerfile" \
  "$REPO_ROOT/docker/story-pipeline-requirements.txt" \
  "$SYNC_VPS_HOST:$SYNC_VPS_PATH/docker/"

rsync -az --delete \
  --exclude '__pycache__' --exclude '*.pyc' --exclude '.pytest_cache' \
  "$REPO_ROOT/scripts/story_pipeline/" \
  "$SYNC_VPS_HOST:$SYNC_VPS_PATH/scripts/story_pipeline/"

rsync -az --delete \
  --exclude '__pycache__' --exclude '*.pyc' --exclude 'backups' \
  "$REPO_ROOT/story_db/" \
  "$SYNC_VPS_HOST:$SYNC_VPS_PATH/story_db/"

# rsync can drop +x when source mode is wrong; keep ops scripts executable.
ssh -o BatchMode=yes "$SYNC_VPS_HOST" \
  "chmod +x $(printf %q "$SYNC_VPS_PATH")/docker/scripts/*.sh"

echo "[deploy-stack] compose up (postgres/caddy/crawler; no story-reader unless WITH_READER=1)"
# Use --no-deps so caddy refreshes do not pull story-reader (CI race).
ssh -o BatchMode=yes "$SYNC_VPS_HOST" \
  "cd $(printf %q "$SYNC_VPS_PATH") && \
   docker compose -f $(printf %q "$SYNC_VPS_COMPOSE") --env-file $(printf %q "$SYNC_VPS_ENV") up -d postgres && \
   DEPLOY_DIR=$(printf %q "$SYNC_VPS_PATH") COMPOSE_FILE=$(printf %q "$SYNC_VPS_COMPOSE") ENV_FILE=$(printf %q "$SYNC_VPS_ENV") \
     bash docker/scripts/apply_public_migrations.sh && \
   docker compose -f $(printf %q "$SYNC_VPS_COMPOSE") --env-file $(printf %q "$SYNC_VPS_ENV") up -d --no-deps caddy"

if [ "$WITH_CRAWL" = "1" ]; then
  echo "[deploy-stack] up --build --no-deps story-crawler story-discovery"
  ssh -o BatchMode=yes "$SYNC_VPS_HOST" \
    "cd $(printf %q "$SYNC_VPS_PATH") && \
     docker compose -f $(printf %q "$SYNC_VPS_COMPOSE") --env-file $(printf %q "$SYNC_VPS_ENV") --profile crawl up -d --build --no-deps story-crawler story-discovery"
fi

if [ "$WITH_READER" = "1" ]; then
  bash "$REPO_ROOT/docker/scripts/deploy_public_reader.sh"
fi

echo "[deploy-stack] done"
