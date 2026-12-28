from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timedelta, timezone
from typing import Any, Sequence

from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb

from .db import connect
from .story_analytics import record_source_rank_snapshot

# Sources whose default raw language is not Vietnamese (translate+polish path).
NON_VI_SOURCE_CODES = (
    "qidian",
    "fanqie",
    "royalroad",
    "novelbin",
    "freewebnovel",
    "lightnovelpub",
    "skydemonorder",
    "wetriedtls",
    "fanmtl",
    "novelfire",
    "novelhub",
    "naver_series",
    "jadescrolls",
)
NON_VI_RAW_LANGUAGE_CODES = ("en", "zh", "ko", "ja", "zh-cn", "zh-tw")

# Sources where source_story_id is a durable site id (not a mutable slug).
# Used to collapse slug-change duplicates (e.g. Royal Road title renames).
# Do NOT include truyenfull_today — source_story_id there can collide across stories.
STABLE_SOURCE_STORY_ID_CODES = frozenset(
    {
        "royalroad",
        "scribblehub",
        "skydemonorder",
        "lightnovelpub",
        "wetriedtls",
        "fanqie",
        "qidian",
        "hostednovel",
        "fenrirealm",
        "jadescrolls",
        "novelfire",
        "fanmtl",
    }
)

# English-origin sources that support bilingual reader (EN raw + VI polish).
ENGLISH_LEARNING_SOURCE_CODES = (
    "royalroad",
    "lightnovelpub",
    "novelbin",
    "freewebnovel",
    "novelhub",
    "skydemonorder",
    "wetriedtls",
    "fanmtl",
    "novelfire",
)

_non_vi_sources_sql = ", ".join(f"'{code}'" for code in NON_VI_SOURCE_CODES)
_non_vi_langs_sql = ", ".join(f"'{code}'" for code in NON_VI_RAW_LANGUAGE_CODES)

# Rank tiers: 1-3, 4-6, 7-9, … so top-ranked stories finish before lower tiers.
RANK_TIER_SIZE = 3

_NON_VI_PRIORITY_CASE = f"""
CASE
  WHEN j.source_code IN ({_non_vi_sources_sql}) THEN 0
  WHEN lower(COALESCE(j.payload->>'raw_language', s.language, '')) IN ({_non_vi_langs_sql}) THEN 0
  ELSE 1
END
""".strip()

_NON_VI_STORY_PRIORITY_CASE = f"""
CASE
  WHEN src.code IN ({_non_vi_sources_sql}) THEN 0
  WHEN lower(COALESCE(s.language, '')) IN ({_non_vi_langs_sql}) THEN 0
  ELSE 1
END
""".strip()

# Invert of _NON_VI_STORY_PRIORITY_CASE — for crawl/discovery when no translate on VPS.
_VI_STORY_PRIORITY_CASE = f"""
CASE
  WHEN src.code IN ({_non_vi_sources_sql}) THEN 1
  WHEN lower(COALESCE(s.language, '')) IN ({_non_vi_langs_sql}) THEN 1
  ELSE 0
END
""".strip()

# Prefer BetterBox reader_rank (refresh_story_analytics) over crawl rank_position.
_EFFECTIVE_RANK_EXPR = """
COALESCE(
  NULLIF(s.reader_rank, 0),
  NULLIF(s.rank_position, 0)
)
""".strip()

_RANK_TIER_CASE = f"""
CASE
  WHEN {_EFFECTIVE_RANK_EXPR} IS NULL THEN 2147483647
  ELSE ({_EFFECTIVE_RANK_EXPR} - 1) / {RANK_TIER_SIZE}
END
""".strip()

_CHAPTER_ORDER_CASE = """
COALESCE(
  c.chapter_number,
  NULLIF((j.payload->>'chapter_number')::int, 0),
  2147483647
)
""".strip()


def story_priority_order_sql(*, prefer_vi: bool = False) -> str:
    """Crawl claim/list ORDER BY. prefer_vi=True for VPS without translate/polish."""
    lang_case = _VI_STORY_PRIORITY_CASE if prefer_vi else _NON_VI_STORY_PRIORITY_CASE
    return f"""
{lang_case} ASC,
{_RANK_TIER_CASE} ASC,
{_EFFECTIVE_RANK_EXPR} ASC NULLS LAST,
s.reader_score DESC NULLS LAST,
src.code ASC,
s.updated_at DESC,
s.created_at DESC
""".strip()


# Default: non-VI first (local translate/polish capacity). Use story_priority_order_sql(prefer_vi=True) on VPS crawl.
STORY_PRIORITY_ORDER_SQL = story_priority_order_sql(prefer_vi=False)


def effective_story_rank(
    *,
    rank_position: int | None = None,
    reader_rank: int | None = None,
) -> int | None:
    """Mirror of _EFFECTIVE_RANK_EXPR for Python-side sorts."""
    for value in (reader_rank, rank_position):
        if value is not None and int(value) > 0:
            return int(value)
    return None


def rank_tier(position: int | None, *, tier_size: int = RANK_TIER_SIZE) -> int:
    if position is None or position < 1:
        return 2_147_483_647
    return (int(position) - 1) // max(1, tier_size)


def is_non_vi_story(*, source_code: str, language: str | None = None) -> bool:
    if source_code in NON_VI_SOURCE_CODES:
        return True
    lang = (language or "").strip().lower()
    return lang in NON_VI_RAW_LANGUAGE_CODES


def story_priority_sort_key(
    *,
    source_code: str,
    rank_position: int | None,
    reader_rank: int | None = None,
    reader_score: float | None = None,
    language: str | None = None,
    prefer_vi: bool = False,
) -> tuple[int, int, int, float, str]:
    """Python mirror of story_priority_order_sql() for in-memory sorts."""
    non_vi = 0 if is_non_vi_story(source_code=source_code, language=language) else 1
    lang_bucket = (1 - non_vi) if prefer_vi else non_vi
    eff = effective_story_rank(rank_position=rank_position, reader_rank=reader_rank)
    rank = eff if eff is not None else 2_147_483_647
    score = float(reader_score or 0.0)
    return (lang_bucket, rank_tier(eff), rank, -score, source_code)


def slugify_category(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", value.strip().lower())
    ascii_value = normalized.encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_value).strip("-")
    if slug:
        return slug
    return re.sub(r"\s+", "-", value.strip().lower()).strip("-") or "category"


def normalize_category_name(value: str) -> str:
    compact = re.sub(r"\s+", " ", value or "").strip().lower()
    ascii_value = unicodedata.normalize("NFKD", compact).encode("ascii", "ignore").decode("ascii")
    return ascii_value if ascii_value else compact


def split_category_names(value: str | None) -> list[str]:
    if not value:
        return []
    names = [
        re.sub(r"\s+", " ", item).strip()
        for item in re.split(r"[,，/|;；、·]+", value)
        if re.sub(r"\s+", " ", item).strip()
    ]
    return list(dict.fromkeys(names))


def upsert_source(code: str, name: str, base_url: str) -> dict[str, Any]:
    with connect() as conn:
        row = conn.execute(
            """
            INSERT INTO sources (code, name, base_url)
            VALUES (%s, %s, %s)
            ON CONFLICT (code)
            DO UPDATE SET name = EXCLUDED.name, base_url = EXCLUDED.base_url, updated_at = now()
            RETURNING *
            """,
            (code, name, base_url),
        ).fetchone()
        assert row is not None
        return dict(row)


def get_source(code: str) -> dict[str, Any]:
    with connect() as conn:
        row = conn.execute("SELECT * FROM sources WHERE code = %s", (code,)).fetchone()
        if row is None:
            raise ValueError(f"Unknown source: {code}")
        return dict(row)


def get_story_by_id(story_id: str) -> dict[str, Any]:
    with connect() as conn:
        row = conn.execute(
            """
            SELECT s.*, src.code AS source_code, src.base_url AS source_base_url
            FROM stories s
            JOIN sources src ON src.id = s.source_id
            WHERE s.id = %s
            """,
            (story_id,),
        ).fetchone()
        if row is None:
            raise ValueError(f"Unknown story id: {story_id}")
        return dict(row)


def get_chapter_by_story_number(story_id: str, chapter_number: int) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute(
            """
            SELECT id, chapter_number, raw_text_content, translated_text_content, polished_text_content
            FROM chapters
            WHERE story_id = %(story_id)s::uuid AND chapter_number = %(chapter_number)s
            """,
            {"story_id": story_id, "chapter_number": chapter_number},
        ).fetchone()
        return dict(row) if row else None


def find_stories(
    *,
    title_contains: str | None = None,
    source_url: str | None = None,
    source_codes: list[str] | None = None,
    limit: int = 20,
) -> list[dict[str, Any]]:
    query = """
        SELECT s.*, src.code AS source_code, src.base_url AS source_base_url
        FROM stories s
        JOIN sources src ON src.id = s.source_id
        WHERE s.is_active = TRUE
    """
    params: list[Any] = []
    if title_contains:
        query += " AND (s.title ILIKE %s OR s.original_title ILIKE %s OR s.display_title ILIKE %s)"
        needle = f"%{title_contains}%"
        params.extend([needle, needle, needle])
    if source_url:
        query += " AND rtrim(s.source_url, '/') = %s"
        params.append(source_url.rstrip("/"))
    if source_codes:
        query += " AND src.code = ANY(%s)"
        params.append(source_codes)
    query += " ORDER BY s.updated_at DESC, s.created_at DESC"
    if limit > 0:
        query += " LIMIT %s"
        params.append(limit)

    with connect() as conn:
        rows = conn.execute(query, params).fetchall()
        return [dict(row) for row in rows]


def list_bilingual_ready_stories(
    *,
    source_codes: Sequence[str] | None = None,
    min_polished: int = 1,
    min_bilingual_chapters: int = 1,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """Stories with both EN raw and VI polished text on the same chapter (bilingual reader)."""
    codes = list(source_codes or ENGLISH_LEARNING_SOURCE_CODES)
    min_polished = max(0, int(min_polished))
    min_bilingual = max(1, int(min_bilingual_chapters))
    limit = max(1, int(limit))

    query = """
        SELECT
          s.id,
          s.title,
          src.code AS source_code,
          s.rank_position,
          COUNT(*) FILTER (WHERE c.is_polished) AS polished_count,
          COUNT(*) FILTER (
            WHERE length(COALESCE(c.raw_text_content, '')) > 100
          ) AS raw_count,
          COUNT(*) FILTER (
            WHERE c.is_polished
              AND length(COALESCE(c.raw_text_content, '')) > 100
              AND length(COALESCE(c.polished_text_content, '')) > 100
          ) AS bilingual_ready_count,
          MAX(c.chapter_number) FILTER (
            WHERE c.is_polished
              AND length(COALESCE(c.raw_text_content, '')) > 100
              AND length(COALESCE(c.polished_text_content, '')) > 100
          ) AS max_bilingual_chapter
        FROM stories s
        JOIN sources src ON src.id = s.source_id
        JOIN chapters c ON c.story_id = s.id
        WHERE s.is_active = TRUE
          AND src.code = ANY(%s)
        GROUP BY s.id, s.title, src.code, s.rank_position
        HAVING COUNT(*) FILTER (WHERE c.is_polished) >= %s
           AND COUNT(*) FILTER (
             WHERE c.is_polished
               AND length(COALESCE(c.raw_text_content, '')) > 100
               AND length(COALESCE(c.polished_text_content, '')) > 100
           ) >= %s
        ORDER BY bilingual_ready_count DESC, s.rank_position ASC NULLS LAST, s.title ASC
        LIMIT %s
    """
    with connect() as conn:
        rows = conn.execute(
            query,
            (codes, min_polished, min_bilingual, limit),
        ).fetchall()
        return [dict(row) for row in rows]


def update_story_metadata(story_id: str, metadata: dict[str, Any]) -> dict[str, Any]:
    with connect() as conn:
        row = conn.execute(
            """
            UPDATE stories
            SET metadata = COALESCE(metadata, '{}'::jsonb) || %s::jsonb,
                updated_at = now()
            WHERE id = %s
            RETURNING *
            """,
            (Jsonb(metadata), story_id),
        ).fetchone()
        if row is None:
            raise ValueError(f"Unknown story id: {story_id}")
        return dict(row)


def set_story_audio_hold(story_id: str, *, hold: bool, reason: str = "gated_bulk") -> dict[str, Any]:
    """Hold/release audio claim+enqueue for a story during gated text bulk (Codex)."""
    if hold:
        return update_story_metadata(
            story_id,
            {"audio_hold": True, "audio_hold_reason": reason},
        )
    return delete_story_metadata_keys(story_id, ["audio_hold", "audio_hold_reason"])


def story_audio_hold_active(story_id: str) -> bool:
    story = get_story_by_id(story_id)
    meta = story.get("metadata") or {}
    if not isinstance(meta, dict):
        return False
    return str(meta.get("audio_hold") or "").strip().lower() in {"1", "true", "yes", "on"}


def delete_story_metadata_keys(story_id: str, keys: list[str]) -> dict[str, Any]:
    """Remove specific keys from stories.metadata JSONB."""
    if not keys:
        return get_story_by_id(story_id)
    # Build successive JSONB key-deletion expression: metadata - 'k1' - 'k2' ...
    deletions = " - ".join(f"'{k}'" for k in keys)
    with connect() as conn:
        row = conn.execute(
            f"""
            UPDATE stories
            SET metadata = COALESCE(metadata, '{{}}'::jsonb) - {deletions},
                updated_at = now()
            WHERE id = %s
            RETURNING *
            """,
            (story_id,),
        ).fetchone()
        if row is None:
            raise ValueError(f"Unknown story id: {story_id}")
        return dict(row)


def get_story_source_urls_by_source(source_code: str) -> set[str]:
    """Return all source_urls for a given source_code (for new-story detection)."""
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT s.source_url
            FROM stories s
            JOIN sources src ON src.id = s.source_id
            WHERE src.code = %s AND s.source_url IS NOT NULL
            """,
            (source_code,),
        ).fetchall()
        return {row["source_url"] for row in rows}


def update_story_author(story_id: str, author: str, metadata: dict[str, Any] | None = None) -> dict[str, Any]:
    cleaned_author = re.sub(r"\s+", " ", author or "").strip()
    if not cleaned_author:
        raise ValueError("author is empty")
    with connect() as conn:
        row = conn.execute(
            """
            UPDATE stories
            SET author = %s,
                metadata = metadata || %s::jsonb,
                updated_at = now()
            WHERE id = %s
            RETURNING *
            """,
            (cleaned_author, Jsonb(metadata or {}), story_id),
        ).fetchone()
        if row is None:
            raise ValueError(f"Unknown story id: {story_id}")
        return dict(row)


def get_story_chapter_bounds(story_id: str) -> dict[str, int]:
    with connect() as conn:
        row = conn.execute(
            """
            SELECT
                COALESCE(MIN(chapter_number), 0) AS min_chapter,
                COALESCE(MAX(chapter_number), 0) AS max_chapter,
                COUNT(*)::int AS chapter_count
            FROM chapters
            WHERE story_id = %s
            """,
            (story_id,),
        ).fetchone()
        assert row is not None
        return {
            "min_chapter": int(row["min_chapter"] or 0),
            "max_chapter": int(row["max_chapter"] or 0),
            "chapter_count": int(row["chapter_count"] or 0),
        }


def get_story_chapter_progress(story_id: str) -> dict[str, int]:
    with connect() as conn:
        stats = conn.execute(
            """
            SELECT
                COALESCE(MIN(chapter_number), 0) AS min_chapter,
                COALESCE(MAX(chapter_number), 0) AS max_chapter,
                COALESCE(MAX(chapter_number) FILTER (WHERE is_downloaded), 0) AS max_downloaded_chapter,
                COALESCE(MAX(chapter_number) FILTER (WHERE is_polished), 0) AS max_polished_chapter,
                COUNT(*)::int AS chapter_count,
                COUNT(*) FILTER (WHERE is_downloaded)::int AS downloaded_count,
                COUNT(*) FILTER (WHERE is_polished)::int AS polished_count
            FROM chapters
            WHERE story_id = %s
            """,
            (story_id,),
        ).fetchone()
        assert stats is not None
        first_unpolished = conn.execute(
            """
            SELECT COALESCE(MIN(chapter_number), 0) AS chapter_number
            FROM chapters
            WHERE story_id = %s
              AND is_polished = FALSE
            """,
            (story_id,),
        ).fetchone()
        assert first_unpolished is not None
        first_tail_unpolished = conn.execute(
            """
            WITH stats AS (
                SELECT COALESCE(MAX(chapter_number), 0) AS max_chapter
                FROM chapters
                WHERE story_id = %s
            )
            SELECT COALESCE(MIN(c.chapter_number), 0) AS chapter_number
            FROM chapters c, stats
            WHERE c.story_id = %s
              AND c.is_polished = FALSE
              AND c.chapter_number >= GREATEST(stats.max_chapter - 50, 1)
            """,
            (story_id, story_id),
        ).fetchone()
        assert first_tail_unpolished is not None
        return {
            "min_chapter": int(stats["min_chapter"] or 0),
            "max_chapter": int(stats["max_chapter"] or 0),
            "max_downloaded_chapter": int(stats["max_downloaded_chapter"] or 0),
            "max_polished_chapter": int(stats["max_polished_chapter"] or 0),
            "chapter_count": int(stats["chapter_count"] or 0),
            "downloaded_count": int(stats["downloaded_count"] or 0),
            "polished_count": int(stats["polished_count"] or 0),
            "first_unpolished_chapter": int(first_unpolished["chapter_number"] or 0),
            "first_tail_unpolished_chapter": int(first_tail_unpolished["chapter_number"] or 0),
        }


def list_story_chapter_crawl_states(story_id: str) -> dict[int, dict[str, Any]]:
    """Map chapter_number -> download/lock flags for crawl skip decisions (DB-only mode)."""
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT
                chapter_number,
                is_downloaded,
                is_locked,
                (COALESCE(length(raw_text_content), 0) > 0) AS has_raw
            FROM chapters
            WHERE story_id = %s
            """,
            (story_id,),
        ).fetchall()
        return {
            int(row["chapter_number"]): {
                "is_downloaded": bool(row["is_downloaded"]),
                "is_locked": bool(row["is_locked"]),
                "has_raw": bool(row["has_raw"]),
            }
            for row in rows
        }


