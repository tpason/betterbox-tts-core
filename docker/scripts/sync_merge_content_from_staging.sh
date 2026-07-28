#!/bin/sh
# Upserts CONTENT tables from staging DB → live DB (no live TRUNCATE/DROP).
#
# Same-host (VPS container): STAGE_DB + LIVE_DB on default socket.
# Dual-host (local pull-content): set STAGE_PGHOST/PORT + LIVE_PGHOST/PORT.
#
# MERGE_MODE:
#   push (default) — staging overwrites live (local → VPS; local is content authority)
#   pull           — VPS → local: take crawl/catalog fields from staging, but never
#                    clear local polish/translate/audio/quality/reader_formatted.
set -euo pipefail

STAGE_DB="${STAGE_DB:-betterbox_push_staging}"
LIVE_DB="${LIVE_DB:-betterbox_story}"
PGUSER="${PGUSER:-betterbox}"
STAGE_PGHOST="${STAGE_PGHOST:-}"
STAGE_PGPORT="${STAGE_PGPORT:-}"
LIVE_PGHOST="${LIVE_PGHOST:-}"
LIVE_PGPORT="${LIVE_PGPORT:-}"
MERGE_MODE="${MERGE_MODE:-push}"
export PGPASSWORD="${PGPASSWORD:-${LOCAL_PGPASSWORD:-betterbox}}"

case "$MERGE_MODE" in
  push|pull) ;;
  *)
    echo "[merge] ERROR: MERGE_MODE must be push|pull (got: $MERGE_MODE)" >&2
    exit 2
    ;;
esac

# POSIX sh (runs inside postgres:18-alpine via `sh`).
psql_stage() {
  if [ -n "$STAGE_PGHOST" ] && [ -n "$STAGE_PGPORT" ]; then
    psql -h "$STAGE_PGHOST" -p "$STAGE_PGPORT" -U "$PGUSER" -d "$STAGE_DB" "$@"
  elif [ -n "$STAGE_PGHOST" ]; then
    psql -h "$STAGE_PGHOST" -U "$PGUSER" -d "$STAGE_DB" "$@"
  else
    psql -U "$PGUSER" -d "$STAGE_DB" "$@"
  fi
}

psql_live() {
  if [ -n "$LIVE_PGHOST" ] && [ -n "$LIVE_PGPORT" ]; then
    psql -h "$LIVE_PGHOST" -p "$LIVE_PGPORT" -U "$PGUSER" -d "$LIVE_DB" "$@"
  elif [ -n "$LIVE_PGHOST" ]; then
    psql -h "$LIVE_PGHOST" -U "$PGUSER" -d "$LIVE_DB" "$@"
  else
    psql -U "$PGUSER" -d "$LIVE_DB" "$@"
  fi
}

# table|conflict_cols
# chapters: natural key is (story_id, chapter_number). Local vs VPS may assign
# different UUIDs for the same chapter after independent crawls; conflict on id
# then hits chapters_story_id_chapter_number_key. Keep live.id on update.
TABLE_SPECS="
sources|id
categories|id
stories|id
story_categories|story_id, category_id
chapters|story_id, chapter_number
chapter_audio_segments|id
chapter_quality_reports|chapter_id
story_source_rank_snapshots|id
"

# Local-owned chapter columns: keep live non-null / OR true flags on pull.
CHAPTER_PULL_KEEP_NULLABLE='translated_text_path polished_text_path audio_path merged_audio_path translated_text_content polished_text_content text_content_backfilled_at quality_status quality_audit_version quality_checked_at quality_issues quality_repair_attempts quality_last_action reader_formatted_text_content reader_formatted_content_version reader_formatted_source reader_formatted_source_hash reader_formatted_at polish_locked_by polish_locked_at polish_attempts polish_last_error translated_at polished_at audio_generated_at'
CHAPTER_PULL_OR_BOOL='is_translated is_polished is_audio_generated'

# Collapse to one line — never xargs (strips SQL quotes).
# Replace newlines with space (not delete) so "CASE\n  WHEN" stays "CASE WHEN".
trim_sql() {
  tr '\n' ' ' | sed -e 's/[[:space:]]\{1,\}/ /g' -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//'
}

