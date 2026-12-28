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
# sources/categories: natural keys are code/slug. Independent creates (e.g. VPS
# vs local self_publish) get different UUIDs; conflict on id then hits
# sources_code_key / categories_slug_key. Keep live.id on update + remap FKs.
# chapter_audio_segments: natural key matches repo ON CONFLICT
# (chapter_id, voice_key, segment_index); UUID ids diverge across hosts.
TABLE_SPECS="
sources|code
categories|slug
stories|source_id, source_url
story_categories|story_id, category_id
chapters|story_id, chapter_number
chapter_audio_segments|chapter_id, voice_key, segment_index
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
    # Keep live PK when conflicting on (source_id, source_url).
    psql_live -v ON_ERROR_STOP=1 -tA <<SQL | trim_sql
SELECT string_agg(expr, ', ' ORDER BY ordinal_position)
FROM (
  SELECT
    ordinal_position,
    CASE
      WHEN column_name = 'id' THEN
        format('%I = %I.%I', column_name, '${table}', column_name)
      WHEN column_name = 'is_active' THEN
        -- A story hidden locally (merged duplicate) stays hidden until the push hides it on the VPS too.
        'is_active = stories.is_active AND EXCLUDED.is_active'
      WHEN column_name = 'author' THEN
        'author = COALESCE(EXCLUDED.author, stories.author)'
      WHEN column_name IN ('title', 'original_title', 'display_title', 'title_en') THEN
        -- The VPS may still hold bot-check headings that were repaired locally.
        format('%I = CASE WHEN EXCLUDED.%I ILIKE ''%%checking your connection%%'' THEN stories.%I ELSE EXCLUDED.%I END', column_name, column_name, column_name, column_name)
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
    # Natural key (chapter_id, voice_key, segment_index); keep live PK.
    # Prefer non-null local audio/text paths (local TTS authority).
    psql_live -v ON_ERROR_STOP=1 -tA <<SQL | trim_sql
SELECT string_agg(
  CASE
    WHEN column_name = 'id' THEN
      format('%I = %I.%I', column_name, '${table}', column_name)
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

  # push (default) or other tables: staging wins all non-conflict columns.
  # When conflict is a natural key (not id), never rewrite live PK — FKs depend on it.
  psql_live -v ON_ERROR_STOP=1 -tA <<SQL | trim_sql
SELECT string_agg(expr, ', ' ORDER BY ordinal_position)
FROM (
  SELECT
    ordinal_position,
    CASE
      WHEN column_name = 'id' AND '${conflict}' <> 'id' THEN
        format('%I = %I.%I', column_name, '${table}', column_name)
      ELSE
        format('%I = EXCLUDED.%I', column_name, column_name)
    END AS expr
  FROM information_schema.columns
  WHERE table_schema = 'public'
    AND table_name = '${table}'
    AND NOT (column_name = ANY (ARRAY['${conflict_arr}']))
) s;
SQL
}

# A story's source_url can change in place on one host (Royal Road slug rename).
# The staged row then has the same id as a live row but another URL, so the upsert
# misses (source_id, source_url) and dies on stories_pkey. Move the live row to the
# staged URL first; it keeps its id, so chapters and reader data stay attached.
# If another live story owns that URL, skip the staged story and everything under
# it: merging into the owner would reuse chapter ids of the old row (chapters_pkey)
# and could delete the owner's chapters. Needs shadow source_id already remapped.
align_live_story_urls() {
  echo "[merge] ${MERGE_MODE}: align live stories.source_url for same-id stories"
  psql_live -v ON_ERROR_STOP=1 -qtA <<'SQL'
BEGIN;
CREATE TEMP TABLE _moved ON COMMIT DROP AS
SELECT live.id, live.source_id, live.source_url AS old_url, ss.source_url AS new_url
FROM _sync_merge_stories ss
JOIN public.stories live ON live.id = ss.id AND live.source_id = ss.source_id
WHERE live.source_url <> ss.source_url;

-- Repeat: moving one row can free the URL that another row is waiting for.
DO $$
BEGIN
  LOOP
    UPDATE public.stories live
    SET source_url = m.new_url
    FROM _moved m
    WHERE live.id = m.id
      AND live.source_url <> m.new_url
      AND NOT EXISTS (
        SELECT 1 FROM public.stories o
        WHERE o.source_id = m.source_id AND o.source_url = m.new_url
      );
    EXIT WHEN NOT FOUND;
  END LOOP;
END $$;

SELECT format('[merge] aligned story %s: %s -> %s', m.id, m.old_url, m.new_url)
FROM _moved m JOIN public.stories live ON live.id = m.id
WHERE live.source_url = m.new_url
ORDER BY m.id;

CREATE TEMP TABLE _blocked ON COMMIT DROP AS
SELECT m.*, o.id AS owner_id
FROM _moved m
JOIN public.stories live ON live.id = m.id AND live.source_url <> m.new_url
JOIN public.stories o ON o.source_id = m.source_id AND o.source_url = m.new_url;

SELECT format('[merge] WARN: skipped story %s (live url %s): staged url %s belongs to live story %s; not synced until the duplicate is resolved',
              id, old_url, new_url, owner_id)
FROM _blocked ORDER BY id;

DELETE FROM _sync_merge_chapter_audio_segments WHERE story_id IN (SELECT id FROM _blocked);
DELETE FROM _sync_merge_chapter_quality_reports WHERE story_id IN (SELECT id FROM _blocked);
DELETE FROM _sync_merge_story_source_rank_snapshots WHERE story_id IN (SELECT id FROM _blocked);
DELETE FROM _sync_merge_story_categories WHERE story_id IN (SELECT id FROM _blocked);
DELETE FROM _sync_merge_chapters WHERE story_id IN (SELECT id FROM _blocked);
DELETE FROM _sync_merge_stories WHERE id IN (SELECT id FROM _blocked);
COMMIT;
SQL
}

# Stage/live may share natural keys with different UUIDs. Point shadow FKs at
# live ids before upsert so inserts do not violate unique(code/slug/url) or FKs.
# Order: source/category on stories → align live story URLs → story_id dependents
# → chapter_id dependents.
remap_shadow_fks_to_live() {
  echo "[merge] remap shadow FKs → live ids (sources/categories/stories/chapters natural keys)"
  psql_live -v ON_ERROR_STOP=1 <<'SQL'
UPDATE _sync_merge_stories st
SET source_id = live.id
FROM _sync_merge_sources ss
JOIN public.sources live ON live.code = ss.code
WHERE st.source_id = ss.id
  AND st.source_id IS DISTINCT FROM live.id;

UPDATE _sync_merge_stories st
SET primary_category_id = live.id
FROM _sync_merge_categories sc
JOIN public.categories live ON live.slug = sc.slug
WHERE st.primary_category_id IS NOT NULL
  AND st.primary_category_id = sc.id
  AND st.primary_category_id IS DISTINCT FROM live.id;

UPDATE _sync_merge_categories child
SET parent_id = live.id
FROM _sync_merge_categories parent
JOIN public.categories live ON live.slug = parent.slug
WHERE child.parent_id IS NOT NULL
  AND child.parent_id = parent.id
  AND child.parent_id IS DISTINCT FROM live.id;
SQL

  align_live_story_urls

  psql_live -v ON_ERROR_STOP=1 <<'SQL'
-- After source_id remap, align story-owned rows to live story UUIDs.
UPDATE _sync_merge_story_categories scj
SET story_id = live.id
FROM _sync_merge_stories ss
JOIN public.stories live
  ON live.source_id = ss.source_id AND live.source_url = ss.source_url
WHERE scj.story_id = ss.id
  AND scj.story_id IS DISTINCT FROM live.id;

UPDATE _sync_merge_story_categories scj
SET category_id = live.id
FROM _sync_merge_categories sc
JOIN public.categories live ON live.slug = sc.slug
WHERE scj.category_id = sc.id
  AND scj.category_id IS DISTINCT FROM live.id;

UPDATE _sync_merge_chapters ch
SET story_id = live.id
FROM _sync_merge_stories ss
JOIN public.stories live
  ON live.source_id = ss.source_id AND live.source_url = ss.source_url
WHERE ch.story_id = ss.id
  AND ch.story_id IS DISTINCT FROM live.id;

UPDATE _sync_merge_chapter_audio_segments seg
SET story_id = live.id
FROM _sync_merge_stories ss
JOIN public.stories live
  ON live.source_id = ss.source_id AND live.source_url = ss.source_url
WHERE seg.story_id = ss.id
  AND seg.story_id IS DISTINCT FROM live.id;

UPDATE _sync_merge_chapter_quality_reports q
SET story_id = live.id
FROM _sync_merge_stories ss
JOIN public.stories live
  ON live.source_id = ss.source_id AND live.source_url = ss.source_url
WHERE q.story_id = ss.id
  AND q.story_id IS DISTINCT FROM live.id;

UPDATE _sync_merge_story_source_rank_snapshots snap
SET story_id = live.id
FROM _sync_merge_stories ss
JOIN public.stories live
  ON live.source_id = ss.source_id AND live.source_url = ss.source_url
WHERE snap.story_id = ss.id
  AND snap.story_id IS DISTINCT FROM live.id;

-- chapters upsert conflicts on (story_id, chapter_number) and keeps live.id;
-- remap dependents so they do not FK to staging-only chapter UUIDs.
UPDATE _sync_merge_chapter_audio_segments seg
SET chapter_id = live.id
FROM _sync_merge_chapters sc
JOIN public.chapters live
  ON live.story_id = sc.story_id
 AND live.chapter_number = sc.chapter_number
WHERE seg.chapter_id = sc.id
  AND seg.chapter_id IS DISTINCT FROM live.id;

UPDATE _sync_merge_chapter_quality_reports q
SET chapter_id = live.id
FROM _sync_merge_chapters sc
JOIN public.chapters live
  ON live.story_id = sc.story_id
 AND live.chapter_number = sc.chapter_number
WHERE q.chapter_id = sc.id
  AND q.chapter_id IS DISTINCT FROM live.id;
SQL
}

# Drop stale live chapter rows when staging has same source_url at a different
# chapter_number (Royal Road renumber / duplicate crawl). Applies to pull and push.
prepare_chapters_merge() {
  echo "[merge] ${MERGE_MODE}: dedupe chapters by source_url before upsert"
  psql_live -v ON_ERROR_STOP=1 <<'SQL'
-- Shadow: one row per (story_id, source_url)
DELETE FROM _sync_merge_chapters a
USING _sync_merge_chapters b
WHERE a.story_id = b.story_id
  AND NULLIF(BTRIM(a.source_url), '') IS NOT NULL
  AND a.source_url = b.source_url
  AND a.ctid < b.ctid;
SQL
  # Live stale rows: batched — full-table join can drop the local connection.
  _batch="${MERGE_CHAPTER_DELETE_BATCH:-5000}"
  _round=0
  while true; do
    _round=$((_round + 1))
    _out="$(psql_live -v ON_ERROR_STOP=1 -c "
WITH doomed AS (
  SELECT live2.id
  FROM public.chapters live2
  JOIN _sync_merge_chapters sc
    ON live2.story_id = sc.story_id
   AND NULLIF(BTRIM(live2.source_url), '') IS NOT NULL
   AND live2.source_url = sc.source_url
   AND live2.chapter_number IS DISTINCT FROM sc.chapter_number
  LIMIT ${_batch}
)
DELETE FROM public.chapters live
WHERE live.id IN (SELECT id FROM doomed);
" 2>&1)" || {
      echo "$_out" >&2
      return 1
    }
    _n="$(echo "$_out" | awk '/^DELETE / {print $2; exit}')"
    _n="${_n:-0}"
    if [ "$_n" = "0" ]; then
      if [ "$_round" -eq 1 ]; then
        echo "DELETE 0"
      fi
      break
    fi
    echo "DELETE ${_n} (live chapter stale-url batch ${_round})"
  done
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

append_upsert_sql() {
  _target_var="$1"
  _table="$2"
  _conflict="$3"
  _cols="$4"
  _update_set="$5"
  if [ -n "$_update_set" ]; then
    eval "$_target_var=\"\${$_target_var}
INSERT INTO public.${_table} (${_cols})
SELECT ${_cols} FROM _sync_merge_${_table}
ON CONFLICT (${_conflict}) DO UPDATE SET ${_update_set};
\""
  else
    eval "$_target_var=\"\${$_target_var}
INSERT INTO public.${_table} (${_cols})
SELECT ${_cols} FROM _sync_merge_${_table}
ON CONFLICT (${_conflict}) DO NOTHING;
\""
  fi
}

apply_upsert_txn() {
  _label="$1"
  _sql="$2"
  if [ -z "$(echo "$_sql" | tr -d '[:space:]')" ]; then
    return 0
  fi
  echo "[merge] applying upsert: ${_label}"
  psql_live -v ON_ERROR_STOP=1 <<EOF
BEGIN;
${_sql}
COMMIT;
EOF
}

wait_live_ready() {
  _tries=0
  while [ "$_tries" -lt 60 ]; do
    if psql_live -tAc "SELECT 1" >/dev/null 2>&1; then
      return 0
    fi
    _tries=$((_tries + 1))
    echo "[merge] waiting for live DB ready (${_tries}/60)…"
    sleep 2
  done
  echo "[merge] ERROR: live DB not ready after wait" >&2
  return 1
}

apply_chapters_upsert_batched() {
  _cols="$1"
  _conflict="$2"
  _update_set="$3"
  # Default 25: full-text chapter upserts crash local Postgres at ~200 stories/txn.
  _batch_stories="${MERGE_CHAPTER_BATCH_STORIES:-25}"
  _story_cnt="$(psql_live -tAc "SELECT count(DISTINCT story_id) FROM _sync_merge_chapters" | xargs)"
  if [ "${_story_cnt:-0}" -lt 1 ]; then
    return 0
  fi
  _offset=0
  _batch_num=0
  while [ "$_offset" -lt "$_story_cnt" ]; do
    _batch_num=$((_batch_num + 1))
    echo "[merge] chapters batch ${_batch_num} (stories offset=${_offset} size=${_batch_stories} of ${_story_cnt})"
    wait_live_ready || return 1
    if [ -n "$_update_set" ]; then
      if ! psql_live -v ON_ERROR_STOP=1 <<EOF
BEGIN;
INSERT INTO public.chapters (${_cols})
SELECT ${_cols}
FROM _sync_merge_chapters c
WHERE c.story_id IN (
  SELECT DISTINCT story_id
  FROM _sync_merge_chapters
  ORDER BY story_id
  LIMIT ${_batch_stories} OFFSET ${_offset}
)
ON CONFLICT (${_conflict}) DO UPDATE SET ${_update_set};
COMMIT;
EOF
      then
        echo "[merge] ERROR: chapters batch ${_batch_num} failed" >&2
        return 1
      fi
    else
      if ! psql_live -v ON_ERROR_STOP=1 <<EOF
BEGIN;
INSERT INTO public.chapters (${_cols})
SELECT ${_cols}
FROM _sync_merge_chapters c
WHERE c.story_id IN (
  SELECT DISTINCT story_id
  FROM _sync_merge_chapters
  ORDER BY story_id
  LIMIT ${_batch_stories} OFFSET ${_offset}
)
ON CONFLICT (${_conflict}) DO NOTHING;
COMMIT;
EOF
      then
        echo "[merge] ERROR: chapters batch ${_batch_num} failed" >&2
        return 1
      fi
    fi
    _offset=$((_offset + _batch_stories))
  done
}

echo "[merge] load shadow tables on ${LIVE_DB}"
upsert_catalog_sql=""
upsert_chapters_sql=""
upsert_chapters_conflict=""
upsert_chapters_cols=""
upsert_chapters_update=""
upsert_tail_sql=""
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

  case "$table" in
    chapters)
      upsert_chapters_cols="$cols"
      upsert_chapters_conflict="$conflict"
      upsert_chapters_update="$update_set"
      append_upsert_sql upsert_chapters_sql "$table" "$conflict" "$cols" "$update_set"
      ;;
    chapter_audio_segments|chapter_quality_reports|story_source_rank_snapshots)
      append_upsert_sql upsert_tail_sql "$table" "$conflict" "$cols" "$update_set"
      ;;
    *)
      append_upsert_sql upsert_catalog_sql "$table" "$conflict" "$cols" "$update_set"
      ;;
  esac