def downloaded_chapter_numbers(story_id: str) -> set[int]:
    """Chapters a crawler must not fetch again unless asked to overwrite.

    A recrawl request keeps the raw text but clears is_downloaded, so both are needed.
    """
    return {
        number
        for number, state in list_story_chapter_crawl_states(story_id).items()
        if state["has_raw"] and state["is_downloaded"]
    }


def list_story_chapter_urls(story_id: str) -> dict[int, str]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT chapter_number, source_url FROM chapters WHERE story_id = %s", (story_id,)
        ).fetchall()
        return {int(row["chapter_number"]): row["source_url"] or "" for row in rows}


def find_filled_url_twin(story: dict[str, Any]) -> dict[str, Any] | None:
    """Row for the same page (URL differs only by a trailing slash) to crawl instead of this empty one.

    If both are empty, the lower id wins so that only one of them gets the chapters.
    """
    with connect() as conn:
        row = conn.execute(
            """
            SELECT o.id, o.title
            FROM stories o
            WHERE o.source_id = %(source_id)s
              AND o.source_url IN (rtrim(%(url)s, '/'), rtrim(%(url)s, '/') || '/')
              AND o.id <> %(id)s
              AND (EXISTS (SELECT 1 FROM chapters c WHERE c.story_id = o.id) OR (o.is_active AND o.id < %(id)s))
              AND NOT EXISTS (SELECT 1 FROM chapters c WHERE c.story_id = %(id)s)
            LIMIT 1
            """,
            {"source_id": story["source_id"], "url": story["source_url"], "id": story["id"]},
        ).fetchone()
        return dict(row) if row is not None else None


def update_story_source_rank(
    source_code: str, source_url: str, *, source_story_id: str, rank_name: str | None, rank_position: int | None
) -> dict[str, Any] | None:
    """Refresh only the source rank of a stored story. Returns None when the story is new."""
    source = get_source(source_code)
    with connect() as conn:
        row = conn.execute(
            """
            SELECT id FROM stories
            WHERE source_id = %s AND rtrim(source_url, '/') = rtrim(%s, '/')
            ORDER BY is_active DESC, EXISTS (SELECT 1 FROM chapters c WHERE c.story_id = stories.id) DESC
            LIMIT 1
            """,
            (source["id"], source_url),
        ).fetchone()
    if row is None and source_code in STABLE_SOURCE_STORY_ID_CODES:
        row = find_story_by_source_story_id(str(source["id"]), source_story_id)
    if row is None:
        return None
    with connect() as conn:
        updated = conn.execute(
            """
            UPDATE stories
            SET rank_name = COALESCE(%s, rank_name),
                rank_position = COALESCE(%s, rank_position),
                metadata = COALESCE(metadata, '{}'::jsonb) || jsonb_build_object('discovery_updated_at', now()),
                updated_at = now()
            WHERE id = %s
            RETURNING *
            """,
            (rank_name if rank_position else None, rank_position, row["id"]),
        ).fetchone()
        record_source_rank_snapshot(
            conn, story_id=str(row["id"]), source_code=source_code, rank_name=rank_name, rank_position=rank_position
        )
        return dict(updated)


