#!/usr/bin/env bash
# Apply pending story_db/migrations/*.sql on the public VPS Postgres.
#
# Tracks applied filenames in public.schema_migrations so re-deploys are safe.
# First run on an existing DB (empty ledger): mark every migration file already
# on disk as applied without re-running (prod was migrated historically). Any
# file added after that bootstrap is applied on the next deploy.
#
# Fresh empty database: set BOOTSTRAP_EXISTING=0 to run every SQL file in order.
#
# Env: DEPLOY_DIR COMPOSE_FILE ENV_FILE BOOTSTRAP_EXISTING
set -euo pipefail

DEPLOY_DIR="${DEPLOY_DIR:-/opt/linhquyen}"
COMPOSE_FILE="${COMPOSE_FILE:-docker-compose.public.yml}"
ENV_FILE="${ENV_FILE:-.env.public}"
BOOTSTRAP_EXISTING="${BOOTSTRAP_EXISTING:-1}"
MIG_DIR="${DEPLOY_DIR}/story_db/migrations"

cd "$DEPLOY_DIR"

if [ ! -d "$MIG_DIR" ]; then
  echo "[migrate] missing $MIG_DIR — skip" >&2
  exit 0
fi

echo "[migrate] ensure postgres is up"
docker compose -f "$COMPOSE_FILE" --env-file "$ENV_FILE" up -d postgres >/dev/null
for i in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15; do
  if docker compose -f "$COMPOSE_FILE" --env-file "$ENV_FILE" exec -T postgres \
    pg_isready -U betterbox -d betterbox_story >/dev/null 2>&1; then
    break
  fi
  sleep 1
done

psql_exec() {
  docker compose -f "$COMPOSE_FILE" --env-file "$ENV_FILE" exec -T postgres \
    psql -U betterbox -d betterbox_story -v ON_ERROR_STOP=1 "$@"
}

psql_exec <<'SQL'
CREATE TABLE IF NOT EXISTS schema_migrations (
  filename TEXT PRIMARY KEY,
  applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
SQL

mapfile -t SQL_FILES < <(find "$MIG_DIR" -maxdepth 1 -type f -name '*.sql' | sort)
if [ "${#SQL_FILES[@]}" -eq 0 ]; then
  echo "[migrate] no *.sql in $MIG_DIR"
  exit 0
fi

APPLIED_COUNT="$(psql_exec -tAc 'SELECT COUNT(*) FROM schema_migrations' | tr -d '[:space:]')"
if [ "${APPLIED_COUNT:-0}" = "0" ] && [ "$BOOTSTRAP_EXISTING" = "1" ]; then
  # Existing public DB: do not re-run historical SQL (some are not idempotent).
  echo "[migrate] empty ledger — bootstrapping ${#SQL_FILES[@]} file(s) as already-applied"
  for sql_path in "${SQL_FILES[@]}"; do
    base="$(basename "$sql_path")"
    psql_exec -v mig="$base" <<'SQL'
INSERT INTO schema_migrations (filename) VALUES (:'mig') ON CONFLICT DO NOTHING;
SQL
  done
fi

PENDING=0
for sql_path in "${SQL_FILES[@]}"; do
  base="$(basename "$sql_path")"
  exists="$(psql_exec -tAc "SELECT 1 FROM schema_migrations WHERE filename = '${base//\'/\'\'}'" | tr -d '[:space:]')"
  if [ "$exists" = "1" ]; then
    continue
  fi
  PENDING=$((PENDING + 1))
  echo "[migrate] apply $base"
  psql_exec <"$sql_path"
  psql_exec -v mig="$base" <<'SQL'
INSERT INTO schema_migrations (filename) VALUES (:'mig');
SQL
done

if [ "$PENDING" -eq 0 ]; then
  echo "[migrate] up to date (${#SQL_FILES[@]} tracked)"
else
  echo "[migrate] applied $PENDING new migration(s)"
fi