done <<EOF
$TABLE_SPECS
EOF

remap_shadow_fks_to_live
prepare_chapters_merge

set +e
apply_upsert_txn "catalog (sources/categories/stories)" "$upsert_catalog_sql"
upsert_rc=$?
if [ "$upsert_rc" -eq 0 ]; then
  chapter_cnt="$(psql_live -tAc "SELECT count(*) FROM _sync_merge_chapters" | xargs)"
  if [ "${chapter_cnt:-0}" -gt 50000 ]; then
    apply_chapters_upsert_batched "$upsert_chapters_cols" "$upsert_chapters_conflict" "$upsert_chapters_update"
    upsert_rc=$?
  else
    apply_upsert_txn "chapters" "$upsert_chapters_sql"
    upsert_rc=$?
  fi
fi
if [ "$upsert_rc" -eq 0 ]; then
  apply_upsert_txn "audio/quality/snapshots" "$upsert_tail_sql"
  upsert_rc=$?
fi
set -e
if [ "$upsert_rc" -ne 0 ]; then
  echo "[merge] ERROR: upsert failed rc=${upsert_rc} (permanent until natural-key remap / schema fix)" >&2
  exit 3
fi

cleanup_shadows
trap - EXIT
echo "[merge] done (upsert, mode=${MERGE_MODE})"