def upsert_category(
    name: str,
    *,
    language: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    normalized_name = normalize_category_name(name)
    if not normalized_name:
        raise ValueError("Category name is empty")
    with connect() as conn:
        row = conn.execute(
            """
            INSERT INTO categories (slug, name, normalized_name, language, metadata)
            VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT (normalized_name)
            DO UPDATE SET
                name = EXCLUDED.name,
                language = COALESCE(EXCLUDED.language, categories.language),
                metadata = categories.metadata || EXCLUDED.metadata,
                updated_at = now()
            RETURNING *
            """,
            (slugify_category(name), name.strip(), normalized_name, language, Jsonb(metadata or {})),
        ).fetchone()
        assert row is not None
        return dict(row)


def _ensure_browse_category(conn: Any, slug: str) -> dict[str, Any]:
    from story_db.story_pipeline_db.category_taxonomy import (
        browse_display_name,
        browse_normalized_name,
    )

    name = browse_display_name(slug)
    normalized = browse_normalized_name(slug)
    row = conn.execute(
        """
        INSERT INTO categories (slug, name, normalized_name, language, is_excluded, metadata)
        VALUES (%s, %s, %s, 'vi', FALSE, '{"kind":"browse"}'::jsonb)
        ON CONFLICT (slug)
        DO UPDATE SET
            name = EXCLUDED.name,
            normalized_name = EXCLUDED.normalized_name,
            is_excluded = FALSE,
            language = COALESCE(categories.language, 'vi'),
            metadata = COALESCE(categories.metadata, '{}'::jsonb) || '{"kind":"browse"}'::jsonb,
            updated_at = now()
        RETURNING *
        """,
        (slug, name, normalized),
    ).fetchone()
    assert row is not None
    return dict(row)


def sync_story_categories(
    story_id: str,
    names: list[str],
    *,
    language: str | None = None,
) -> list[dict[str, Any]]:
    """Replace story browse category links with mapped canonical genres.

    Source tags are mapped via category_taxonomy; junk/meta tags are dropped.
    Always sets primary_category_id to a browse genre (fallback ``khac``).
    Atomically deletes previous story_categories rows for this story.
    """
    from story_db.story_pipeline_db.category_taxonomy import (
        PRIMARY_FALLBACK_SLUG,
        browse_display_name,
        map_source_tags_to_canonical,
        map_tag_to_canonical,
        pick_primary,
    )

    del language  # reserved for future language-aware mapping
    cleaned_names = [name for name in dict.fromkeys(names) if normalize_category_name(name)]
    canonical_slugs = map_source_tags_to_canonical(cleaned_names)
    primary_slug = pick_primary(canonical_slugs)
    if primary_slug not in canonical_slugs:
        canonical_slugs = [primary_slug, *canonical_slugs]

    # Best-effort original tag label per canonical slug
    source_label: dict[str, str] = {}
    for name in cleaned_names:
        mapped = map_tag_to_canonical(name)
        if mapped and mapped not in source_label:
            source_label[mapped] = name.strip()

    categories: list[dict[str, Any]] = []
    with connect() as conn:
        conn.execute("DELETE FROM story_categories WHERE story_id = %s", (story_id,))
        for slug in canonical_slugs:
            category = _ensure_browse_category(conn, slug)
            conn.execute(
                """
                INSERT INTO story_categories (story_id, category_id, source_category_name)
                VALUES (%s, %s, %s)
                ON CONFLICT (story_id, category_id)
                DO UPDATE SET source_category_name = EXCLUDED.source_category_name
                """,
                (
                    story_id,
                    category["id"],
                    source_label.get(slug) or browse_display_name(slug),
                ),
            )
            categories.append(category)

        primary = next((c for c in categories if c.get("slug") == primary_slug), None)
        if primary is None:
            primary = _ensure_browse_category(conn, PRIMARY_FALLBACK_SLUG)
            conn.execute(
                """
                INSERT INTO story_categories (story_id, category_id, source_category_name)
                VALUES (%s, %s, %s)
                ON CONFLICT (story_id, category_id) DO NOTHING
                """,
                (story_id, primary["id"], browse_display_name(PRIMARY_FALLBACK_SLUG)),
            )
            categories.append(primary)

        conn.execute(
            """
            UPDATE stories
            SET primary_category_id = %s, updated_at = now()
            WHERE id = %s
            """,
            (primary["id"], story_id),
        )
    return categories


_PUNCT_STRIP_RE = re.compile(r"[^\w\s]", re.UNICODE)
_STRONG_ORIG_TITLE_MIN_LEN = 10   # original_title must be at least this long to trust
_MEDIUM_TITLE_AUTHOR_MIN_AUTHOR_LEN = 3  # author must be at least this long for title+author match


def _normalize_for_dedup(s: str) -> str:
    t = (s or "").strip().lower()
    t = _PUNCT_STRIP_RE.sub(" ", t)
    return " ".join(t.split())

# Keep legacy alias used by deduplicate_stories imports (if any)
_normalize_title_for_dedup = _normalize_for_dedup


def find_canonical_story(
    title: str,
    original_title: str | None,
    author: str | None,
    source_id: str,
    *,
    title_en: str | None = None,
    title_ko: str | None = None,
    title_zh: str | None = None,
) -> tuple[dict[str, Any], str] | tuple[None, None]:
    """Return (canonical_story, match_reason) from a *different* source, or (None, None).

    Match levels (all require different source_id):

    Strong — title_en/title_ko/title_zh column match (len >= 10):
      Uses the new language-specific title columns which are reliably populated.
      Two EN sources sharing the same title_en are almost certainly the same work.

    Medium — normalized title + normalized author both match (author len >= 3):
      Safe when both signals agree. Avoids false positives from generic titles alone.

    original_title is kept as a fallback signal when language-specific cols are absent.
    SQL normalizes punct on both sides so apostrophe variants compare equal.
    """
    norm_title_en = _normalize_for_dedup(title_en or "")
    norm_title_ko = _normalize_for_dedup(title_ko or "")
    norm_title_zh = _normalize_for_dedup(title_zh or "")
    norm_title = _normalize_for_dedup(title or "")
    norm_author = _normalize_for_dedup(author or "")

    # Build SQL norm helper (inline function string)
    _sql_norm = ("trim(regexp_replace(regexp_replace(lower(trim({col})),"
                 " '[^[:alnum:][:space:]]', ' ', 'g'), '\\s+', ' ', 'g'))")

    def sql_norm(col: str) -> str:
        return _sql_norm.format(col=col)

    # Collect non-empty language-specific norms to search by
    lang_filters = []
    lang_params: dict[str, Any] = {}
    for param, col in [
        ("norm_title_en", "s.title_en"),
        ("norm_title_ko", "s.title_ko"),
        ("norm_title_zh", "s.title_zh"),
    ]:
        val = locals()[param]
        if val and len(val) >= _STRONG_ORIG_TITLE_MIN_LEN:
            lang_filters.append(
                f"({sql_norm(col)} = %({param})s AND {col} IS NOT NULL)"
            )
            lang_params[param] = val

    title_where = sql_norm("s.title") + " = %(norm_title)s"
    where_parts = lang_filters + [title_where]

    with connect() as conn:
        candidates = conn.execute(
            f"""
            SELECT s.*, src.code AS source_code
            FROM stories s
            JOIN sources src ON src.id = s.source_id
            WHERE s.source_id != %(source_id)s
              AND s.is_active = TRUE
              AND ({' OR '.join(where_parts)})
            ORDER BY
              (SELECT COUNT(*) FROM chapters c WHERE c.story_id = s.id AND c.is_polished) DESC,
              (SELECT COUNT(*) FROM chapters c WHERE c.story_id = s.id AND c.is_translated) DESC,
              (SELECT COUNT(*) FROM chapters c WHERE c.story_id = s.id AND c.is_downloaded) DESC,
              s.created_at ASC
            LIMIT 10
            """,
            {"source_id": source_id, "norm_title": norm_title, **lang_params},
        ).fetchall()

    for row in candidates:
        row_norm_en = _normalize_for_dedup(row.get("title_en") or "")
        row_norm_ko = _normalize_for_dedup(row.get("title_ko") or "")
        row_norm_zh = _normalize_for_dedup(row.get("title_zh") or "")
        row_norm_title = _normalize_for_dedup(row.get("title") or "")
        row_norm_author = _normalize_for_dedup(row.get("author") or "")

        # Strong match: language-specific title column
        for norm_val, row_val, label in [
            (norm_title_en, row_norm_en, "title_en"),
            (norm_title_ko, row_norm_ko, "title_ko"),
            (norm_title_zh, row_norm_zh, "title_zh"),
        ]:
            if (norm_val and len(norm_val) >= _STRONG_ORIG_TITLE_MIN_LEN
                    and row_val and norm_val == row_val):
                return dict(row), f"{label}={norm_val!r}"

        # Medium match: title + author both match
        if (norm_title and norm_author and len(norm_author) >= _MEDIUM_TITLE_AUTHOR_MIN_AUTHOR_LEN
                and norm_title == row_norm_title and norm_author == row_norm_author):
            return dict(row), f"title+author={norm_title!r}+{norm_author!r}"

    return None, None


# Backward-compatible alias (used by deduplicate_stories.py if imported directly)
def find_canonical_story_by_title(title: str, source_id: str) -> dict[str, Any] | None:
    canonical, _ = find_canonical_story(title, None, None, source_id)
    return canonical


def find_story_by_source_story_id(
    source_id: str,
    source_story_id: str,
) -> dict[str, Any] | None:
    """Return the richest story row for (source_id, source_story_id), if any.

    Visible rows win: merged duplicates stay in the table with is_active = FALSE,
    and crawling into one of those would hide the new chapters.
    """
    sid = (source_story_id or "").strip()
    if not sid:
        return None
    # Older Royal Road rows stored the slug as source_story_id; the number is only in the URL.
    url_pattern = f"%royalroad.com/fiction/{sid}/%" if sid.isdigit() else None
    with connect() as conn:
        row = conn.execute(
            """
            SELECT s.*
            FROM stories s
            WHERE s.source_id = %s
              AND (s.source_story_id = %s OR s.source_url LIKE %s)
            ORDER BY
              s.is_active DESC,
              (SELECT COUNT(*) FROM chapters c WHERE c.story_id = s.id AND c.is_downloaded) DESC,
              (SELECT COUNT(*) FROM chapters c WHERE c.story_id = s.id) DESC,
              s.created_at ASC
            LIMIT 1
            """,
            (source_id, sid, url_pattern),
        ).fetchone()
        return dict(row) if row is not None else None


def _update_story_identity_fields(
    story_id: str,
    *,
    story: dict[str, Any],
    source_url: str | None,
    touch_catalog_checked_at: bool,
    title_en: str | None,
    title_ko: str | None,
    title_zh: str | None,
) -> dict[str, Any]:
    """Patch an existing story when rematched by durable source_story_id."""
    with connect() as conn:
        try:
            row = conn.execute(
                """
                UPDATE stories
                SET source_url = COALESCE(%s, source_url),
                    catalog_url = COALESCE(%s, catalog_url),
                    title = COALESCE(%s, title),
                    original_title = COALESCE(%s, original_title),
                    display_title = COALESCE(%s, display_title),
                    author = COALESCE(%s, author),
                    category = COALESCE(%s, category),
                    status = COALESCE(%s, status),
                    description = COALESCE(%s, description),
                    cover_image_url = COALESCE(%s, cover_image_url),
                    metadata = COALESCE(metadata, '{}'::jsonb) || %s::jsonb,
                    rank_name = COALESCE(%s, rank_name),
                    rank_position = COALESCE(%s, rank_position),
                    total_chapters = GREATEST(total_chapters, COALESCE(%s, 0)),
                    free_chapters = COALESCE(%s, free_chapters),
                    locked_chapters = COALESCE(%s, locked_chapters),
                    is_completed = COALESCE(%s, is_completed),
                    last_catalog_checked_at = CASE
                        WHEN %s THEN now()
                        ELSE last_catalog_checked_at
                    END,
                    title_en = COALESCE(%s, title_en),
                    title_ko = COALESCE(%s, title_ko),
                    title_zh = COALESCE(%s, title_zh),
                    updated_at = now()
                WHERE id = %s
                RETURNING *
                """,
                (
                    source_url,
                    story.get("catalog_url") or source_url,
                    story.get("title"),
                    story.get("original_title") or story.get("title"),
                    story.get("display_title"),
                    story.get("author"),
                    story.get("category"),
                    story.get("status"),
                    story.get("description"),
                    story.get("cover_image_url"),
                    Jsonb(story.get("metadata") or {}),
                    story.get("rank_name"),
                    story.get("rank_position"),
                    story.get("total_chapters") or 0,
                    story.get("free_chapters"),
                    story.get("locked_chapters"),
                    story.get("is_completed"),
                    touch_catalog_checked_at,
                    title_en,
                    title_ko,
                    title_zh,
                    story_id,
                ),
            ).fetchone()
        except UniqueViolation:
            # New slug already owned by a duplicate row — keep identity URL as-is.
            conn.rollback()
            row = conn.execute(
                """
                UPDATE stories
                SET title = COALESCE(%s, title),
                    original_title = COALESCE(%s, original_title),
                    display_title = COALESCE(%s, display_title),
                    author = COALESCE(%s, author),
                    category = COALESCE(%s, category),
                    status = COALESCE(%s, status),
                    description = COALESCE(%s, description),
                    cover_image_url = COALESCE(%s, cover_image_url),
                    metadata = COALESCE(metadata, '{}'::jsonb) || %s::jsonb,
                    rank_name = COALESCE(%s, rank_name),
                    rank_position = COALESCE(%s, rank_position),
                    total_chapters = GREATEST(total_chapters, COALESCE(%s, 0)),
                    last_catalog_checked_at = CASE
                        WHEN %s THEN now()
                        ELSE last_catalog_checked_at
                    END,
                    title_en = COALESCE(%s, title_en),
                    title_ko = COALESCE(%s, title_ko),
                    title_zh = COALESCE(%s, title_zh),
                    updated_at = now()
                WHERE id = %s
                RETURNING *
                """,
                (
                    story.get("title"),
                    story.get("original_title") or story.get("title"),
                    story.get("display_title"),
                    story.get("author"),
                    story.get("category"),
                    story.get("status"),
                    story.get("description"),
                    story.get("cover_image_url"),
                    Jsonb(story.get("metadata") or {}),
                    story.get("rank_name"),
                    story.get("rank_position"),
                    story.get("total_chapters") or 0,
                    touch_catalog_checked_at,
                    title_en,
                    title_ko,
                    title_zh,
                    story_id,
                ),
            ).fetchone()
        assert row is not None
        return dict(row)


def _existing_story_for_admission(
    source: dict[str, Any], source_code: str, story: dict[str, Any]
) -> dict[str, Any] | None:
    """Best-effort lookup of an already-stored row for the challenge-title guard."""
    ssid = (story.get("source_story_id") or "").strip() or None
    if ssid and source_code in STABLE_SOURCE_STORY_ID_CODES:
        found = find_story_by_source_story_id(str(source["id"]), ssid)
        if found is not None:
            return found
    url = (story.get("source_url") or "").strip() or None
    if url:
        with connect() as conn:
            row = conn.execute(
                "SELECT * FROM stories WHERE source_id = %s AND source_url = %s",
                (source["id"], url),
            ).fetchone()
            if row is not None:
                return dict(row)
    return None


# Headings of bot-check pages that sites serve in place of the story page.
# Kept narrow: a real novel may be called "Just a Moment", without the trailing dots.
_BOT_CHECK_TITLE_RE = re.compile(
    r"checking your (?:connection|browser)|^just a moment\s*(?:\.{3}|…)$|^attention required!?\s*\|\s*cloudflare",
    re.IGNORECASE,
)


def is_bot_check_title(title: str | None) -> bool:
    return bool(_BOT_CHECK_TITLE_RE.search((title or "").strip()))


_EDITORIAL_FIELDS = ("title", "original_title", "author", "category", "description", "cover_image_url")


def _has_chapters(story_id: str) -> bool:
    with connect() as conn:
        return conn.execute("SELECT 1 FROM chapters WHERE story_id = %s LIMIT 1", (story_id,)).fetchone() is not None


def _keep_stored_details(stored: dict[str, Any], story: dict[str, Any], *, all_details: bool) -> dict[str, Any]:
    """Titles, descriptions and covers are repaired or generated locally, so a re-crawl must not replace them."""
    kept = {key: stored[key] for key in _EDITORIAL_FIELDS if all_details and stored.get(key)}
    if (stored.get("cover_image_url") or "").startswith("/covers/"):
        kept["cover_image_url"] = stored["cover_image_url"]
    return {**story, **kept}


def upsert_story(source_code: str, story: dict[str, Any]) -> dict[str, Any]:
    # The whole page was a bot check, so nothing parsed from it may replace stored data.
    if is_bot_check_title(story.get("title")):
        raise ValueError(f"Bot-check page instead of a story: {story.get('source_url')} | {story['title']}")
    source = get_source(source_code)
    touch_catalog_checked_at = story.get("touch_catalog_checked_at", True)

    # P1-A discovery admission guard (env-gated; default off → no-op). A title captured
    # from a challenge/interstitial page must never overwrite a known-good stored title.
    # DISCOVERY_ADMISSION = off | shadow | enforce. Shadow only logs; enforce substitutes
    # the existing good title (both the stable-id update path and the INSERT ON CONFLICT
    # path then persist that title, not the challenge string). is_active is left untouched
    # — real stories are preserved, never quarantined.
    import os as _os

    _adm = (_os.environ.get("DISCOVERY_ADMISSION", "off") or "off").strip().lower()
    _adm_sources = {
        s.strip().lower()
        for s in (_os.environ.get("DISCOVERY_ADMISSION_SOURCES") or "").replace(",", " ").split()
        if s.strip()
    }
    _adm_enforce_here = _adm == "enforce" and (
        not _adm_sources or (source_code or "").lower() in _adm_sources
    )
    from scripts.story_pipeline.raw_content_validator import looks_like_challenge_title

    _hold_new_challenge = False  # force a brand-new challenge-title story inactive post-insert
    if _adm in ("shadow", "enforce") and looks_like_challenge_title(story.get("title")):
        try:
            _existing = _existing_story_for_admission(source, source_code, story)
        except Exception:
            _existing = None
        print(
            f"[DISCOVERY_ADMISSION] mode={_adm} source={source_code} enforce_here={_adm_enforce_here} "
            f"challenge_title={story.get('title')!r} existing={'yes' if _existing else 'no'}",
            flush=True,
        )
        if _adm_enforce_here:
            from datetime import datetime, timezone

            if _existing and _existing.get("title"):
                # Existing story: preserve the known-good title, never overwrite with the
                # challenge string. is_active untouched (real story, never quarantined).
                _md = dict(story.get("metadata") or {})
                _md["ingest_title_challenge_blocked_at"] = datetime.now(timezone.utc).isoformat()
                story = {
                    **story,
                    "title": _existing["title"],
                    "original_title": _existing.get("original_title") or _existing["title"],
                    "title_en": _existing.get("title_en"),
                    "title_ko": _existing.get("title_ko"),
                    "title_zh": _existing.get("title_zh"),
                    "metadata": _md,
                }
            elif not _existing:
                # Brand-new story whose ONLY title is a challenge string: a direct repo
                # insert must NOT create an active story (defense-in-depth beyond
                # discover_hot_stories.apply_filters). Hold it inactive post-insert.
                _hold_new_challenge = True
                _md = dict(story.get("metadata") or {})
                _md["ingest_challenge_title_held_at"] = datetime.now(timezone.utc).isoformat()
                story = {**story, "metadata": _md}

    # Auto-derive language-specific title fields if caller doesn't provide them.
    # Callers may override by passing title_en/title_ko/title_zh explicitly.
    # Must be derived before the dedup call so they're available as search signals.
    lang = (story.get("language") or "zh").lower()
    title_en = story.get("title_en") or (story["title"] if lang == "en" else None)
    title_ko = story.get("title_ko") or (story["title"] if lang == "ko" else None)
    title_zh = story.get("title_zh") or (story["title"] if lang == "zh" else None)

    source_story_id = (story.get("source_story_id") or "").strip() or None
    # A re-crawl passes the row it started from. Update exactly that row: matching by
    # title or URL could redirect the new chapters into another story.
    known_id = story.get("id")
    # Same-source durable id (e.g. Royal Road fiction id): update URL in place
    # instead of inserting a second row when the slug changes.
    if known_id or (
        source_story_id
        and source_code in STABLE_SOURCE_STORY_ID_CODES
        and not story.get("skip_dedup")
    ):
        by_sid = (
            get_story_by_id(str(known_id))
            if known_id
            else find_story_by_source_story_id(str(source["id"]), source_story_id or "")
        )
        if by_sid is not None:
            keep_details = _has_chapters(str(by_sid["id"]))
            story = _keep_stored_details(by_sid, story, all_details=keep_details)
            if keep_details:
                title_en, title_ko, title_zh = (by_sid.get(k) for k in ("title_en", "title_ko", "title_zh"))
            new_url = (story.get("source_url") or "").strip() or None
            updated = _update_story_identity_fields(
                str(by_sid["id"]),
                story=story,
                source_url=new_url if new_url and new_url != by_sid.get("source_url") else None,
                touch_catalog_checked_at=touch_catalog_checked_at,
                title_en=title_en,
                title_ko=title_ko,
                title_zh=title_zh,
            )
            metadata = story.get("metadata") or {}
            category_names = split_category_names(story.get("category"))
            for tag in metadata.get("tags") or []:
                if isinstance(tag, str):
                    category_names.extend(split_category_names(tag))
            if category_names and not (keep_details and by_sid.get("primary_category_id")):
                with connect() as conn:
                    conn.execute(
                        """
                        UPDATE stories
                        SET metadata = COALESCE(metadata, '{}'::jsonb) || %s::jsonb,
                            updated_at = now()
                        WHERE id = %s
                        """,
                        (Jsonb({"source_tags": list(dict.fromkeys(category_names))}), updated["id"]),
                    )
                # Without tags the sync would move the story to the fallback category.
                sync_story_categories(updated["id"], category_names, language=story.get("language"))
            return updated

    # Cross-source duplicate check using language-specific title columns + author match.
    # original_title alone is NOT used: crawlers may store the display title there.
    # Title-only match is also intentionally NOT used (too many false positives).
    if not story.get("skip_dedup"):
        canonical, match_reason = find_canonical_story(
            title=story.get("title", ""),
            original_title=None,
            author=story.get("author"),
            source_id=source["id"],
            title_en=title_en,
            title_ko=title_ko,
            title_zh=title_zh,
        )
        if canonical:
            import sys
            print(
                f"[DEDUP] '{story.get('title')}' matched canonical "
                f"'{canonical.get('title')}' from '{canonical.get('source_code', '?')}' "
                f"via {match_reason} (id={canonical['id']}). Skipping duplicate insert.",
                file=sys.stderr,
            )
            return canonical

    with connect() as conn:
        row = conn.execute(
            """
            INSERT INTO stories (
                source_id, source_story_id, title, original_title, display_title, author, category, status,
                language, source_url, catalog_url, description, cover_image_url, metadata, rank_name, rank_position,
                total_chapters, free_chapters, locked_chapters, is_completed, last_catalog_checked_at,
                title_en, title_ko, title_zh
            )
            VALUES (
                %(source_id)s, %(source_story_id)s, %(title)s, %(original_title)s, %(display_title)s, %(author)s,
                %(category)s, %(status)s, %(language)s, %(source_url)s, %(catalog_url)s,
                %(description)s, %(cover_image_url)s, %(metadata)s, %(rank_name)s, %(rank_position)s, %(total_chapters)s,
                %(free_chapters)s, %(locked_chapters)s, %(is_completed)s,
                CASE WHEN %(touch_catalog_checked_at)s THEN now() ELSE NULL END,
                %(title_en)s, %(title_ko)s, %(title_zh)s
            )
            ON CONFLICT (source_id, source_url)
            DO UPDATE SET
                source_story_id = EXCLUDED.source_story_id,
                title = EXCLUDED.title,
                original_title = EXCLUDED.original_title,
                display_title = COALESCE(EXCLUDED.display_title, stories.display_title),
                author = COALESCE(EXCLUDED.author, stories.author),
                category = COALESCE(EXCLUDED.category, stories.category),
                status = COALESCE(EXCLUDED.status, stories.status),
                catalog_url = COALESCE(EXCLUDED.catalog_url, stories.catalog_url),
                description = COALESCE(EXCLUDED.description, stories.description),
                cover_image_url = COALESCE(EXCLUDED.cover_image_url, stories.cover_image_url),
                metadata = stories.metadata || EXCLUDED.metadata,
                rank_name = COALESCE(EXCLUDED.rank_name, stories.rank_name),
                rank_position = COALESCE(EXCLUDED.rank_position, stories.rank_position),
                total_chapters = GREATEST(stories.total_chapters, EXCLUDED.total_chapters),
                free_chapters = COALESCE(%(free_chapters_update)s::int, stories.free_chapters),
                locked_chapters = COALESCE(%(locked_chapters_update)s::int, stories.locked_chapters),
                is_completed = COALESCE(%(is_completed_update)s::boolean, stories.is_completed),
                last_catalog_checked_at = CASE
                    WHEN %(touch_catalog_checked_at)s THEN now()
                    ELSE stories.last_catalog_checked_at
                END,
                title_en = COALESCE(EXCLUDED.title_en, stories.title_en),
                title_ko = COALESCE(EXCLUDED.title_ko, stories.title_ko),
                title_zh = COALESCE(EXCLUDED.title_zh, stories.title_zh),
                updated_at = now()
            RETURNING *, (xmax = 0) AS is_new_insert
            """,
            {
                "source_id": source["id"],
                "source_story_id": story.get("source_story_id"),
                "title": story["title"],
                "original_title": story.get("original_title") or story.get("title"),
                "display_title": story.get("display_title"),
                "author": story.get("author"),
                "category": story.get("category"),
                "status": story.get("status") or None,
                "language": lang,
                "source_url": story["source_url"],
                "catalog_url": story.get("catalog_url"),
                "description": story.get("description"),
                "cover_image_url": story.get("cover_image_url"),
                "metadata": Jsonb(story.get("metadata") or {}),
                "rank_name": story.get("rank_name"),
                "rank_position": story.get("rank_position"),
                "total_chapters": story.get("total_chapters") or 0,
                "free_chapters": story.get("free_chapters") or 0,
                "locked_chapters": story.get("locked_chapters") or 0,
                "is_completed": story.get("is_completed") or False,
                # NULL when the caller did not send the field, so an update keeps the stored value.
                "free_chapters_update": story.get("free_chapters"),
                "locked_chapters_update": story.get("locked_chapters"),
                "is_completed_update": story.get("is_completed"),
                "touch_catalog_checked_at": touch_catalog_checked_at,
                "title_en": title_en,
                "title_ko": title_ko,
                "title_zh": title_zh,
            },
        ).fetchone()
        assert row is not None
        story_row = dict(row)
        if _hold_new_challenge and story_row.get("is_new_insert"):
            conn.execute(
                "UPDATE stories SET is_active = FALSE, updated_at = now() WHERE id = %s",
                (story_row["id"],),
            )
            story_row["is_active"] = False
            print(
                f"[DISCOVERY_ADMISSION] held new challenge-title story inactive id={story_row['id']}",
                flush=True,
            )
        if story.get("rank_position"):
            record_source_rank_snapshot(
                conn,
                story_id=str(story_row["id"]),
                source_code=source_code,
                rank_name=story.get("rank_name"),
                rank_position=story.get("rank_position"),
            )

    metadata = story.get("metadata") or {}
    category_names = split_category_names(story.get("category"))
    for tag in metadata.get("tags") or []:
        if isinstance(tag, str):
            category_names.extend(split_category_names(tag))
    # Keep raw source tags for search/debug; browse links come from sync mapping.
    if category_names:
        merged_meta = dict(story_row.get("metadata") or {})
        merged_meta["source_tags"] = list(dict.fromkeys(category_names))
        with connect() as conn:
            conn.execute(
                """
                UPDATE stories
                SET metadata = COALESCE(metadata, '{}'::jsonb) || %s::jsonb, updated_at = now()
                WHERE id = %s
                """,
                (Jsonb({"source_tags": merged_meta["source_tags"]}), story_row["id"]),
            )
    sync_story_categories(story_row["id"], category_names, language=story.get("language"))
    return story_row


def upsert_chapter(story_id: str, chapter: dict[str, Any]) -> dict[str, Any]:
    source_url = chapter.get("source_url")
    chapter_number = int(chapter["chapter_number"])
    with connect() as conn:
        # Unique (story_id, source_url): keep existing mapping when URL already
        # lives under a different chapter_number (common on RR re-crawl).
        if source_url:
            by_url = conn.execute(
                """
                SELECT *
                FROM chapters
                WHERE story_id = %s AND source_url = %s
                """,
                (story_id, source_url),
            ).fetchone()
            if by_url is not None and int(by_url["chapter_number"]) != chapter_number:
                conn.execute(
                    """
                    UPDATE stories
                    SET total_chapters = GREATEST(total_chapters, %s),
                        updated_at = now()
                    WHERE id = %s
                    """,
                    (int(by_url["chapter_number"]), story_id),
                )
                return dict(by_url)

        # --- P1-A: raw-content validation gate (env-gated; default off → no-op) ---
        # CRAWL_RAW_VALIDATION = off | shadow | enforce ; CRAWL_RAW_VALIDATION_SOURCES
        # = canary allow-list. Shadow only logs; enforce blocks INVALID content by
        # dropping the new raw (COALESCE keeps last-good) and not marking downloaded.
        # NOTE: is_downloaded uses `chapters.is_downloaded OR EXCLUDED.is_downloaded`
        # below, so an existing TRUE is NEVER flipped to FALSE by a rejected write.
        # The decision is surfaced on the returned row (_raw_validation) so callers can
        # suppress success broadcasts/counters for a rejected write.
        import os as _os

        _rv_result: dict[str, Any] | None = None
        _rv_mode = (_os.environ.get("CRAWL_RAW_VALIDATION", "off") or "off").strip().lower()
        _rv_src = str(chapter.get("source_code") or "").lower()
        _rv_canary = {
            s.strip().lower()
            for s in (_os.environ.get("CRAWL_RAW_VALIDATION_SOURCES") or "").replace(",", " ").split()
            if s.strip()
        }
        # Whether a rejection/error at THIS write should actually block (enforce + the
        # source is in the canary, or no canary list set).
        _rv_enforce_here = _rv_mode == "enforce" and (not _rv_canary or _rv_src in _rv_canary)
        if (
            _rv_mode in ("shadow", "enforce")
            and chapter.get("raw_text_content")
            and chapter.get("is_downloaded")
        ):
            try:
                from scripts.story_pipeline.raw_content_validator import (
                    decide_download_policy,
                )

                _pol = decide_download_policy(
                    raw_text_content=chapter.get("raw_text_content"),
                    is_downloaded=bool(chapter.get("is_downloaded")),
                    source_code=_rv_src,
                    mode=_rv_mode,
                    canary_sources=_os.environ.get("CRAWL_RAW_VALIDATION_SOURCES"),
                )
                if _pol.log_line:
                    print(_pol.log_line, flush=True)
                _rv_result = {
                    "status": _pol.status,
                    "reason": _pol.reason,
                    "enforced": _pol.enforced,
                    "accepted_new_raw": not _pol.enforced,
                }
                if _pol.enforced:
                    chapter = {
                        **chapter,
                        "raw_text_content": _pol.raw_text_content,
                        "is_downloaded": _pol.is_downloaded,
                    }
            except Exception as _rv_exc:
                # Never let the gate crash a write. But for an ENFORCED source a validator
                # failure must FAIL CLOSED: an unverified raw must not be promoted. Drop
                # the new raw (COALESCE keeps last-good), do not mark downloaded, and record
                # the error so the chapter can be retried/reviewed. For off/shadow and
                # non-canary enforce, leave the write unchanged (fail-open, logged).
                print(
                    f"[RAW_VALIDATION] ERROR validator_failed mode={_rv_mode} "
                    f"source={_rv_src or '?'} enforce_here={_rv_enforce_here}: {_rv_exc!r}",
                    flush=True,
                )
                if _rv_enforce_here:
                    chapter = {**chapter, "raw_text_content": None, "is_downloaded": False}
                    _rv_result = {
                        "status": "error",
                        "reason": f"validator_failed: {_rv_exc!r}",
                        "enforced": True,
                        "accepted_new_raw": False,
                    }
                else:
                    _rv_result = {
                        "status": "error",
                        "reason": f"validator_failed: {_rv_exc!r}",
                        "enforced": False,
                        "accepted_new_raw": True,
                    }

        params = {
            "story_id": story_id,
            "source_chapter_id": chapter.get("source_chapter_id"),
            "chapter_number": chapter_number,
            "title": chapter["title"],
            "source_url": source_url,
            "volume": chapter.get("volume"),
            "is_locked": chapter.get("is_locked") or False,
            "lock_reason": chapter.get("lock_reason"),
            "raw_language": chapter.get("raw_language") or "zh",
            "raw_text_path": chapter.get("raw_text_path"),
            "translated_text_path": chapter.get("translated_text_path"),
            "polished_text_path": chapter.get("polished_text_path"),
            "raw_text_content": chapter.get("raw_text_content"),
            "translated_text_content": chapter.get("translated_text_content"),
            "polished_text_content": chapter.get("polished_text_content"),
            "audio_path": chapter.get("audio_path"),
            "is_downloaded": chapter.get("is_downloaded") or False,
            "is_translated": chapter.get("is_translated") or False,
            "is_polished": chapter.get("is_polished") or False,
            "is_audio_generated": chapter.get("is_audio_generated") or False,
        }
        insert_sql = """
            INSERT INTO chapters (
                story_id, source_chapter_id, chapter_number, title, source_url, volume,
                is_locked, lock_reason, raw_language, raw_text_path, translated_text_path,
                polished_text_path, audio_path, is_downloaded, is_translated, is_polished,
                is_audio_generated, raw_text_content, translated_text_content,
                polished_text_content, text_content_backfilled_at, downloaded_at,
                last_lock_checked_at
            )
            VALUES (
                %(story_id)s, %(source_chapter_id)s, %(chapter_number)s, %(title)s,
                %(source_url)s, %(volume)s, %(is_locked)s, %(lock_reason)s, %(raw_language)s,
                %(raw_text_path)s, %(translated_text_path)s, %(polished_text_path)s,
                %(audio_path)s, %(is_downloaded)s, %(is_translated)s, %(is_polished)s,
                %(is_audio_generated)s, %(raw_text_content)s::text, %(translated_text_content)s::text,
                %(polished_text_content)s::text,
                CASE
                    WHEN %(raw_text_content)s::text IS NOT NULL
                      OR %(translated_text_content)s::text IS NOT NULL
                      OR %(polished_text_content)s::text IS NOT NULL
                    THEN now()
                    ELSE NULL
                END,
                CASE WHEN %(is_downloaded)s THEN now() ELSE NULL END,
                now()
            )
            ON CONFLICT (story_id, chapter_number)
            DO UPDATE SET
                source_chapter_id = EXCLUDED.source_chapter_id,
                title = EXCLUDED.title,
                source_url = EXCLUDED.source_url,
                volume = EXCLUDED.volume,
                is_locked = EXCLUDED.is_locked,
                lock_reason = EXCLUDED.lock_reason,
                raw_text_path = COALESCE(EXCLUDED.raw_text_path, chapters.raw_text_path),
                translated_text_path = COALESCE(EXCLUDED.translated_text_path, chapters.translated_text_path),
                polished_text_path = COALESCE(EXCLUDED.polished_text_path, chapters.polished_text_path),
                audio_path = COALESCE(EXCLUDED.audio_path, chapters.audio_path),
                raw_text_content = COALESCE(EXCLUDED.raw_text_content, chapters.raw_text_content),
                translated_text_content = COALESCE(EXCLUDED.translated_text_content, chapters.translated_text_content),
                polished_text_content = COALESCE(EXCLUDED.polished_text_content, chapters.polished_text_content),
                text_content_backfilled_at = CASE
                    WHEN EXCLUDED.raw_text_content IS NOT NULL
                      OR EXCLUDED.translated_text_content IS NOT NULL
                      OR EXCLUDED.polished_text_content IS NOT NULL
                    THEN now()
                    ELSE chapters.text_content_backfilled_at
                END,
                is_downloaded = chapters.is_downloaded OR EXCLUDED.is_downloaded,
                is_translated = chapters.is_translated OR EXCLUDED.is_translated,
                is_polished = chapters.is_polished OR EXCLUDED.is_polished,
                is_audio_generated = chapters.is_audio_generated OR EXCLUDED.is_audio_generated,
                downloaded_at = CASE
                    WHEN chapters.is_downloaded OR EXCLUDED.is_downloaded
                    THEN COALESCE(chapters.downloaded_at, now())
                    ELSE chapters.downloaded_at
                END,
                last_lock_checked_at = now(),
                updated_at = now()
            RETURNING *
            """
        try:
            row = conn.execute(insert_sql, params).fetchone()
        except UniqueViolation:
            # Race or source_url collision on UPDATE of an existing chapter_number row.
            conn.rollback()
            row = None
            if source_url:
                row = conn.execute(
                    """
                    SELECT *
                    FROM chapters
                    WHERE story_id = %s AND source_url = %s
                    """,
                    (story_id, source_url),
                ).fetchone()
            if row is None:
                row = conn.execute(
                    """
                    SELECT *
                    FROM chapters
                    WHERE story_id = %s AND chapter_number = %s
                    """,
                    (story_id, chapter_number),
                ).fetchone()
            if row is None:
                raise
            conn.execute(
                """
                UPDATE stories
                SET total_chapters = GREATEST(total_chapters, %s),
                    updated_at = now()
                WHERE id = %s
                """,
                (int(row["chapter_number"]), story_id),
            )
            _r = dict(row)
            if _rv_result is not None:
                _r["_raw_validation"] = _rv_result
            return _r

        assert row is not None
        conn.execute(
            """
            UPDATE stories
            SET total_chapters = GREATEST(total_chapters, %s),
                updated_at = now()
            WHERE id = %s
            """,
            (chapter_number, story_id),
        )
        _r = dict(row)
        if _rv_result is not None:
            _r["_raw_validation"] = _rv_result
        return _r


def update_story_display_title(
    story_id: str,
    display_title: str,
    *,
    model: str | None = None,
) -> dict[str, Any]:
    cleaned_title = re.sub(r"\s+", " ", display_title or "").strip()
    if not cleaned_title:
        raise ValueError("display_title is empty")

    with connect() as conn:
        row = conn.execute(
            """
            UPDATE stories
            SET display_title = %s,
                title_polished_at = now(),
                title_polish_model = %s,
                updated_at = now()
            WHERE id = %s
            RETURNING *
            """,
            (cleaned_title, model, story_id),
        ).fetchone()
        if row is None:
            raise ValueError(f"Unknown story id: {story_id}")
        return dict(row)


def update_chapter_title(chapter_id: str, title: str) -> dict[str, Any]:
    cleaned_title = re.sub(r"\s+", " ", title or "").strip()
    if not cleaned_title:
        raise ValueError("chapter title is empty")

    with connect() as conn:
        row = conn.execute(
            """
            UPDATE chapters
            SET title = %s,
                updated_at = now()
            WHERE id = %s
            RETURNING *
            """,
            (cleaned_title, chapter_id),
        ).fetchone()
        if row is None:
            raise ValueError(f"Unknown chapter id: {chapter_id}")
        return dict(row)


def list_pending_locked(limit: int = 100) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT c.*, s.title AS story_title, s.source_url AS story_url, src.code AS source_code
            FROM chapters c
            JOIN stories s ON s.id = c.story_id
            JOIN sources src ON src.id = s.source_id
            WHERE c.is_locked = TRUE
            ORDER BY c.last_lock_checked_at NULLS FIRST, c.chapter_number
            LIMIT %s
            """,
            (limit,),
        ).fetchall()
        return [dict(row) for row in rows]


def list_categories(limit: int = 100, *, browse_only: bool = True) -> list[dict[str, Any]]:
    with connect() as conn:
        if browse_only:
            rows = conn.execute(
                """
                SELECT cat.*, COUNT(sc.story_id) AS story_count
                FROM categories cat
                LEFT JOIN story_categories sc ON sc.category_id = cat.id
                WHERE cat.is_excluded = FALSE
                  AND COALESCE(cat.metadata->>'kind', 'browse') = 'browse'
                GROUP BY cat.id
                ORDER BY story_count DESC, cat.name
                LIMIT %s
                """,
                (limit,),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT cat.*, COUNT(sc.story_id) AS story_count
                FROM categories cat
                LEFT JOIN story_categories sc ON sc.category_id = cat.id
                GROUP BY cat.id
                ORDER BY story_count DESC, cat.name
                LIMIT %s
                """,
                (limit,),
            ).fetchall()
        return [dict(row) for row in rows]


