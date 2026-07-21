#!/usr/bin/env python3
"""Enqueue polish_chapter jobs for downloaded-but-unpolished chapters (no LLM).

Used by story-polish-enqueuer (Docker base) and polish_worker idle top-up.
Priority: non-VI first, COALESCE(reader_rank, rank_position) tiers.
"""
from __future__ import annotations

import argparse
import os
import sys
from argparse import Namespace
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from genre_prompts import find_char_map_file, resolve_genre_from_context
from story_db.story_pipeline_db import repository as repo
from story_db.story_pipeline_db.db import connect
from translate_chapters_from_db import enqueue_job, likely_raw_language


def enqueue_pending_polish_jobs(
    args: Namespace,
    *,
    reason: str = "ranked_enqueue",
    log_fn: Any | None = None,
) -> int:
    """Upsert polish_chapter jobs ordered by STORY_PRIORITY_ORDER_SQL."""
    story_ids = [str(s).strip() for s in (getattr(args, "story_id", None) or []) if str(s).strip()]
    non_vi_only = bool(getattr(args, "non_vi_only", True))

    if not getattr(args, "max_attempts", None):
        args.max_attempts = 3
    if not hasattr(args, "force_requeue_done"):
        args.force_requeue_done = False

    from_ch = int(getattr(args, "enqueue_from_chapter", 0) or getattr(args, "from_chapter", 0) or 0)
    to_ch = int(getattr(args, "enqueue_to_chapter", 0) or getattr(args, "to_chapter", 0) or 0)
    if not from_ch and not to_ch and len(story_ids) == 1:
        meta = (repo.get_story_by_id(story_ids[0]) or {}).get("metadata") or {}
        from_ch = int(meta.get("quality_pilot_from") or 0)
        to_ch = int(meta.get("quality_pilot_to") or 0)

    limit = max(1, int(getattr(args, "auto_enqueue_limit", 0) or getattr(args, "limit", 0) or 20))
    dry_run = bool(getattr(args, "dry_run", False))

    query = """
        SELECT
            c.id AS chapter_id,
            c.story_id,
            c.chapter_number,
            c.title AS chapter_title,
            c.raw_language,
            c.raw_text_path,
            c.raw_text_content,
            s.title AS story_title,
            s.original_title AS story_original_title,
            s.display_title AS story_display_title,
            s.author AS story_author,
            s.description AS story_description,
            s.source_url AS story_url,
            s.language AS story_language,
            s.category AS story_category,
            s.metadata AS story_metadata,
            src.code AS source_code
        FROM chapters c
        JOIN stories s ON s.id = c.story_id
        JOIN sources src ON src.id = s.source_id
        WHERE s.is_active = TRUE
          AND c.is_downloaded = TRUE
          AND c.is_polished = FALSE
          AND (c.raw_text_content IS NOT NULL OR c.raw_text_path IS NOT NULL)
          AND NOT EXISTS (
            SELECT 1 FROM story_jobs j
            WHERE j.chapter_id = c.id
              AND j.job_type = 'polish_chapter'
              AND j.status IN ('pending', 'running')
          )
    """
    params: dict[str, Any] = {"limit": limit}
    if story_ids:
        query += " AND c.story_id = ANY(%(story_ids)s::uuid[])"
        params["story_ids"] = story_ids
    elif non_vi_only:
        query += f"""
          AND (
            src.code IN ({repo._non_vi_sources_sql})
            OR lower(COALESCE(s.language, '')) IN ({repo._non_vi_langs_sql})
          )
        """
    if from_ch:
        query += " AND c.chapter_number >= %(from_ch)s"
        params["from_ch"] = from_ch
    if to_ch:
        query += " AND c.chapter_number <= %(to_ch)s"
        params["to_ch"] = to_ch
    query += f" ORDER BY {repo.STORY_PRIORITY_ORDER_SQL}, c.chapter_number ASC LIMIT %(limit)s"

    with connect() as conn:
        rows = [dict(r) for r in conn.execute(query, params).fetchall()]
    if not rows:
        return 0

    enqueued = 0
    for row in rows:
        char_map_file = getattr(args, "char_map_file", "") or find_char_map_file(
            story_id=str(row.get("story_id") or ""),
            slug=str((row.get("story_metadata") or {}).get("slug") or ""),
        )
        genre = resolve_genre_from_context(
            str(row.get("story_category") or ""),
            raw_language=likely_raw_language(row),
            source_code=str(row.get("source_code") or ""),
            char_map_file=char_map_file,
            title=str(row.get("story_title") or ""),
        )
        args.char_map_file = char_map_file
        args.genre = genre
        if dry_run:
            enqueued += 1
            continue
        enqueue_job(row, args, reason=reason)
        enqueued += 1

    if enqueued and log_fn:
        scope = ",".join(story_ids) if story_ids else ("ranked-non-vi" if non_vi_only else "all")
        log_fn(f"[ENQUEUE] upserted {enqueued} polish_chapter job(s) scope={scope}")
    return enqueued


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Report (default) or legacy-enqueue polish backlog. "
            "Prefer polish_worker chapter claims — do not materialize story_jobs."
        )
    )
    parser.add_argument("--limit", type=int, default=int(os.environ.get("POLISH_ENQUEUE_LIMIT", "50")))
    parser.add_argument("--story-id", action="append", default=[])
    parser.add_argument(
        "--non-vi-only",
        action=argparse.BooleanOptionalAction,
        default=os.environ.get("POLISH_ENQUEUE_NON_VI_ONLY", "1").lower() not in {"0", "false", "no"},
    )
    parser.add_argument("--translate-model", default=os.environ.get("POLISH_TRANSLATE_MODEL", "qwen3:14b"))
    parser.add_argument("--post-translate", default=os.environ.get("POLISH_POST_TRANSLATE", "polish"))
    parser.add_argument("--from-chapter", type=int, default=0)
    parser.add_argument("--to-chapter", type=int, default=0)
    parser.add_argument("--max-attempts", type=int, default=3)
    parser.add_argument(
        "--dry-run",
        action=argparse.BooleanOptionalAction,
        default=os.environ.get("POLISH_ENQUEUE_WRITE", "0").lower() not in {"1", "true", "yes"},
        help="Count backlog only (default). Pass --no-dry-run / POLISH_ENQUEUE_WRITE=1 to insert story_jobs.",
    )
    args = parser.parse_args()
    args.auto_enqueue_limit = args.limit
    args.enqueue_from_chapter = args.from_chapter
    args.enqueue_to_chapter = args.to_chapter
    count = enqueue_pending_polish_jobs(args, reason="enqueue_polish_jobs_from_db", log_fn=print)
    mode = "would_enqueue" if args.dry_run else "enqueued"
    print(f"enqueue_polish_jobs_from_db: {mode}={count} dry_run={args.dry_run}")


if __name__ == "__main__":
    main()