build_update_set() {
  local table="$1"
  local conflict="$2"
  local conflict_arr
  conflict_arr="$(echo "$conflict" | sed "s/[[:space:]]*,[[:space:]]*/','/g")"

  if [ "$table" = "chapters" ]; then
    # Always preserve live PK so FKs (audio segments, quality, jobs) stay valid.
    psql_live -v ON_ERROR_STOP=1 -tA <<SQL | trim_sql
SELECT string_agg(expr, ', ' ORDER BY ordinal_position)
FROM (
  SELECT
    ordinal_position,
    CASE
      WHEN column_name = 'id' THEN
        format('%I = %I.%I', column_name, '${table}', column_name)
      WHEN '${MERGE_MODE}' = 'pull'
        AND column_name = ANY (string_to_array(trim('${CHAPTER_PULL_KEEP_NULLABLE}'), ' ')) THEN
        format('%I = COALESCE(%I.%I, EXCLUDED.%I)', column_name, '${table}', column_name, column_name)
      WHEN '${MERGE_MODE}' = 'pull'
        AND column_name = ANY (string_to_array(trim('${CHAPTER_PULL_OR_BOOL}'), ' ')) THEN
        format('%I = %I.%I OR EXCLUDED.%I', column_name, '${table}', column_name, column_name)
      WHEN column_name = 'updated_at' THEN
        format('%I = GREATEST(%I.%I, EXCLUDED.%I)', column_name, '${table}', column_name, column_name)
      ELSE
        format('%I = EXCLUDED.%I', column_name, column_name)
    END AS expr
  FROM information_schema.columns
  WHERE table_schema = 'public'
    AND table_name = '${table}'
    AND NOT (column_name = ANY (ARRAY['${conflict_arr}']))
) s;
SQL
    return
  fi

  if [ "$MERGE_MODE" = "pull" ] && [ "$table" = "stories" ]; then
    # Catalog from VPS; local metadata keys (char_map, etc.) win on conflict.
    # Keep local ComfyUI /covers/ URLs — VPS often still has remote CDN covers.
    psql_live -v ON_ERROR_STOP=1 -tA <<SQL | trim_sql
SELECT string_agg(expr, ', ' ORDER BY ordinal_position)
FROM (
  SELECT
    ordinal_position,
    CASE
      WHEN column_name = 'metadata' THEN
        'metadata = COALESCE(EXCLUDED.metadata, ''{}''::jsonb) || COALESCE(stories.metadata, ''{}''::jsonb)'
      WHEN column_name = 'cover_image_url' THEN
        'cover_image_url = CASE WHEN NULLIF(BTRIM(stories.cover_image_url), '''') LIKE ''/covers/%'' THEN stories.cover_image_url WHEN NULLIF(BTRIM(EXCLUDED.cover_image_url), '''') LIKE ''/covers/%'' THEN EXCLUDED.cover_image_url WHEN NULLIF(BTRIM(stories.cover_image_url), '''') IS NOT NULL AND NULLIF(BTRIM(EXCLUDED.cover_image_url), '''') IS NULL THEN stories.cover_image_url ELSE COALESCE(NULLIF(BTRIM(EXCLUDED.cover_image_url), ''''), stories.cover_image_url) END'
      WHEN column_name = 'updated_at' THEN
        format('%I = GREATEST(%I.%I, EXCLUDED.%I)', column_name, '${table}', column_name, column_name)
      ELSE
        format('%I = EXCLUDED.%I', column_name, column_name)
    END AS expr
  FROM information_schema.columns
  WHERE table_schema = 'public'
    AND table_name = '${table}'
    AND NOT (column_name = ANY (ARRAY['${conflict_arr}']))
) s;
SQL
    return
  fi

  if [ "$MERGE_MODE" = "pull" ] && [ "$table" = "chapter_audio_segments" ]; then
    psql_live -v ON_ERROR_STOP=1 -tA <<SQL | trim_sql
SELECT string_agg(
  CASE
    WHEN column_name LIKE '%path%' OR column_name LIKE '%audio%' OR column_name LIKE '%text%' THEN
      format('%I = COALESCE(%I.%I, EXCLUDED.%I)', column_name, '${table}', column_name, column_name)
    ELSE
      format('%I = EXCLUDED.%I', column_name, column_name)
  END,
  ', ' ORDER BY ordinal_position
)
FROM information_schema.columns
WHERE table_schema = 'public'
  AND table_name = '${table}'
  AND NOT (column_name = ANY (ARRAY['${conflict_arr}']));
SQL
    return
  fi

  if [ "$MERGE_MODE" = "pull" ] && [ "$table" = "chapter_quality_reports" ]; then
    psql_live -v ON_ERROR_STOP=1 -tA <<SQL | trim_sql
SELECT string_agg(
  format('%I = COALESCE(%I.%I, EXCLUDED.%I)', column_name, '${table}', column_name, column_name),
  ', ' ORDER BY ordinal_position
)
FROM information_schema.columns
WHERE table_schema = 'public'
  AND table_name = '${table}'
  AND NOT (column_name = ANY (ARRAY['${conflict_arr}']));
SQL
    return
  fi

  # push (default) or other tables: staging wins all non-conflict columns
  psql_live -v ON_ERROR_STOP=1 -tA <<SQL | trim_sql
SELECT string_agg(format('%I = EXCLUDED.%I', column_name, column_name), ', ' ORDER BY ordinal_position)
FROM information_schema.columns
WHERE table_schema = 'public'
  AND table_name = '${table}'
  AND NOT (column_name = ANY (ARRAY['${conflict_arr}']));
SQL
}

cleanup_shadows() {
  local table
  while IFS= read -r spec; do
    [ -z "$spec" ] && continue
    table="${spec%%|*}"
    psql_live -c "DROP TABLE IF EXISTS _sync_merge_${table};" >/dev/null 2>&1 || true
  done <<EOF
$TABLE_SPECS
EOF
}
trap cleanup_shadows EXIT

echo "[merge] mode=${MERGE_MODE} staging=${STAGE_DB} → live=${LIVE_DB}"
echo "[merge] preflight staging tables in ${STAGE_DB}"
missing=0
while IFS= read -r spec; do
  [ -z "$spec" ] && continue
  table="${spec%%|*}"
  exists="$(psql_stage -tAc "SELECT to_regclass('public.${table}') IS NOT NULL" | xargs)"
  if [ "$exists" != "t" ]; then
    echo "[merge] ERROR: staging missing public.${table}" >&2
    missing=1
    continue
  fi
  cnt="$(psql_stage -tAc "SELECT count(*) FROM public.${table}" | xargs)"
  echo "[merge] staging ${table}=${cnt}"
done <<EOF
$TABLE_SPECS
EOF
if [ "$missing" -ne 0 ]; then
  echo "[merge] abort: staging restore incomplete — live DB untouched" >&2
  exit 1
fi

stories_cnt="$(psql_stage -tAc 'SELECT count(*) FROM public.stories' | xargs)"
chapters_cnt="$(psql_stage -tAc 'SELECT count(*) FROM public.chapters' | xargs)"
if [ "${stories_cnt:-0}" -lt 1 ] || [ "${chapters_cnt:-0}" -lt 1 ]; then
  echo "[merge] abort: staging stories/chapters empty — live DB untouched" >&2
  exit 1
fi

echo "[merge] load shadow tables on ${LIVE_DB}"
upsert_sql=""
while IFS= read -r spec; do
  [ -z "$spec" ] && continue
  table="${spec%%|*}"
  conflict="${spec#*|}"

  cols="$(psql_live -v ON_ERROR_STOP=1 -tAc "
    SELECT string_agg(quote_ident(column_name), ', ' ORDER BY ordinal_position)
    FROM information_schema.columns
    WHERE table_schema = 'public' AND table_name = '${table}'
  " | xargs)"
  if [ -z "$cols" ]; then
    echo "[merge] ERROR: live missing public.${table}" >&2
    exit 1
  fi

  update_set="$(build_update_set "$table" "$conflict")"

  psql_live -v ON_ERROR_STOP=1 -c "DROP TABLE IF EXISTS _sync_merge_${table};"
  psql_live -v ON_ERROR_STOP=1 -c \
    "CREATE UNLOGGED TABLE _sync_merge_${table} (LIKE public.${table} INCLUDING DEFAULTS);"

  psql_stage -v ON_ERROR_STOP=1 -c "COPY public.${table} (${cols}) TO STDOUT" \
    | psql_live -v ON_ERROR_STOP=1 -c "COPY _sync_merge_${table} (${cols}) FROM STDIN"

  shadow_cnt="$(psql_live -tAc "SELECT count(*) FROM _sync_merge_${table}" | xargs)"
  stage_cnt="$(psql_stage -tAc "SELECT count(*) FROM public.${table}" | xargs)"
  if [ "$shadow_cnt" != "$stage_cnt" ]; then
    echo "[merge] ERROR: shadow/stage count mismatch for ${table} (${shadow_cnt} vs ${stage_cnt})" >&2
    exit 1
  fi

  if [ -n "$update_set" ]; then
    upsert_sql="${upsert_sql}
INSERT INTO public.${table} (${cols})
SELECT ${cols} FROM _sync_merge_${table}
ON CONFLICT (${conflict}) DO UPDATE SET ${update_set};
"
  else
    upsert_sql="${upsert_sql}
INSERT INTO public.${table} (${cols})
SELECT ${cols} FROM _sync_merge_${table}
ON CONFLICT (${conflict}) DO NOTHING;
"
  fi
done <<EOF
$TABLE_SPECS
EOF

echo "[merge] applying upserts in one transaction"
psql_live -v ON_ERROR_STOP=1 <<EOF
BEGIN;
${upsert_sql}
COMMIT;
EOF

cleanup_shadows
trap - EXIT
echo "[merge] done (atomic upsert, mode=${MERGE_MODE})"