def enqueue_chapter_job(
    job_type: str,
    chapter_id: str | None,
    *,
    story_id: str | None = None,
    source_code: str | None = None,
    model: str | None = None,
    input_path: str | None = None,
    output_path: str | None = None,
    payload: dict[str, Any] | None = None,
    priority: int = 100,
    max_attempts: int = 3,
) -> dict[str, Any]:
    if (
        job_type in {"audio_chapter", "audio_chapter_segments"}
        and story_id
        and story_audio_hold_active(str(story_id))
    ):
        raise RuntimeError(
            f"audio_hold active for story={story_id} — refuse enqueue {job_type} "
            "(gated polish in progress; release hold before audio)"
        )
    with connect() as conn:
        row = conn.execute(
            """
            INSERT INTO story_jobs (
                job_type, chapter_id, story_id, source_code, model, input_path, output_path,
                payload, priority, max_attempts
            )
            VALUES (
                %(job_type)s, %(chapter_id)s, %(story_id)s, %(source_code)s, %(model)s,
                %(input_path)s, %(output_path)s, %(payload)s, %(priority)s, %(max_attempts)s
            )
            ON CONFLICT (job_type, chapter_id)
            DO UPDATE SET
                story_id = COALESCE(EXCLUDED.story_id, story_jobs.story_id),
                source_code = COALESCE(EXCLUDED.source_code, story_jobs.source_code),
                model = COALESCE(EXCLUDED.model, story_jobs.model),
                input_path = COALESCE(EXCLUDED.input_path, story_jobs.input_path),
                output_path = COALESCE(EXCLUDED.output_path, story_jobs.output_path),
                payload = story_jobs.payload || EXCLUDED.payload,
                priority = LEAST(story_jobs.priority, EXCLUDED.priority),
                max_attempts = GREATEST(story_jobs.max_attempts, EXCLUDED.max_attempts),
                -- Preserve only in-flight jobs. Re-enqueue after clear_audio must
                -- reopen done/cancelled/failed so stale WAV is not treated as current.
                status = CASE
                    WHEN story_jobs.status = 'running' THEN story_jobs.status
                    ELSE 'pending'
                END,
                attempts = CASE
                    WHEN story_jobs.status = 'running' THEN story_jobs.attempts
                    ELSE 0
                END,
                run_after = CASE
                    WHEN story_jobs.status = 'running' THEN story_jobs.run_after
                    ELSE now()
                END,
                locked_by = CASE
                    WHEN story_jobs.status = 'running' THEN story_jobs.locked_by
                    ELSE NULL
                END,
                locked_at = CASE
                    WHEN story_jobs.status = 'running' THEN story_jobs.locked_at
                    ELSE NULL
                END,
                last_error = CASE
                    WHEN story_jobs.status = 'running' THEN story_jobs.last_error
                    ELSE NULL
                END,
                finished_at = CASE
                    WHEN story_jobs.status = 'running' THEN story_jobs.finished_at
                    ELSE NULL
                END,
                updated_at = now()
            RETURNING *
            """,
            {
                "job_type": job_type,
                "chapter_id": chapter_id,
                "story_id": story_id,
                "source_code": source_code,
                "model": model,
                "input_path": input_path,
                "output_path": output_path,
                "payload": Jsonb(payload or {}),
                "priority": priority,
                "max_attempts": max_attempts,
            },
        ).fetchone()
        assert row is not None
        return dict(row)


