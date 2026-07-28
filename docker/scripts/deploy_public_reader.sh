#!/usr/bin/env bash
# Deploy story_reader to the public VPS.
#
# Default (fast, same runtime quality):
#   PREBUILT=1 — rsync source + .next (from local/CI `next build`), package image
#   on VPS without compiling, then warm ISR pages against live Postgres.
#
# Full bake on VPS (slower, ISR HTML filled at build time):
#   PREBUILT=0 bash docker/scripts/deploy_public_reader.sh
#
# Env: SYNC_VPS_HOST SYNC_VPS_PATH SYNC_VPS_COMPOSE SYNC_VPS_ENV READER_SRC PREBUILT
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
SYNC_VPS_HOST="${SYNC_VPS_HOST:-root@167.233.211.214}"
SYNC_VPS_PATH="${SYNC_VPS_PATH:-/opt/linhquyen}"
SYNC_VPS_COMPOSE="${SYNC_VPS_COMPOSE:-docker-compose.public.yml}"
SYNC_VPS_ENV="${SYNC_VPS_ENV:-.env.public}"
READER_SRC="${READER_SRC:-$REPO_ROOT/story_reader}"
READER_BUILD_NETWORK="${READER_BUILD_NETWORK:-linhquyen-public_default}"
PREBUILT="${PREBUILT:-1}"

if [ ! -f "$READER_SRC/Dockerfile" ] && [ ! -f "$READER_SRC/package.json" ]; then
  echo "[deploy-reader] missing reader tree at $READER_SRC" >&2
  exit 1
fi

if [ "$PREBUILT" = "1" ] && [ ! -f "$READER_SRC/.next/BUILD_ID" ]; then
  echo "[deploy-reader] PREBUILT=1 but $READER_SRC/.next/BUILD_ID missing — run npm run build first, or PREBUILT=0" >&2
  exit 1
fi

echo "[deploy-reader] rsync $READER_SRC → $SYNC_VPS_HOST:$SYNC_VPS_PATH/story_reader (PREBUILT=$PREBUILT)"
RSYNC_EXCLUDES=(
  --exclude node_modules
  --exclude .git
  --exclude .claude --exclude .agent --exclude .agents
  --exclude test-results --exclude e2e-report --exclude .cache
  --exclude .next/cache
  # Bind-mounted from story_data/ on the VPS — never wipe via rsync --delete.
  --exclude public/covers
  --exclude public/assets
)
# Keep WebGL media pack on the VPS (gitignored in story_reader).
if [ -d "$READER_SRC/public/assets" ]; then
  echo "[deploy-reader] sync reader-assets → $SYNC_VPS_HOST:$SYNC_VPS_PATH/story_data/reader-assets"
  ssh -o BatchMode=yes "$SYNC_VPS_HOST" "mkdir -p $(printf %q "$SYNC_VPS_PATH/story_data/reader-assets")"
  rsync -az --delete \
    "$READER_SRC/public/assets/" \
    "$SYNC_VPS_HOST:$SYNC_VPS_PATH/story_data/reader-assets/"
fi
if [ "$PREBUILT" != "1" ]; then
  RSYNC_EXCLUDES+=(--exclude .next)
fi
rsync -az --delete "${RSYNC_EXCLUDES[@]}" \
  "$READER_SRC/" "$SYNC_VPS_HOST:$SYNC_VPS_PATH/story_reader/"

echo "[deploy-reader] migrate DB (pending) + build + recreate story-reader"
ssh -o BatchMode=yes "$SYNC_VPS_HOST" \
  "set -euo pipefail
   cd $(printf %q "$SYNC_VPS_PATH")
   chmod +x docker/scripts/*.sh 2>/dev/null || true
   DEPLOY_DIR=$(printf %q "$SYNC_VPS_PATH") COMPOSE_FILE=$(printf %q "$SYNC_VPS_COMPOSE") ENV_FILE=$(printf %q "$SYNC_VPS_ENV") \
     bash docker/scripts/apply_public_migrations.sh
   PASS=\$(grep -E '^POSTGRES_PASSWORD=' $(printf %q "$SYNC_VPS_ENV") | head -1 | cut -d= -f2-)
   SITE=\$(grep -E '^NEXT_PUBLIC_SITE_URL=' $(printf %q "$SYNC_VPS_ENV") | head -1 | cut -d= -f2-)
   WS=\$(grep -E '^NEXT_PUBLIC_READER_WS_URL=' $(printf %q "$SYNC_VPS_ENV") | head -1 | cut -d= -f2- || true)
   PREBUILT=$(printf %q "$PREBUILT")
   NETWORK=$(printf %q "$READER_BUILD_NETWORK")
   BUILD_ARGS=(
     --build-arg NEXT_PUBLIC_SITE_URL=\"\$SITE\"
     --build-arg NEXT_PUBLIC_READER_WS_URL=\"\$WS\"
     --build-arg PREBUILT=\"\$PREBUILT\"
   )
   # VPS has no docker-buildx plugin; classic builder is required.
   export DOCKER_BUILDKIT=0
   if [ \"\$PREBUILT\" = \"1\" ]; then
     # No next compile — only npm ci + copy layers (~1–2 min).
     docker build \"\${BUILD_ARGS[@]}\" \
       -t linhquyen-public-story-reader:latest \
       -f story_reader/Dockerfile \
       story_reader
   else
     # Full next build against live postgres (compose network).
     docker build \
       --network=\"\$NETWORK\" \
       \"\${BUILD_ARGS[@]}\" \
       --build-arg STORY_DATABASE_URL=\"postgresql://betterbox:\${PASS}@postgres:5432/betterbox_story\" \
       -t linhquyen-public-story-reader:latest \
       -f story_reader/Dockerfile \
       story_reader
   fi
   docker compose -f $(printf %q "$SYNC_VPS_COMPOSE") --env-file $(printf %q "$SYNC_VPS_ENV") \
     up -d --no-deps --force-recreate story-reader
  "

echo "[deploy-reader] health + on-demand ISR revalidate (live DB)"
ssh -o BatchMode=yes "$SYNC_VPS_HOST" \
  "set -euo pipefail
   cd $(printf %q "$SYNC_VPS_PATH")
   for i in 1 2 3 4 5 6 7 8 9 10; do
     curl -sf http://127.0.0.1:3000/api/health >/dev/null && break
     sleep 2
   done
   curl -sf http://127.0.0.1:3000/api/health | head -c 200; echo
   TOKEN=\$(grep -E '^READER_REALTIME_TOKEN=' $(printf %q "$SYNC_VPS_ENV") | head -1 | cut -d= -f2-)
   if [ -n \"\$TOKEN\" ]; then
     curl -sf -X POST -H \"Authorization: Bearer \$TOKEN\" \
       http://127.0.0.1:3000/api/admin/revalidate >/dev/null || true
   fi
   for p in / /categories /discover /rankings /updates /dao-luan; do
     curl -sf -o /dev/null \"http://127.0.0.1:3000\$p\" || true
   done
   curl -s http://127.0.0.1:3000/categories | grep -oE '[0-9]+ thể loại' | head -1 || true
  "
echo "[deploy-reader] done"
