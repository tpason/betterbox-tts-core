#!/usr/bin/env bash
# Local ComfyUI cover gen against VPS Postgres (SSH tunnel), then optional push-media.
#
# Usage:
#   bash docker/scripts/vps_db_tunnel.sh start
#   bash docker/scripts/run_local_cover_gen.sh --missing-local --limit 20 --write
#   COVER_PUSH_MEDIA=0 bash docker/scripts/run_local_cover_gen.sh --missing-only --limit 5 --write
#
# Env: COVER_PUSH_MEDIA=1 (default when --write + USE_VPS_DB=1)
#      COVER_CLEAN_LOCAL=1 (default after successful push-media) — free local disk
# Extra args are passed to generate_story_cover_comfy.py.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$REPO_ROOT"

PYTHON="${PYTHON:-$REPO_ROOT/viterbox/venv/bin/python}"
use_vps_db="${USE_VPS_DB:-1}"
push_media="${COVER_PUSH_MEDIA:-}"
clean_local="${COVER_CLEAN_LOCAL:-}"
export PYTHONPATH="${REPO_ROOT}:${REPO_ROOT}/scripts/story_pipeline:${PYTHONPATH:-}"
export PYTHONUNBUFFERED=1

log() { echo "[cover-local] $*"; }

clean_local_covers() {
  local n1 n2
  n1="$(find "$REPO_ROOT/story_data/covers" -type f ! -name '.gitkeep' 2>/dev/null | wc -l | tr -d ' ')"
  find "$REPO_ROOT/story_data/covers" -type f ! -name '.gitkeep' -delete 2>/dev/null || true
  if [ -d "$REPO_ROOT/story_reader/public/covers" ]; then
    find "$REPO_ROOT/story_reader/public/covers" -type f ! -name '.gitkeep' -delete 2>/dev/null || true
    find "$REPO_ROOT/story_reader/public/covers" -type l ! -exec test -e {} \; -delete 2>/dev/null || true
  fi
  n2="$(find "$REPO_ROOT/story_data/covers" -type f ! -name '.gitkeep' 2>/dev/null | wc -l | tr -d ' ')"
  log "clean local covers (removed ~${n1} files, left=${n2})"
}

if [ "$use_vps_db" = "1" ]; then
  if [ -f "$REPO_ROOT/.env.vps-remote" ]; then
    set -a
    # shellcheck disable=SC1091
    source "$REPO_ROOT/.env.vps-remote"
    set +a
  fi
  if [ -z "${STORY_DATABASE_URL:-}" ]; then
    log "ERROR: USE_VPS_DB=1 requires STORY_DATABASE_URL (.env.vps-remote)"
    exit 1
  fi
  export STORY_DATABASE_URL
  bash "$REPO_ROOT/docker/scripts/vps_db_tunnel.sh" start
  bash "$REPO_ROOT/docker/scripts/vps_db_tunnel.sh" check
  log "STORY_DATABASE_URL → VPS tunnel"
fi

# Default: upload resized covers to R2 after a successful --write (VPS disk is not the image store).
has_write=0
for a in "$@"; do
  if [ "$a" = "--write" ]; then
    has_write=1
    break
  fi
done
if [ -z "$push_media" ]; then
  if [ "$has_write" = "1" ] && [ "$use_vps_db" = "1" ]; then
    push_media=1
  else
    push_media=0
  fi
fi
# Default: clean local after a successful push-media (VPS is source of truth for PNGs).
if [ -z "$clean_local" ]; then
  if [ "$push_media" = "1" ]; then
    clean_local=1
  else
    clean_local=0
  fi
fi

log "generate_story_cover_comfy.py $*"
"$PYTHON" scripts/story_pipeline/generate_story_cover_comfy.py "$@"
rc=$?
if [ "$rc" -ne 0 ]; then
  exit "$rc"
fi

if [ "$push_media" = "1" ]; then
  log "push-media → VPS (story_data/covers)"
  bash "$REPO_ROOT/docker/scripts/sync_public_stack.sh" push-media
  log "push-media done"
  if [ "$clean_local" = "1" ]; then
    clean_local_covers
  else
    log "skip clean local (COVER_CLEAN_LOCAL=0)"
  fi
else
  log "skip push-media (COVER_PUSH_MEDIA=0 or dry-run)"
fi