_CLAIM_ORDER_SQL = {
    "fifo": "j.priority, j.created_at ASC",
    "newest_story": "j.priority, s.created_at DESC NULLS LAST, j.created_at ASC",
    "non_vi_first": (
        f"j.priority, {_NON_VI_PRIORITY_CASE} ASC, s.created_at DESC NULLS LAST, j.created_at ASC"
    ),
    # Non-VI sources first; within each rank tier (1-3, 4-6, …) prefer lower effective rank
    # (reader_rank from analytics, else crawl rank_position), then chapter order.
    "non_vi_rank_tier": (
        f"j.priority, {_NON_VI_PRIORITY_CASE} ASC, {_RANK_TIER_CASE} ASC, "
        f"{_EFFECTIVE_RANK_EXPR} ASC NULLS LAST, s.reader_score DESC NULLS LAST, "
        f"j.source_code ASC, {_CHAPTER_ORDER_CASE} ASC, j.created_at ASC"
    ),
}


def claim_story_jobs(
    job_type: str | Sequence[str],
    worker_id: str,
    limit: int = 1,
    *,
    source_codes: Sequence[str] | None = None,
    story_ids: Sequence[str] | None = None,
    claim_order: str = "fifo",
) -> list[dict[str, Any]]:
    source_codes = [code for code in (source_codes or []) if code]
    story_ids = [story_id for story_id in (story_ids or []) if story_id]
    if isinstance(job_type, str):
        job_types = [job_type]
    else:
        job_types = [str(t) for t in job_type if str(t).strip()]
    if not job_types:
        return []
    order_sql = _CLAIM_ORDER_SQL.get(claim_order, _CLAIM_ORDER_SQL["fifo"])
    with connect() as conn:
        rows = conn.execute(
            f"""
            WITH selected AS (
                SELECT j.id
                FROM story_jobs j
                LEFT JOIN stories s ON s.id = j.story_id
                LEFT JOIN chapters c ON c.id = j.chapter_id
                WHERE j.job_type = ANY(%s::text[])
                  AND j.status = 'pending'
                  AND j.run_after <= now()
                  AND j.attempts < j.max_attempts
                  AND (%s::text[] IS NULL OR j.source_code = ANY(%s::text[]))
                  AND (%s::uuid[] IS NULL OR j.story_id = ANY(%s::uuid[]))
                  AND (
                    -- Gated polish hold: block audio claim while text bulk is in progress
                    NOT (
                      j.job_type IN ('audio_chapter', 'audio_chapter_segments')
                      AND COALESCE(s.metadata->>'audio_hold', '') IN ('1', 'true', 'yes', 'on')
                    )
                  )
                ORDER BY {order_sql}
                LIMIT %s
                FOR UPDATE OF j SKIP LOCKED
            )
            UPDATE story_jobs j
            SET status = 'running',
                locked_by = %s,
                locked_at = now(),
                attempts = attempts + 1,
                updated_at = now()
            FROM selected
            WHERE j.id = selected.id
            RETURNING j.*
            """,
            (
                job_types,
                source_codes or None,
                source_codes or None,
                story_ids or None,
                story_ids or None,
                limit,
                worker_id,
            ),
        ).fetchall()
        return [dict(row) for row in rows]


def _parse_chapter_claim_job_id(job_id: str) -> tuple[str, str | None, str | None] | None:
    """Return (chapter_id, locked_by, locked_at_iso) for chapter-claim job ids."""
    jid = str(job_id)
    if jid.startswith("chapter-claim|"):
        parts = jid.split("|", 3)
        if len(parts) != 4:
            return None
        return parts[1], parts[2] or None, parts[3] or None
    if jid.startswith("chapter-claim:"):
        # Legacy id without lease — refuse to clear locks (stale-safe).
        return jid.split(":", 1)[1], None, None
    return None


def complete_story_job(job_id: str, *, result_payload: dict[str, Any] | None = None) -> dict[str, Any]:
    jid = str(job_id)
    claim = _parse_chapter_claim_job_id(jid)
    if claim is not None:
        chapter_id, locked_by, locked_at = claim
        cleared = complete_chapter_polish_claim(
            chapter_id,
            locked_by=locked_by,
            locked_at=locked_at,
        )
        return {
            "id": jid,
            "status": "done" if cleared else "ignored_stale_claim",
            "payload": result_payload or {},
            "claim_cleared": cleared,
        }
    with connect() as conn:
        row = conn.execute(
            """
            UPDATE story_jobs
            SET status = 'done',
                payload = payload || %s,
                finished_at = now(),
                locked_by = NULL,
                locked_at = NULL,
                updated_at = now()
            WHERE id = %s
            RETURNING *
            """,
            (Jsonb(result_payload or {}), job_id),
        ).fetchone()
        assert row is not None
        return dict(row)


def reset_stale_running_jobs(job_type: str, *, stale_after_minutes: int = 120) -> int:
    """Reset running jobs locked longer than stale_after_minutes back to pending (or failed if out of attempts).
    Call at worker startup to recover from container crashes."""
    with connect() as conn:
        rows = conn.execute(
            """
            UPDATE story_jobs
            SET status = CASE WHEN attempts >= max_attempts THEN 'failed' ELSE 'pending' END,
                locked_by = NULL,
                locked_at = NULL,
                run_after = now(),
                last_error = COALESCE(last_error, '') || ' [reset: stale running job]',
                updated_at = now()
            WHERE job_type = %s
              AND status = 'running'
              AND locked_at < now() - make_interval(mins => %s)
            RETURNING id
            """,
            (job_type, stale_after_minutes),
        ).fetchall()
        # Heal zombies: pending but attempts exhausted → never claimable (attempts < max filter).
        zombies = conn.execute(
            """
            UPDATE story_jobs
            SET status = 'failed',
                last_error = COALESCE(last_error, '') || ' [closed: attempts exhausted while pending]',
                updated_at = now()
            WHERE job_type = %s
              AND status = 'pending'
              AND attempts >= max_attempts
            RETURNING id
            """,
            (job_type,),
        ).fetchall()
        return len(rows) + len(zombies)


def fail_story_job(job_id: str, error: str, *, retry_delay_seconds: int = 60) -> dict[str, Any]:
    jid = str(job_id)
    claim = _parse_chapter_claim_job_id(jid)
    if claim is not None:
        chapter_id, locked_by, locked_at = claim
        cleared = fail_chapter_polish_claim(
            chapter_id,
            error,
            retry_delay_seconds=retry_delay_seconds,
            locked_by=locked_by,
            locked_at=locked_at,
        )
        return {
            "id": jid,
            "status": "pending" if cleared else "ignored_stale_claim",
            "last_error": error[:4000],
            "claim_cleared": cleared,
        }
    with connect() as conn:
        row = conn.execute(
            """
            UPDATE story_jobs
            SET status = CASE WHEN attempts >= max_attempts THEN 'failed' ELSE 'pending' END,
                last_error = %s,
                run_after = now() + make_interval(secs => %s),
                locked_by = NULL,
                locked_at = NULL,
                updated_at = now()
            WHERE id = %s
            RETURNING *
            """,
            (error[:4000], retry_delay_seconds, job_id),
        ).fetchone()
        assert row is not None
        return dict(row)


_CHAPTER_CLAIM_ORDER_SQL = {
    "fifo": "c.chapter_number ASC, c.id ASC",
    "newest_story": "s.created_at DESC NULLS LAST, c.chapter_number ASC",
    "non_vi_first": f"{_NON_VI_STORY_PRIORITY_CASE} ASC, s.created_at DESC NULLS LAST, c.chapter_number ASC",
    "non_vi_rank_tier": f"{STORY_PRIORITY_ORDER_SQL}, c.chapter_number ASC",
}


def _chapter_row_to_polish_job(row: dict[str, Any], *, max_attempts: int) -> dict[str, Any]:
    """Shape a claimed chapter row like a story_jobs polish_chapter record."""
    meta = row.get("story_metadata") or {}
    if not isinstance(meta, dict):
        meta = {}
    slug = str(meta.get("slug") or "")
    chapter_num = int(row.get("chapter_number") or 0)
    chapter_title = row.get("chapter_title") or f"chapter{chapter_num:04d}"
    raw_language = str(row.get("raw_language") or row.get("story_language") or "vi").lower()
    chapter_id = str(row["chapter_id"])
    locked_by = str(row.get("polish_locked_by") or "")
    locked_at = row.get("polish_locked_at")
    if hasattr(locked_at, "isoformat"):
        locked_at_iso = locked_at.isoformat()
    else:
        locked_at_iso = str(locked_at or "")
    # Lease token in id so stale complete/fail cannot clear a newer worker's lock.
    claim_id = f"chapter-claim|{chapter_id}|{locked_by}|{locked_at_iso}"
    return {
        "id": claim_id,
        "job_type": "polish_chapter",
        "chapter_id": chapter_id,
        "story_id": str(row["story_id"]),
        "source_code": str(row.get("source_code") or ""),
        "model": None,
        "input_path": None,
        "output_path": None,
        "payload": {
            "raw_language": raw_language,
            "story_slug": slug,
            "chapter_number": chapter_num,
            "chapter_title": chapter_title,
            "source_chapter_title": chapter_title,
            "translate_story_metadata": True,
            "source_story_title": row.get("story_original_title") or row.get("story_title") or "",
            "source_story_author": meta.get("source_author") or row.get("story_author") or "",
            "source_story_description": meta.get("source_description")
            or row.get("story_description")
            or "",
            "post_translate": "polish",
            "genre": "",
            "char_map_file": "",
            "claim_source": "chapter",
            "polish_locked_by": locked_by,
            "polish_locked_at": locked_at_iso,
        },
        "claim_source": "chapter",
        "status": "running",
        "attempts": int(row.get("polish_attempts") or 0),
        "max_attempts": max_attempts,
        "locked_by": locked_by,
        "locked_at": locked_at,
    }


def claim_unpolished_chapters(
    worker_id: str,
    limit: int = 1,
    *,
    source_codes: Sequence[str] | None = None,
    story_ids: Sequence[str] | None = None,
    claim_order: str = "non_vi_rank_tier",
    max_attempts: int = 3,
    stale_after_minutes: int = 120,
    non_vi_only: bool = False,
) -> list[dict[str, Any]]:
    """Claim downloaded-but-unpolished chapters via soft-lock columns (no story_jobs)."""
    source_codes = [code for code in (source_codes or []) if code]
    story_ids = [story_id for story_id in (story_ids or []) if story_id]
    order_sql = _CHAPTER_CLAIM_ORDER_SQL.get(claim_order, _CHAPTER_CLAIM_ORDER_SQL["non_vi_rank_tier"])
    limit = max(1, int(limit))
    max_attempts = max(1, int(max_attempts))
    stale_after_minutes = max(1, int(stale_after_minutes))

    filters = [
        "s.is_active = TRUE",
        "c.is_downloaded = TRUE",
        "c.is_polished = FALSE",
        "(c.raw_text_content IS NOT NULL OR c.raw_text_path IS NOT NULL)",
        "c.polish_attempts < %s",
        # Active locks (locked_by set) only reclaim after stale window.
        # Unlocked rows use polish_locked_at as backoff deadline (fail_chapter_polish_claim).
        """(
            (
                c.polish_locked_by IS NULL
                AND (c.polish_locked_at IS NULL OR c.polish_locked_at <= now())
            )
            OR (
                c.polish_locked_by IS NOT NULL
                AND c.polish_locked_at IS NOT NULL
                AND c.polish_locked_at < now() - make_interval(mins => %s)
            )
        )""",
    ]
    params: list[Any] = [max_attempts, stale_after_minutes]
    if story_ids:
        filters.append("c.story_id = ANY(%s::uuid[])")
        params.append(story_ids)
    elif source_codes:
        filters.append("src.code = ANY(%s::text[])")
        params.append(source_codes)
    elif non_vi_only:
        filters.append(
            f"(src.code IN ({_non_vi_sources_sql}) OR lower(COALESCE(s.language, '')) IN ({_non_vi_langs_sql}))"
        )

    where_sql = " AND ".join(filters)
    params.append(limit)
    params.append(worker_id)

    with connect() as conn:
        rows = conn.execute(
            f"""
            WITH selected AS (
                SELECT c.id
                FROM chapters c
                JOIN stories s ON s.id = c.story_id
                JOIN sources src ON src.id = s.source_id
                WHERE {where_sql}
                ORDER BY {order_sql}
                LIMIT %s
                FOR UPDATE OF c SKIP LOCKED
            ),
            updated AS (
                UPDATE chapters c
                SET polish_locked_by = %s,
                    polish_locked_at = now(),
                    polish_attempts = c.polish_attempts + 1,
                    polish_last_error = NULL,
                    updated_at = now()
                FROM selected
                WHERE c.id = selected.id
                RETURNING c.*
            )
            SELECT
                u.id AS chapter_id,
                u.story_id,
                u.chapter_number,
                u.title AS chapter_title,
                u.raw_language,
                u.raw_text_path,
                u.raw_text_content,
                u.polish_attempts,
                u.polish_locked_by,
                u.polish_locked_at,
                s.title AS story_title,
                s.original_title AS story_original_title,
                s.author AS story_author,
                s.description AS story_description,
                s.language AS story_language,
                s.category AS story_category,
                s.metadata AS story_metadata,
                src.code AS source_code
            FROM updated u
            JOIN stories s ON s.id = u.story_id
            JOIN sources src ON src.id = s.source_id
            """,
            tuple(params),
        ).fetchall()
        return [_chapter_row_to_polish_job(dict(row), max_attempts=max_attempts) for row in rows]


def complete_chapter_polish_claim(
    chapter_id: str,
    *,
    locked_by: str | None = None,
    locked_at: str | None = None,
) -> bool:
    """Clear soft-lock only if this caller still owns the lease. Returns True if cleared."""
    if not locked_by or not locked_at:
        return False
    with connect() as conn:
        row = conn.execute(
            """
            UPDATE chapters
            SET polish_locked_by = NULL,
                polish_locked_at = NULL,
                polish_last_error = NULL,
                updated_at = now()
            WHERE id = %s::uuid
              AND polish_locked_by = %s
              AND polish_locked_at = %s::timestamptz
            RETURNING id
            """,
            (chapter_id, locked_by, locked_at),
        ).fetchone()
        return row is not None


def fail_chapter_polish_claim(
    chapter_id: str,
    error: str,
    *,
    retry_delay_seconds: int = 60,
    max_attempts: int = 3,
    locked_by: str | None = None,
    locked_at: str | None = None,
) -> bool:
    """Release soft-lock for this lease only; backoff via polish_locked_at."""
    if not locked_by or not locked_at:
        return False
    with connect() as conn:
        row = conn.execute(
            """
            UPDATE chapters
            SET polish_last_error = %s,
                polish_locked_by = NULL,
                polish_locked_at = CASE
                    WHEN polish_attempts >= %s THEN NULL
                    ELSE now() + make_interval(secs => %s)
                END,
                updated_at = now()
            WHERE id = %s::uuid
              AND polish_locked_by = %s
              AND polish_locked_at = %s::timestamptz
            RETURNING id
            """,
            (error[:4000], max_attempts, retry_delay_seconds, chapter_id, locked_by, locked_at),
        ).fetchone()
        return row is not None


def reset_stale_polish_claims(*, stale_after_minutes: int = 120) -> int:
    """Clear crashed worker soft-locks on unpolished chapters."""
    with connect() as conn:
        rows = conn.execute(
            """
            UPDATE chapters
            SET polish_locked_by = NULL,
                polish_locked_at = NULL,
                polish_last_error = COALESCE(polish_last_error, '') || ' [reset: stale polish claim]',
                updated_at = now()
            WHERE is_polished = FALSE
              AND polish_locked_by IS NOT NULL
              AND polish_locked_at IS NOT NULL
              AND polish_locked_at < now() - make_interval(mins => %s)
            RETURNING id
            """,
            (stale_after_minutes,),
        ).fetchall()
        return len(rows)


class StalePolishClaimError(RuntimeError):
    """Chapter polish soft-lock lease no longer matches; refuse to write outputs."""


def update_chapter_text_outputs(
    chapter_id: str,
    *,
    translated_text_path: str | None = None,
    polished_text_path: str | None = None,
    raw_text_content: str | None = None,
    translated_text_content: str | None = None,
    polished_text_content: str | None = None,
    clear_audio: bool = False,
    quality_status: str | None = None,
    require_polish_locked_by: str | None = None,
    require_polish_locked_at: str | None = None,
) -> dict[str, Any]:
    """Update text output columns for a chapter.

    clear_audio: khi True và polished_text_content được set, xóa is_audio_generated + audio_path.
    Dùng khi re-polish (--overwrite) để audio cũ không còn được serve sau khi text thay đổi.
    quality_status: when set, updated atomically with text columns (save guard).
    require_polish_locked_*: when both set, UPDATE only if soft-lock lease still matches.
    """
    lease_sql = ""
    if require_polish_locked_by and require_polish_locked_at:
        lease_sql = """
              AND polish_locked_by = %(require_polish_locked_by)s
              AND polish_locked_at = %(require_polish_locked_at)s::timestamptz
        """
    with connect() as conn:
        row = conn.execute(
            f"""
            UPDATE chapters
            SET translated_text_path = COALESCE(%(translated_text_path)s::text, translated_text_path),
                polished_text_path = COALESCE(%(polished_text_path)s::text, polished_text_path),
                raw_text_content = COALESCE(%(raw_text_content)s::text, raw_text_content),
                translated_text_content = COALESCE(%(translated_text_content)s::text, translated_text_content),
                polished_text_content = COALESCE(%(polished_text_content)s::text, polished_text_content),
                is_translated = is_translated OR (%(translated_text_path)s::text IS NOT NULL OR %(translated_text_content)s::text IS NOT NULL),
                is_polished = is_polished OR (%(polished_text_path)s::text IS NOT NULL OR %(polished_text_content)s::text IS NOT NULL),
                is_audio_generated = CASE
                    WHEN %(clear_audio)s THEN FALSE
                    ELSE is_audio_generated
                END,
                audio_path = CASE
                    WHEN %(clear_audio)s THEN NULL
                    ELSE audio_path
                END,
                translated_at = CASE
                    WHEN %(translated_text_path)s::text IS NOT NULL OR %(translated_text_content)s::text IS NOT NULL THEN now()
                    ELSE translated_at
                END,
                polished_at = CASE
                    WHEN %(polished_text_path)s::text IS NOT NULL OR %(polished_text_content)s::text IS NOT NULL THEN now()
                    ELSE polished_at
                END,
                text_content_backfilled_at = CASE
                    WHEN %(raw_text_content)s::text IS NOT NULL
                      OR %(translated_text_content)s::text IS NOT NULL
                      OR %(polished_text_content)s::text IS NOT NULL
                    THEN now()
                    ELSE text_content_backfilled_at
                END,
                quality_status = COALESCE(%(quality_status)s::text, quality_status),
                updated_at = now()
            WHERE id = %(chapter_id)s
            {lease_sql}
            RETURNING *
            """,
            {
                "chapter_id": chapter_id,
                "translated_text_path": translated_text_path,
                "polished_text_path": polished_text_path,
                "raw_text_content": raw_text_content,
                "translated_text_content": translated_text_content,
                "polished_text_content": polished_text_content,
                "clear_audio": clear_audio,
                "quality_status": quality_status,
                "require_polish_locked_by": require_polish_locked_by,
                "require_polish_locked_at": require_polish_locked_at,
            },
        ).fetchone()
        if row is None:
            if require_polish_locked_by and require_polish_locked_at:
                raise StalePolishClaimError(
                    f"stale polish claim for chapter={chapter_id} "
                    f"locked_by={require_polish_locked_by}"
                )
            raise AssertionError(f"chapter not found: {chapter_id}")
        if clear_audio:
            # Invalidate audio for remade text — do NOT schedule work (Codex):
            # pending would let workers claim stale/new text races and block gated resume.
            conn.execute(
                """
                UPDATE story_jobs
                SET status = 'cancelled',
                    locked_by = NULL,
                    locked_at = NULL,
                    last_error = COALESCE(last_error, '') || ' [cleared_on_text_save]',
                    finished_at = NULL,
                    updated_at = now()
                WHERE chapter_id = %(chapter_id)s::uuid
                  AND job_type IN ('audio_chapter', 'audio_chapter_segments')
                  AND status IN ('pending', 'done', 'failed', 'cancelled')
                """,
                {"chapter_id": chapter_id},
            )
        return dict(row)


def update_chapter_polished_if_unchanged(
    chapter_id: str,
    *,
    expected_polished_text: str,
    polished_text_content: str,
    clear_audio: bool = True,
) -> dict[str, Any] | None:
    """Atomically update polished text only if DB content still equals ``expected_polished_text``.

    Returns the updated row, or None if content changed (stale / concurrent write).
    Does not clear audio when no row matches.
    """
    with connect() as conn:
        row = conn.execute(
            """
            UPDATE chapters
            SET polished_text_content = %(polished_text_content)s::text,
                is_polished = TRUE,
                is_audio_generated = CASE WHEN %(clear_audio)s THEN FALSE ELSE is_audio_generated END,
                audio_path = CASE WHEN %(clear_audio)s THEN NULL ELSE audio_path END,
                polished_at = now(),
                text_content_backfilled_at = now(),
                updated_at = now()
            WHERE id = %(chapter_id)s
              AND coalesce(polished_text_content, '') = %(expected_polished_text)s::text
            RETURNING *
            """,
            {
                "chapter_id": chapter_id,
                "expected_polished_text": expected_polished_text or "",
                "polished_text_content": polished_text_content,
                "clear_audio": bool(clear_audio),
            },
        ).fetchone()
        return dict(row) if row is not None else None


def update_chapter_polished_by_raw_path(
    raw_text_paths: list[str],
    *,
    polished_text_path: str,
    polished_text_content: str | None = None,
) -> dict[str, Any] | None:
    if not raw_text_paths:
        return None
    with connect() as conn:
        row = conn.execute(
            """
            UPDATE chapters
            SET polished_text_path = %s,
                polished_text_content = COALESCE(%s::text, polished_text_content),
                is_polished = TRUE,
                polished_at = now(),
                text_content_backfilled_at = CASE WHEN %s::text IS NOT NULL THEN now() ELSE text_content_backfilled_at END,
                updated_at = now()
            WHERE raw_text_path = ANY(%s)
            RETURNING *
            """,
            (polished_text_path, polished_text_content, polished_text_content, raw_text_paths),
        ).fetchone()
        return dict(row) if row is not None else None


def list_story_jobs(status: str = "pending", limit: int = 50) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT j.*, c.chapter_number, c.title AS chapter_title, s.title AS story_title
            FROM story_jobs j
            LEFT JOIN chapters c ON c.id = j.chapter_id
            LEFT JOIN stories s ON s.id = j.story_id
            WHERE j.status = %s
            ORDER BY j.priority, j.created_at
            LIMIT %s
            """,
            (status, limit),
        ).fetchall()
        return [dict(row) for row in rows]


def update_pending_translate_jobs_post_translate(
    *,
    story_id: str | None = None,
    source_codes: list[str] | None = None,
    post_translate: str = "copy",
    dry_run: bool = True,
) -> int:
    params: list[Any] = [post_translate]
    where = [
        "j.job_type = 'polish_chapter'",
        "j.status IN ('pending', 'failed')",
        "COALESCE(j.payload->>'raw_language', '') <> ''",
        "lower(j.payload->>'raw_language') <> 'vi'",
    ]
    if story_id:
        where.append("j.story_id = %s")
        params.append(story_id)
    if source_codes:
        where.append("j.source_code = ANY(%s)")
        params.append(source_codes)
    where_sql = " AND ".join(where)
    with connect() as conn:
        if dry_run:
            row = conn.execute(
                f"""
                SELECT COUNT(*)::int AS count
                FROM story_jobs j
                WHERE {where_sql}
                  AND COALESCE(j.payload->>'post_translate', 'polish') <> %s
                """,
                [*params[1:], post_translate],
            ).fetchone()
            assert row is not None
            return int(row["count"] or 0)
        row = conn.execute(
            f"""
            UPDATE story_jobs j
            SET payload = payload || jsonb_build_object('post_translate', %s),
                status = CASE WHEN status = 'failed' THEN 'pending' ELSE status END,
                run_after = now(),
                updated_at = now()
            WHERE {where_sql}
              AND COALESCE(j.payload->>'post_translate', 'polish') <> %s
            RETURNING j.id
            """,
            [*params, post_translate],
        ).fetchall()
        return len(row)


def list_audio_pending(limit: int = 100) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT c.*, s.title AS story_title, src.code AS source_code
            FROM chapters c
            JOIN stories s ON s.id = c.story_id
            JOIN sources src ON src.id = s.source_id
            WHERE c.is_downloaded = TRUE
              AND c.is_polished = TRUE
              AND c.polished_text_path IS NOT NULL
              AND c.is_audio_generated = FALSE
            ORDER BY s.title, c.chapter_number
            LIMIT %s
            """,
            (limit,),
        ).fetchall()
        return [dict(row) for row in rows]


def get_chapter_raw_content(chapter_id: str) -> str | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT raw_text_content FROM chapters WHERE id = %s",
            (chapter_id,),
        ).fetchone()
        return row["raw_text_content"] if row else None


def get_chapter_translated_content(chapter_id: str) -> str | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT translated_text_content FROM chapters WHERE id = %s",
            (chapter_id,),
        ).fetchone()
        return row["translated_text_content"] if row else None


def get_chapter_polished_content(chapter_id: str) -> str | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT polished_text_content FROM chapters WHERE id = %s",
            (chapter_id,),
        ).fetchone()
        return row["polished_text_content"] if row else None


def list_polished_chapters_for_audio(
    *,
    story_id: str | None = None,
    story_url: str | None = None,
    story_slug: str | None = None,
    story_title: str | None = None,
    source_codes: list[str] | None = None,
    chapter_number: int | None = None,
    from_chapter: int | None = None,
    to_chapter: int | None = None,
    include_existing_audio: bool = False,
    limit: int = 100,
) -> list[dict[str, Any]]:
    query = """
        SELECT c.*, s.title AS story_title, s.source_url AS story_url, s.metadata AS story_metadata,
               src.code AS source_code
        FROM chapters c
        JOIN stories s ON s.id = c.story_id
        JOIN sources src ON src.id = s.source_id
        WHERE c.is_polished = TRUE
          AND (c.polished_text_path IS NOT NULL OR c.polished_text_content IS NOT NULL)
    """
    params: list[Any] = []
    if not include_existing_audio:
        query += " AND c.is_audio_generated = FALSE"
    if story_id:
        query += " AND s.id = %s"
        params.append(story_id)
    if story_url:
        query += " AND s.source_url = %s"
        params.append(story_url)
    if story_slug:
        query += " AND (s.metadata->>'slug' = %s OR s.source_url ILIKE %s OR c.polished_text_path ILIKE %s)"
        params.extend([story_slug, f"%{story_slug}%", f"%/{story_slug}/%"])
    if story_title:
        query += " AND s.title ILIKE %s"
        params.append(f"%{story_title}%")
    if source_codes:
        query += " AND src.code = ANY(%s)"
        params.append(source_codes)
    if chapter_number is not None:
        query += " AND c.chapter_number = %s"
        params.append(chapter_number)
    if from_chapter is not None:
        query += " AND c.chapter_number >= %s"
        params.append(from_chapter)
    if to_chapter is not None:
        query += " AND c.chapter_number <= %s"
        params.append(to_chapter)
    query += " ORDER BY s.title, c.chapter_number"
    if limit > 0:
        query += " LIMIT %s"
        params.append(limit)

    with connect() as conn:
        rows = conn.execute(query, params).fetchall()
        return [dict(row) for row in rows]


def list_active_stories(
    *,
    source_codes: list[str] | None = None,
    only_incomplete: bool = False,
    min_catalog_check_hours: int = 0,
    limit: int = 0,
    ignore_alternate_backoff: bool = True,
    prefer_vi: bool = False,
) -> list[dict[str, Any]]:
    order_sql = story_priority_order_sql(prefer_vi=prefer_vi)
    query = """
        SELECT s.*, src.code AS source_code, src.base_url AS source_base_url
        FROM stories s
        JOIN sources src ON src.id = s.source_id
        WHERE s.is_active = TRUE
    """
    params: list[Any] = []
    if source_codes:
        query += " AND src.code = ANY(%s)"
        params.append(source_codes)
    if only_incomplete:
        query += f" AND {_HAS_CHAPTERS_TO_FETCH_SQL}"
    if min_catalog_check_hours > 0:
        query += " AND (s.last_catalog_checked_at IS NULL OR s.last_catalog_checked_at <= now() - make_interval(hours => %s))"
        params.append(min_catalog_check_hours)
    if not ignore_alternate_backoff:
        query += """
          AND (
                s.metadata->>'alternate_skip_until' IS NULL
                OR (s.metadata->>'alternate_skip_until')::timestamptz <= now()
          )
        """
    query += f" ORDER BY {order_sql}"
    if limit > 0:
        query += " LIMIT %s"
        params.append(limit)

    with connect() as conn:
        rows = conn.execute(query, params).fetchall()
        return [dict(row) for row in rows]


def list_stories_needing_alternate_source(
    *,
    source_codes: list[str] | None = None,
    only_incomplete: bool = True,
    limit: int = 20,
    ignore_backoff: bool = False,
) -> list[dict[str, Any]]:
    query = """
        SELECT s.*, src.code AS source_code, src.base_url AS source_base_url
        FROM stories s
        JOIN sources src ON src.id = s.source_id
        WHERE s.is_active = TRUE
          AND (
                s.metadata->>'needs_alternate_source' = 'true'
                OR s.metadata->>'source_host_unavailable' = 'true'
          )
    """
    params: list[Any] = []
    if source_codes:
        query += " AND src.code = ANY(%s)"
        params.append(source_codes)
    if only_incomplete:
        query += " AND s.is_completed = FALSE"
    if not ignore_backoff:
        query += """
          AND (
                s.metadata->>'alternate_skip_until' IS NULL
                OR (s.metadata->>'alternate_skip_until')::timestamptz <= now()
          )
        """
    query += f"""
        ORDER BY
            (s.metadata->>'needs_alternate_source')::boolean DESC NULLS LAST,
            (s.metadata->>'source_host_unavailable_at')::timestamptz NULLS LAST,
            {STORY_PRIORITY_ORDER_SQL}
    """
    if limit > 0:
        query += " LIMIT %s"
        params.append(limit)

    with connect() as conn:
        rows = conn.execute(query, params).fetchall()
        return [dict(row) for row in rows]


# "Completed" is what the source says. A finished story still needs crawling while
# some of its chapters are neither stored nor known to be locked. Weekly: a source
# that skips numbers or lost chapters never gets complete.
_HAS_CHAPTERS_TO_FETCH_SQL = """(
    s.is_completed = FALSE
    OR (
        (s.last_catalog_checked_at IS NULL OR s.last_catalog_checked_at <= now() - interval '7 days')
        AND s.total_chapters > (
            SELECT count(*) FROM chapters c
            WHERE c.story_id = s.id
              AND (c.is_locked OR (c.is_downloaded AND c.raw_text_content <> ''))
        )
    )
)"""


def claim_active_stories(
    *,
    worker_id: str,
    source_codes: list[str] | None = None,
    only_incomplete: bool = False,
    min_catalog_check_hours: int = 0,
    limit: int = 1,
    claim_ttl_minutes: int = 240,
    finished_cooldown_minutes: int = 240,
    host_unavailable_reprobe_hours: int = 12,
    prefer_vi: bool = False,
) -> list[dict[str, Any]]:
    source_codes = [code for code in (source_codes or []) if code]
    limit = max(1, int(limit or 1))
    claim_ttl_minutes = max(1, int(claim_ttl_minutes or 1))
    finished_cooldown_minutes = max(0, int(finished_cooldown_minutes or 0))
    # 0 = never exclude by source_host_unavailable (always eligible to reclaim).
    host_unavailable_reprobe_hours = max(0, int(host_unavailable_reprobe_hours or 0))
    order_sql = story_priority_order_sql(prefer_vi=prefer_vi)
    query = f"""
        WITH selected AS (
            SELECT s.id
            FROM stories s
            JOIN sources src ON src.id = s.source_id
            WHERE s.is_active = TRUE
              AND (%s::text[] IS NULL OR src.code = ANY(%s::text[]))
              AND (%s = FALSE OR {_HAS_CHAPTERS_TO_FETCH_SQL})
              AND (
                    %s = 0
                    OR s.last_catalog_checked_at IS NULL
                    OR s.last_catalog_checked_at <= now() - make_interval(hours => %s)
              )
              AND (
                    s.metadata->>'crawl_claimed_until' IS NULL
                    OR (s.metadata->>'crawl_claimed_until')::timestamptz <= now()
              )
              AND (
                    %s = 0
                    OR s.metadata->>'last_crawl_finished_at' IS NULL
                    OR (s.metadata->>'last_crawl_finished_at')::timestamptz <= now() - make_interval(mins => %s)
              )
              AND (
                    %s = 0
                    OR s.metadata->>'source_host_unavailable' IS NULL
                    OR s.metadata->>'source_host_unavailable' = 'false'
                    OR s.metadata->>'source_host_unavailable_at' IS NULL
                    OR (s.metadata->>'source_host_unavailable_at')::timestamptz
                        <= now() - make_interval(hours => %s)
              )
              AND (
                    s.metadata->>'next_catalog_check_at' IS NULL
                    OR (s.metadata->>'next_catalog_check_at')::timestamptz <= now()
              )
    """
    query += f"""
            ORDER BY {order_sql}
            LIMIT %s
            FOR UPDATE SKIP LOCKED
        )
    """
    query += """
        UPDATE stories s
        SET metadata = COALESCE(s.metadata, '{}'::jsonb) || jsonb_build_object(
                'crawl_claimed_by', %s::text,
                'crawl_claimed_at', now(),
                'crawl_claimed_until', now() + make_interval(mins => %s)
            ),
            updated_at = now()
        FROM selected
        WHERE s.id = selected.id
        RETURNING s.*, (
            SELECT code FROM sources WHERE id = s.source_id
        ) AS source_code, (
            SELECT base_url FROM sources WHERE id = s.source_id
        ) AS source_base_url
    """
    params = (
        source_codes or None,
        source_codes or None,
        only_incomplete,
        min_catalog_check_hours,
        min_catalog_check_hours,
        finished_cooldown_minutes,
        finished_cooldown_minutes,
        host_unavailable_reprobe_hours,
        host_unavailable_reprobe_hours,
        limit,
        worker_id,
        claim_ttl_minutes,
    )
    with connect() as conn:
        rows = conn.execute(query, params).fetchall()
        return [dict(row) for row in rows]


def classify_crawl_failure(error: str | None) -> str:
    """Classify crawl failure as permanent | transient | unknown."""
    text = (error or "").lower()
    if not text:
        return "unknown"
    permanent_markers = (
        " 404",
        "404 ",
        "404:",
        "not found for url",
        "404 client error",
        "resolves to search",
        "not a story page",
    )
    # A missing catalog page or chapter says nothing about the story itself.
    about_story = not re.search(r"https?://\S+(?:/(?:trang|chuong|chapter)[-/]|[?&]page=)\d", text)
    if about_story and any(marker in text for marker in permanent_markers):
        return "permanent"
    transient_markers = (
        "502",
        "503",
        "504",
        "service unavailable",
        "connection reset",
        "connection aborted",
        "temporary failure",
        "timed out",
        "timeout",
        "name resolution",
        "failed to resolve",
    )
    if any(marker in text for marker in transient_markers):
        return "transient"
    return "unknown"


def crawl_fail_backoff_hours(
    streak: int,
    *,
    base_hours: int = 2,
    max_hours: int = 48,
) -> int:
    """Exponential backoff hours: base * 2^(streak-1), capped."""
    streak = max(1, int(streak or 1))
    base_hours = max(1, int(base_hours or 1))
    max_hours = max(base_hours, int(max_hours or base_hours))
    return min(max_hours, base_hours * (2 ** (streak - 1)))


def release_story_claim(
    story_id: str,
    *,
    worker_id: str,
    status: str,
    new_chapters: int = 0,
    empty_backoff_hours: int = 12,
    fresh_backoff_hours: int = 1,
    error: str | None = None,
    failed_backoff_hours: int = 2,
    failed_backoff_max_hours: int = 48,
    deactivate_on_permanent_fail: bool = True,
) -> dict[str, Any] | None:
    # On successful primary crawl, drop host-outage flags so alternate queue
    # and claim exclusion do not stick after recovery.
    clear_host_flags = status == "ok"
    new_chapters = max(0, int(new_chapters or 0))
    empty_backoff_hours = max(0, int(empty_backoff_hours or 0))
    fresh_backoff_hours = max(0, int(fresh_backoff_hours or 0))
    failed_backoff_hours = max(1, int(failed_backoff_hours or 1))
    failed_backoff_max_hours = max(failed_backoff_hours, int(failed_backoff_max_hours or failed_backoff_hours))
    now = datetime.now(timezone.utc)
    next_meta: dict[str, Any] = {
        "last_crawl_worker": worker_id,
        "last_crawl_status": status,
        "last_crawl_finished_at": now.isoformat(),
        "last_crawl_new_chapters": new_chapters,
    }
    err = (error or "").strip()
    if err:
        next_meta["last_crawl_error"] = err[:800]

    drop_keys = ["crawl_claimed_by", "crawl_claimed_at", "crawl_claimed_until"]
    if clear_host_flags:
        drop_keys.extend(
            ["source_host_unavailable", "source_host_unavailable_at", "needs_alternate_source"]
        )
    if status == "ok":
        drop_keys.extend(["last_crawl_error", "crawl_fail_streak", "crawl_fail_class"])

    deactivate = False
    with connect() as conn:
        current = conn.execute(
            """
            SELECT metadata
            FROM stories
            WHERE id = %s
              AND metadata->>'crawl_claimed_by' = %s::text
            """,
            (story_id, worker_id),
        ).fetchone()
        if current is None:
            return None
        prev_meta = dict(current.get("metadata") or {})

        if status == "ok" and new_chapters <= 0 and empty_backoff_hours > 0:
            next_meta["next_catalog_check_at"] = (
                now + timedelta(hours=empty_backoff_hours)
            ).isoformat()
        elif status == "ok" and new_chapters > 0 and fresh_backoff_hours > 0:
            next_meta["next_catalog_check_at"] = (
                now + timedelta(hours=fresh_backoff_hours)
            ).isoformat()
        elif status == "failed":
            streak = int(prev_meta.get("crawl_fail_streak") or 0) + 1
            fail_class = classify_crawl_failure(err)
            next_meta["crawl_fail_streak"] = streak
            next_meta["crawl_fail_class"] = fail_class
            if fail_class == "permanent" and deactivate_on_permanent_fail:
                deactivate = True
                next_meta["deactivated_reason"] = "permanent_crawl_fail"
                next_meta["deactivated_at"] = now.isoformat()
                backoff_h = max(failed_backoff_max_hours, 168)
            else:
                backoff_h = crawl_fail_backoff_hours(
                    streak,
                    base_hours=failed_backoff_hours,
                    max_hours=failed_backoff_max_hours,
                )
            next_meta["next_catalog_check_at"] = (now + timedelta(hours=backoff_h)).isoformat()

        row = conn.execute(
            """
            UPDATE stories
            SET metadata = (COALESCE(metadata, '{}'::jsonb) - %s::text[])
                    || %s::jsonb,
                is_active = CASE WHEN %s THEN FALSE ELSE is_active END,
                updated_at = now()
            WHERE id = %s
              AND metadata->>'crawl_claimed_by' = %s::text
            RETURNING *
            """,
            (drop_keys, Jsonb(next_meta), deactivate, story_id, worker_id),
        ).fetchone()
        return dict(row) if row is not None else None


def list_story_claims(limit: int = 100) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT
                s.id,
                src.code AS source_code,
                s.title,
                s.source_url,
                s.metadata->>'crawl_claimed_by' AS crawl_claimed_by,
                s.metadata->>'crawl_claimed_at' AS crawl_claimed_at,
                s.metadata->>'crawl_claimed_until' AS crawl_claimed_until
            FROM stories s
            JOIN sources src ON src.id = s.source_id
            WHERE s.metadata->>'crawl_claimed_until' IS NOT NULL
              AND (s.metadata->>'crawl_claimed_until')::timestamptz > now()
            ORDER BY (s.metadata->>'crawl_claimed_at')::timestamptz DESC
            LIMIT %s
            """,
            (limit,),
        ).fetchall()
        return [dict(row) for row in rows]


def clear_story_claims(*, worker_id: str | None = None) -> int:
    where = "metadata->>'crawl_claimed_until' IS NOT NULL"
    params: list[Any] = []
    if worker_id:
        where += " AND metadata->>'crawl_claimed_by' = %s"
        params.append(worker_id)
    with connect() as conn:
        rows = conn.execute(
            f"""
            UPDATE stories
            SET metadata = COALESCE(metadata, '{{}}'::jsonb)
                    - 'crawl_claimed_by'
                    - 'crawl_claimed_at'
                    - 'crawl_claimed_until',
                updated_at = now()
            WHERE {where}
            RETURNING id
            """,
            params,
        ).fetchall()
        return len(rows)


def update_chapter_audio_output(chapter_id: str, *, audio_path: str) -> dict[str, Any]:
    with connect() as conn:
        row = conn.execute(
            """
            UPDATE chapters
            SET audio_path = %s,
                is_audio_generated = TRUE,
                audio_generated_at = now(),
                updated_at = now()
            WHERE id = %s
            RETURNING *
            """,
            (audio_path, chapter_id),
        ).fetchone()
        assert row is not None
        return dict(row)


def update_chapter_audio_by_polished_path(
    polished_text_paths: list[str],
    *,
    audio_path: str,
) -> dict[str, Any] | None:
    if not polished_text_paths:
        return None
    with connect() as conn:
        row = conn.execute(
            """
            UPDATE chapters
            SET audio_path = %s,
                is_audio_generated = TRUE,
                audio_generated_at = now(),
                updated_at = now()
            WHERE polished_text_path = ANY(%s)
            RETURNING *
            """,
            (audio_path, polished_text_paths),
        ).fetchone()
        return dict(row) if row is not None else None


def list_pending_chapter_audio_segments(chapter_id: str, *, voice_key: str = "xianxia_story_male") -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT *
            FROM chapter_audio_segments
            WHERE chapter_id = %s
              AND voice_key = %s
              AND status IN ('pending', 'failed')
            ORDER BY segment_index ASC
            """,
            (chapter_id, voice_key),
        ).fetchall()
        return [dict(row) for row in rows]


def migrate_pending_audio_segments_voice_key(
    chapter_id: str,
    *,
    from_voice_key: str,
    to_voice_key: str,
) -> dict[str, int]:
    """Move pending/failed segment rows from legacy voice_key → canonical key.

    Ready rows under from_voice_key are left untouched (different speaker audio).
    Migrated rows are always pending with cleared audio_path so they re-synthesize
    under the new identity. Returns {"moved": N, "skipped_ready": N}.
    """
    if from_voice_key == to_voice_key:
        return {"moved": 0, "skipped_ready": 0}

    with connect() as conn:
        ready_n = conn.execute(
            """
            SELECT COUNT(*) AS n
            FROM chapter_audio_segments
            WHERE chapter_id = %s AND voice_key = %s AND status = 'ready'
            """,
            (chapter_id, from_voice_key),
        ).fetchone()
        skipped_ready = int(ready_n["n"]) if ready_n else 0

        rows = conn.execute(
            """
            SELECT *
            FROM chapter_audio_segments
            WHERE chapter_id = %s
              AND voice_key = %s
              AND status IN ('pending', 'failed', 'running')
            ORDER BY segment_index ASC
            """,
            (chapter_id, from_voice_key),
        ).fetchall()

        moved = 0
        for row in rows:
            conn.execute(
                """
                INSERT INTO chapter_audio_segments
                    (chapter_id, story_id, segment_index, text_hash, text_content, voice_key, status)
                VALUES (%s, %s, %s, %s, %s, %s, 'pending')
                ON CONFLICT (chapter_id, voice_key, segment_index) DO UPDATE SET
                    text_hash        = EXCLUDED.text_hash,
                    text_content     = EXCLUDED.text_content,
                    status           = 'pending',
                    audio_path       = NULL,
                    duration_seconds = NULL,
                    error            = NULL,
                    updated_at       = now()
                """,
                (
                    row["chapter_id"],
                    row["story_id"],
                    row["segment_index"],
                    row["text_hash"],
                    row["text_content"],
                    to_voice_key,
                ),
            )
            conn.execute(
                "DELETE FROM chapter_audio_segments WHERE id = %s",
                (row["id"],),
            )
            moved += 1

        return {"moved": moved, "skipped_ready": skipped_ready}


def merge_story_job_payload(job_id: str, patch: dict[str, Any]) -> dict[str, Any]:
    """Shallow-merge JSON patch into story_jobs.payload."""
    with connect() as conn:
        row = conn.execute(
            """
            UPDATE story_jobs
            SET payload = COALESCE(payload, '{}'::jsonb) || %s,
                updated_at = now()
            WHERE id = %s
            RETURNING *
            """,
            (Jsonb(patch), job_id),
        ).fetchone()
        assert row is not None
        return dict(row)


def list_all_chapter_audio_segments(chapter_id: str, *, voice_key: str = "xianxia_story_male") -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT segment_index, status, audio_path
            FROM chapter_audio_segments
            WHERE chapter_id = %s
              AND voice_key = %s
            ORDER BY segment_index ASC
            """,
            (chapter_id, voice_key),
        ).fetchall()
        return [dict(row) for row in rows]


def reset_stale_running_chapter_audio_segments(*, stale_after_minutes: int = 120) -> int:
    """Reset running segments older than stale_after_minutes back to pending.
    Call at worker startup to recover from crashes that left segments in running state."""
    with connect() as conn:
        rows = conn.execute(
            """
            UPDATE chapter_audio_segments
            SET status = 'pending',
                updated_at = now()
            WHERE status = 'running'
              AND updated_at < now() - make_interval(mins => %s)
            RETURNING id
            """,
            (stale_after_minutes,),
        ).fetchall()
        return len(rows)


def mark_chapter_audio_segment_running(segment_id: str) -> dict[str, Any] | None:
    """Mark a segment as running. Returns None if the segment is no longer pending/failed
    (e.g., already claimed by another process or invalidated by re-enqueue)."""
    with connect() as conn:
        row = conn.execute(
            """
            UPDATE chapter_audio_segments
            SET status = 'running',
                error = NULL,
                updated_at = now()
            WHERE id = %s
              AND status IN ('pending', 'failed')
            RETURNING *
            """,
            (segment_id,),
        ).fetchone()
        return dict(row) if row is not None else None


def complete_chapter_audio_segment(
    segment_id: str,
    *,
    audio_path: str,
    duration_seconds: float,
    claimed_text_hash: str | None = None,
) -> dict[str, Any] | None:
    """Mark a segment ready.

    claimed_text_hash: hash của text_content khi worker bắt đầu xử lý segment.
    Nếu được truyền, UPDATE chỉ thành công khi DB row vẫn còn hash đó — nếu
    chapter được re-polish trong lúc worker đang chạy, hash sẽ khác và UPDATE
    trả về 0 rows (returns None). Caller nên log và skip stitch trong trường hợp đó.
    """
    with connect() as conn:
        if claimed_text_hash is not None:
            row = conn.execute(
                """
                UPDATE chapter_audio_segments
                SET status = 'ready',
                    audio_path = %s,
                    duration_seconds = %s,
                    error = NULL,
                    updated_at = now()
                WHERE id = %s
                  AND text_hash = %s
                RETURNING *
                """,
                (audio_path, duration_seconds, segment_id, claimed_text_hash),
            ).fetchone()
        else:
            row = conn.execute(
                """
                UPDATE chapter_audio_segments
                SET status = 'ready',
                    audio_path = %s,
                    duration_seconds = %s,
                    error = NULL,
                    updated_at = now()
                WHERE id = %s
                RETURNING *
                """,
                (audio_path, duration_seconds, segment_id),
            ).fetchone()
        return dict(row) if row is not None else None


def fail_chapter_audio_segment(segment_id: str, error: str) -> dict[str, Any]:
    with connect() as conn:
        row = conn.execute(
            """
            UPDATE chapter_audio_segments
            SET status = 'failed',
                error = %s,
                updated_at = now()
            WHERE id = %s
            RETURNING *
            """,
            (error[:4000], segment_id),
        ).fetchone()
        assert row is not None
        return dict(row)


def enqueue_audio_segments_for_chapter(
    chapter_id: str,
    story_id: str,
    segments: list[str],
    *,
    voice_key: str = "xianxia_story_male",
    source_code: str | None = None,
    max_attempts: int = 3,
) -> dict[str, Any]:
    """INSERT pre-split TTS segments vào chapter_audio_segments và tạo audio_chapter_segments job.

    Idempotent:
    - Segment có cùng text_hash → giữ nguyên status/audio (không reset)
    - Segment có text_hash khác (re-polish) → reset về pending, xóa audio_path/duration/error
    - Segments có index >= len(segments) (old chapter có nhiều segment hơn) → xóa nếu không running
    - Job: nếu có segment mới hoặc bị reset → force job về pending (trừ khi đang running)
      Điều này đảm bảo re-polish sau job done vẫn được worker pick up.

    Returns {"total": int, "inserted": int, "reset": int, "unchanged": int, "job": dict}
    """
    import hashlib

    if not segments:
        raise ValueError("segments list is empty — nothing to enqueue")

    with connect() as conn:
        # Xóa segments thừa từ lần enqueue cũ (chỉ xóa nếu không đang chạy).
        # deleted_count > 0 nghĩa là chapter bị rút ngắn → phải re-stitch audio.
        deleted_result = conn.execute(
            """
            DELETE FROM chapter_audio_segments
            WHERE chapter_id = %s AND voice_key = %s
              AND segment_index >= %s AND status != 'running'
            """,
            (chapter_id, voice_key, len(segments)),
        )
        deleted_count = deleted_result.rowcount

        inserted = reset = unchanged = 0
        for idx, text in enumerate(segments):
            text_hash = hashlib.sha256(text.encode()).hexdigest()[:16]
            # (xmax = 0) → INSERT mới; xmax != 0 → row đã tồn tại (UPDATE)
            # status 'pending' sau UPDATE → đã bị reset do text_hash thay đổi
            row = conn.execute(
                """
                INSERT INTO chapter_audio_segments
                    (chapter_id, story_id, segment_index, text_hash, text_content, voice_key, status)
                VALUES (%s, %s, %s, %s, %s, %s, 'pending')
                ON CONFLICT (chapter_id, voice_key, segment_index) DO UPDATE SET
                    text_hash        = EXCLUDED.text_hash,
                    text_content     = EXCLUDED.text_content,
                    status           = CASE
                                         WHEN chapter_audio_segments.text_hash != EXCLUDED.text_hash
                                           OR chapter_audio_segments.status = 'failed'
                                         THEN 'pending'
                                         ELSE chapter_audio_segments.status
                                       END,
                    audio_path       = CASE
                                         WHEN chapter_audio_segments.text_hash != EXCLUDED.text_hash
                                         THEN NULL
                                         ELSE chapter_audio_segments.audio_path
                                       END,
                    duration_seconds = CASE
                                         WHEN chapter_audio_segments.text_hash != EXCLUDED.text_hash
                                         THEN NULL
                                         ELSE chapter_audio_segments.duration_seconds
                                       END,
                    error            = CASE
                                         WHEN chapter_audio_segments.text_hash != EXCLUDED.text_hash
                                           OR chapter_audio_segments.status = 'failed'
                                         THEN NULL
                                         ELSE chapter_audio_segments.error
                                       END,
                    updated_at       = now()
                RETURNING
                    (xmax = 0)                            AS was_inserted,
                    (xmax != 0 AND status = 'pending')    AS was_reset
                """,
                (chapter_id, story_id, idx, text_hash, text, voice_key),
            ).fetchone()
            assert row is not None
            if row["was_inserted"]:
                inserted += 1
            elif row["was_reset"]:
                reset += 1
            else:
                unchanged += 1

        # Job upsert — trong cùng transaction với segment upserts.
        # Nếu có segment mới, bị reset, hoặc bị xóa (chapter rút ngắn): force job về pending (trừ running).
        # deleted_count > 0 cần force-pending để worker re-stitch audio với set segment mới.
        # Nếu tất cả unchanged và không có deletion: đảm bảo job tồn tại nhưng không downgrade done → pending.
        has_pending_work = (inserted + reset + deleted_count) > 0
        payload_json = Jsonb({"voice_key": voice_key, "segment_count": len(segments)})
        if has_pending_work:
            job_row = conn.execute(
                """
                INSERT INTO story_jobs (
                    job_type, chapter_id, story_id, source_code, payload, max_attempts
                )
                VALUES ('audio_chapter_segments', %s, %s, %s, %s, %s)
                ON CONFLICT (job_type, chapter_id) DO UPDATE SET
                    story_id     = COALESCE(EXCLUDED.story_id, story_jobs.story_id),
                    source_code  = COALESCE(EXCLUDED.source_code, story_jobs.source_code),
                    payload      = story_jobs.payload || EXCLUDED.payload,
                    max_attempts = GREATEST(story_jobs.max_attempts, EXCLUDED.max_attempts),
                    status       = CASE
                                     WHEN story_jobs.status = 'running' THEN 'running'
                                     ELSE 'pending'
                                   END,
                    run_after    = CASE
                                     WHEN story_jobs.status = 'running' THEN story_jobs.run_after
                                     ELSE now()
                                   END,
                    attempts     = CASE
                                     WHEN story_jobs.status = 'running' THEN story_jobs.attempts
                                     ELSE 0
                                   END,
                    updated_at   = now()
                RETURNING *
                """,
                (chapter_id, story_id, source_code, payload_json, max_attempts),
            ).fetchone()
        else:
            # Tất cả segments unchanged — chỉ cần đảm bảo job tồn tại
            job_row = conn.execute(
                """
                INSERT INTO story_jobs (
                    job_type, chapter_id, story_id, source_code, payload, max_attempts
                )
                VALUES ('audio_chapter_segments', %s, %s, %s, %s, %s)
                ON CONFLICT (job_type, chapter_id) DO UPDATE SET
                    story_id     = COALESCE(EXCLUDED.story_id, story_jobs.story_id),
                    source_code  = COALESCE(EXCLUDED.source_code, story_jobs.source_code),
                    payload      = story_jobs.payload || EXCLUDED.payload,
                    max_attempts = GREATEST(story_jobs.max_attempts, EXCLUDED.max_attempts),
                    updated_at   = now()
                RETURNING *
                """,
                (chapter_id, story_id, source_code, payload_json, max_attempts),
            ).fetchone()
        assert job_row is not None

    return {
        "total": len(segments),
        "inserted": inserted,
        "reset": reset,
        "unchanged": unchanged,
        "job": dict(job_row),
    }


def request_story_recrawl(story_id: str) -> dict[str, Any] | None:
    """Reset catalog check timestamps so crawl scheduler picks up the story again."""
    with connect() as conn:
        row = conn.execute(
            """
            UPDATE stories
            SET last_catalog_checked_at = NULL,
                metadata = (
                    COALESCE(metadata, '{}'::jsonb)
                    - 'last_crawl_finished_at'
                    - 'crawl_claimed_by'
                    - 'crawl_claimed_at'
                    - 'crawl_claimed_until'
                ) || jsonb_build_object('admin_recrawl_requested_at', now()),
                updated_at = now()
            WHERE id = %s
            RETURNING id, title
            """,
            (story_id,),
        ).fetchone()
        return dict(row) if row is not None else None


def request_chapter_recrawl(
    story_id: str,
    *,
    chapter_numbers: list[int] | None = None,
    from_chapter: int = 0,
    to_chapter: int = 0,
    clear_raw: bool = False,
    touch_story_catalog: bool = True,
) -> int:
    """Mark chapters for re-download on next crawl pass."""
    conditions = ["story_id = %(story_id)s"]
    params: dict[str, Any] = {"story_id": story_id, "clear_raw": clear_raw}
    if chapter_numbers:
        conditions.append("chapter_number = ANY(%(chapter_numbers)s::int[])")
        params["chapter_numbers"] = chapter_numbers
    else:
        if from_chapter:
            conditions.append("chapter_number >= %(from_chapter)s")
            params["from_chapter"] = from_chapter
        if to_chapter:
            conditions.append("chapter_number <= %(to_chapter)s")
            params["to_chapter"] = to_chapter

    with connect() as conn:
        rows = conn.execute(
            f"""
            UPDATE chapters
            SET is_downloaded = FALSE,
                raw_text_content = CASE WHEN %(clear_raw)s THEN NULL ELSE raw_text_content END,
                updated_at = now()
            WHERE {' AND '.join(conditions)}
            RETURNING id
            """,
            params,
        ).fetchall()

    if touch_story_catalog:
        request_story_recrawl(story_id)
    return len(rows)


def set_chapter_quality_status(chapter_id: str, status: str) -> None:
    with connect() as conn:
        conn.execute(
            """
            UPDATE chapters
            SET quality_status = %(status)s, updated_at = now()
            WHERE id = %(chapter_id)s::uuid
            """,
            {"chapter_id": chapter_id, "status": status},
        )


def update_chapter_quality_audit(
    chapter_id: str,
    *,
    status: str,
    audit_version: int,
    issues: list[dict[str, Any]],
    blocking_count: int = 0,
) -> None:
    with connect() as conn:
        conn.execute(
            """
            UPDATE chapters
            SET quality_status = %(status)s,
                quality_audit_version = %(audit_version)s,
                quality_checked_at = now(),
                quality_issues = %(issues)s::jsonb,
                updated_at = now()
            WHERE id = %(chapter_id)s::uuid
            """,
            {
                "chapter_id": chapter_id,
                "status": status,
                "audit_version": audit_version,
                "issues": Jsonb(issues),
            },
        )


def request_quality_repair(
    chapter_id: str,
    action: str,
    *,
    repair_hints: str = "",
    dry_run: bool = False,
    force_running: bool = False,
    max_attempts: int = 3,
    increment_attempts: bool = True,
) -> dict[str, Any]:
    """Atomic repolish/retranslate enqueue — resets done polish_chapter jobs."""
    action = (action or "repolish").strip().lower()
    if action not in {"repolish", "retranslate"}:
        raise ValueError(f"unknown repair action: {action}")

    with connect() as conn:
        row = conn.execute(
            """
            SELECT
                c.id, c.chapter_number, c.story_id, c.title AS chapter_title,
                c.raw_text_path, c.raw_language, c.quality_repair_attempts,
                s.title AS story_title, src.code AS source_code
            FROM chapters c
            JOIN stories s ON s.id = c.story_id
            JOIN sources src ON src.id = s.source_id
            WHERE c.id = %(chapter_id)s::uuid
            """,
            {"chapter_id": chapter_id},
        ).fetchone()
        if row is None:
            return {"ok": False, "error": "chapter_not_found"}
        attempts = int(row["quality_repair_attempts"] or 0)
        if increment_attempts and attempts >= max_attempts:
            if not dry_run:
                conn.execute(
                    """
                    UPDATE chapters
                    SET quality_status = 'failed_manual', updated_at = now()
                    WHERE id = %(chapter_id)s::uuid
                    """,
                    {"chapter_id": chapter_id},
                )
            return {
                "ok": False,
                "error": "max_repair_attempts",
                "attempts": attempts,
                "chapter_number": row["chapter_number"],
            }

        if dry_run:
            return {
                "ok": True,
                "dry_run": True,
                "action": action,
                "chapter_number": row["chapter_number"],
                "attempts": attempts + 1,
            }

        repair_payload = {
            "quality_repair": True,
            "repair_action": action,
            "repair_hints": repair_hints,
        }

        if action == "retranslate":
            attempts_clause = (
                "quality_repair_attempts = quality_repair_attempts + 1,"
                if increment_attempts
                else ""
            )
            conn.execute(
                f"""
                UPDATE chapters
                SET is_translated = FALSE,
                    is_polished = FALSE,
                    translated_text_content = NULL,
                    polished_text_content = NULL,
                    quality_status = 'failed',
                    quality_last_action = 'retranslate',
                    {attempts_clause}
                    updated_at = now()
                WHERE id = %(chapter_id)s::uuid
                """,
                {"chapter_id": chapter_id},
            )
        else:
            attempts_clause = (
                "quality_repair_attempts = quality_repair_attempts + 1,"
                if increment_attempts
                else ""
            )
            conn.execute(
                f"""
                UPDATE chapters
                SET is_polished = FALSE,
                    quality_status = 'failed',
                    quality_last_action = 'repolish',
                    {attempts_clause}
                    updated_at = now()
                WHERE id = %(chapter_id)s::uuid
                """,
                {"chapter_id": chapter_id},
            )

        status_filter = "" if force_running else "AND status NOT IN ('running')"
        updated = conn.execute(
            f"""
            UPDATE story_jobs
            SET status = 'pending',
                attempts = 0,
                run_after = now(),
                locked_by = NULL,
                locked_at = NULL,
                last_error = NULL,
                priority = 100,
                payload = COALESCE(payload, '{{}}'::jsonb) || %(repair_payload)s::jsonb,
                updated_at = now()
            WHERE job_type = 'polish_chapter'
              AND chapter_id = %(chapter_id)s::uuid
              {status_filter}
            RETURNING id
            """,
            {"chapter_id": chapter_id, "repair_payload": Jsonb(repair_payload)},
        ).fetchall()

        if not updated:
            from genre_prompts import find_char_map_file, resolve_genre_from_context

            raw_text_path = row["raw_text_path"] or ""
            slug = ""
            if raw_text_path:
                from pathlib import Path

                slug = Path(raw_text_path).parent.name
            chapter_num = int(row["chapter_number"] or 0)
            raw_language = row["raw_language"] or "en"
            story_id = str(row["story_id"])
            source_code = row["source_code"] or ""
            char_map_file = find_char_map_file(story_id=story_id, slug=slug)
            genre = resolve_genre_from_context(
                "",
                raw_language=raw_language,
                source_code=source_code,
                char_map_file=char_map_file,
            )
            chapter_stem = f"chapter{chapter_num:04d}"
            if raw_text_path:
                from pathlib import Path

                chapter_stem = Path(raw_text_path).stem
            payload = {
                "raw_language": raw_language,
                "story_slug": slug,
                "chapter_number": chapter_num,
                "chapter_title": row["chapter_title"] or chapter_stem,
                "post_translate": "polish",
                "genre": genre,
                "char_map_file": char_map_file,
                **repair_payload,
            }
            conn.execute(
                """
                INSERT INTO story_jobs (
                    job_type, chapter_id, story_id, source_code, model,
                    input_path, output_path, payload, priority, max_attempts, status
                )
                VALUES (
                    'polish_chapter', %(chapter_id)s::uuid, %(story_id)s::uuid,
                    %(source_code)s, 'qwen3:14b', %(input_path)s, %(output_path)s,
                    %(payload)s::jsonb, 50, 3, 'pending'
                )
                ON CONFLICT (job_type, chapter_id)
                DO UPDATE SET
                    status = 'pending',
                    attempts = 0,
                    run_after = now(),
                    locked_by = NULL,
                    locked_at = NULL,
                    last_error = NULL,
                    payload = COALESCE(story_jobs.payload, '{}'::jsonb) || EXCLUDED.payload,
                    updated_at = now()
                """,
                {
                    "chapter_id": chapter_id,
                    "story_id": story_id,
                    "source_code": source_code,
                    "input_path": raw_text_path or None,
                    "output_path": None,
                    "payload": Jsonb(payload),
                },
            )

    return {
        "ok": True,
        "action": action,
        "chapter_number": row["chapter_number"],
        "attempts": attempts + 1,
    }
