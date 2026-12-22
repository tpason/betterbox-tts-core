#!/usr/bin/env python3
"""Hide DocLN meta TOC pages from the reader and optionally renumber story chapters.

DocLN mixes Minh họa / Cảnh giới / FAQ / Thông báo into the same chapter list.
This mop:
  1) Marks meta chapters as is_locked + publish_status=draft (reader hides drafts)
  2) Optionally renumbers remaining published chapters to dense 1..N

Default is dry-run. Use --apply to write.

Examples:
  PYTHONPATH=. viterbox/venv/bin/python scripts/story_pipeline/mop_docln_meta_chapters.py \\
    --story-url 'https://docln.net/ai-dich/23471-hoi-quy-tu-tien-truyen' --dry-run

  PYTHONPATH=. viterbox/venv/bin/python scripts/story_pipeline/mop_docln_meta_chapters.py \\
    --limit-stories 20 --renumber --apply
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.story_pipeline.crawl_docln_chapters import (  # noqa: E402
    classify_chapter_title,
    classify_volume_title,
    is_readable_chapter,
)
from story_db.story_pipeline_db.db import connect  # noqa: E402


def _norm_url(url: str) -> str:
    return (url or "").rstrip("/")


def _is_meta_row(title: str, volume: str | None) -> bool:
    volume_kind = classify_volume_title(volume or "") if volume else "story"
    kind = classify_chapter_title(title or "", volume_kind=volume_kind)
    return not is_readable_chapter(kind, include_ngoai=True)


def list_docln_stories(*, story_url: str = "", limit: int = 0) -> list[dict[str, Any]]:
    params: list[Any] = []
    where = "so.code = 'docln' AND s.is_active = TRUE"
    if story_url:
        where += " AND trim(trailing '/' from s.source_url) = trim(trailing '/' from %s)"
        params.append(story_url)
    sql = f"""
      SELECT s.id, s.title, s.source_url,
             (SELECT COUNT(*) FROM chapters c WHERE c.story_id = s.id) AS ch_count
      FROM stories s
      JOIN sources so ON so.id = s.source_id
      WHERE {where}
      ORDER BY ch_count DESC, s.title
    """
    if limit > 0:
        sql += f" LIMIT {int(limit)}"
    with connect() as conn:
        return [dict(r) for r in conn.execute(sql, params).fetchall()]


def fetch_meta_urls_from_catalog(story_url: str) -> set[str]:
    """Live catalog: URLs that live in meta volumes or are notice/promo titles."""
    from bs4 import BeautifulSoup

    from scripts.story_pipeline.crawl_docln_chapters import extract_chapters, fetch_html

    html = fetch_html(story_url)
    soup = BeautifulSoup(html, "html.parser")
    all_chs = extract_chapters(soup, story_url, include_meta=True, include_ngoai=True)
    return {_norm_url(c.url) for c in all_chs if not is_readable_chapter(c.kind)}


def mop_story(
    story: dict[str, Any],
    *,
    apply: bool,
    renumber: bool,
    use_live_catalog: bool,
) -> dict[str, int]:
    story_id = str(story["id"])
    meta_urls: set[str] = set()
    if use_live_catalog and story.get("source_url"):
        try:
            meta_urls = fetch_meta_urls_from_catalog(str(story["source_url"]))
            print(f"[catalog] {str(story['title'])[:50]!r} meta_urls={len(meta_urls)}")
        except Exception as exc:
            # Never fall back to title heuristics under --live-catalog --apply:
            # false-positive titles become draft + renumber. Skip this story.
            print(
                f"[SKIP] live-catalog fetch failed for {story.get('source_url')}: {exc}"
            )
            return {"meta": 0, "keep": 0, "renumbered": 0, "skipped": 1}

    with connect() as conn:
        rows = [
            dict(r)
            for r in conn.execute(
                """
                SELECT id, chapter_number, title, volume, source_url,
                       publish_status, is_locked, lock_reason
                FROM chapters
                WHERE story_id = %s
                ORDER BY chapter_number ASC
                """,
                (story_id,),
            ).fetchall()
        ]

    meta_ids: list[str] = []
    keep: list[dict[str, Any]] = []
    for row in rows:
        url = _norm_url(str(row.get("source_url") or ""))
        by_url = bool(meta_urls and url in meta_urls)
        by_title = _is_meta_row(str(row.get("title") or ""), row.get("volume"))
        # Live catalog is authoritative when requested; title heuristics only
        # when not using --live-catalog (dry ops / offline mop).
        if use_live_catalog:
            is_meta = by_url
        else:
            is_meta = by_title
        if is_meta:
            meta_ids.append(str(row["id"]))
        else:
            keep.append(row)

    print(
        f"[story] {str(story.get('title') or '')[:55]!r} "
        f"total={len(rows)} meta={len(meta_ids)} keep={len(keep)}"
    )

    if not apply:
        for row in rows:
            if str(row["id"]) in set(meta_ids):
                print(f"  [dry] hide ch{row['chapter_number']:04d} {(row.get('title') or '')[:60]}")
        if renumber:
            for idx, row in enumerate(keep, start=1):
                if int(row["chapter_number"]) != idx:
                    print(
                        f"  [dry] renumber ch{row['chapter_number']:04d} -> {idx} "
                        f"{(row.get('title') or '')[:50]}"
                    )
        return {"meta": len(meta_ids), "keep": len(keep), "renumbered": 0, "skipped": 0}

    renumbered = 0
    # Only renumber when meta were hidden — reshuffling 3k no-op stories over
    # the tunnel OOMs / segfaults (exit 139) for no reader benefit.
    do_renumber = bool(renumber) and bool(meta_ids)
    with connect() as conn:
        if meta_ids:
            conn.execute(
                """
                UPDATE chapters
                SET is_locked = TRUE,
                    lock_reason = COALESCE(NULLIF(lock_reason, ''), 'docln_meta'),
                    publish_status = 'draft',
                    updated_at = now()
                WHERE id = ANY(%s::uuid[])
                """,
                (meta_ids,),
            )
        if do_renumber:
            # Single-statement remap avoids N round-trips over SSH tunnel.
            # 1) Park everything in a high band
            conn.execute(
                """
                UPDATE chapters
                SET chapter_number = chapter_number + 1000000,
                    updated_at = now()
                WHERE story_id = %s
                """,
                (story_id,),
            )
            # 2) Dense 1..N for published rows (reading order)
            conn.execute(
                """
                WITH ordered AS (
                  SELECT id,
                         ROW_NUMBER() OVER (ORDER BY chapter_number ASC) AS new_num
                  FROM chapters
                  WHERE story_id = %s AND publish_status = 'published'
                )
                UPDATE chapters c
                SET chapter_number = ordered.new_num,
                    updated_at = now()
                FROM ordered
                WHERE c.id = ordered.id
                """,
                (story_id,),
            )
            pub_count = conn.execute(
                """
                SELECT COUNT(*) AS n FROM chapters
                WHERE story_id = %s AND publish_status = 'published'
                """,
                (story_id,),
            ).fetchone()["n"]
            renumbered = int(pub_count)
            # 3) Park drafts after published range
            conn.execute(
                """
                WITH ordered AS (
                  SELECT id,
                         ROW_NUMBER() OVER (ORDER BY chapter_number ASC) AS rn
                  FROM chapters
                  WHERE story_id = %s AND publish_status <> 'published'
                )
                UPDATE chapters c
                SET chapter_number = ordered.rn + %s,
                    updated_at = now()
                FROM ordered
                WHERE c.id = ordered.id
                """,
                (story_id, renumbered),
            )
        if meta_ids:
            conn.execute(
                """
                UPDATE stories s
                SET total_chapters = (
                      SELECT COUNT(*) FROM chapters c
                      WHERE c.story_id = s.id AND c.publish_status = 'published'
                    ),
                    updated_at = now()
                WHERE s.id = %s
                """,
                (story_id,),
            )

    return {"meta": len(meta_ids), "keep": len(keep), "renumbered": renumbered, "skipped": 0}


def main() -> None:
    parser = argparse.ArgumentParser(description="Mop DocLN meta chapters out of reader TOC.")
    parser.add_argument("--story-url", default="", help="Only this DocLN story URL.")
    parser.add_argument("--limit-stories", type=int, default=0, help="Cap stories when scanning all.")
    parser.add_argument("--apply", action="store_true", help="Write DB changes (default dry-run).")
    parser.add_argument("--dry-run", action="store_true", help="Force dry-run.")
    parser.add_argument(
        "--renumber",
        action="store_true",
        help="After hiding meta, renumber published chapters to dense 1..N.",
    )
    parser.add_argument(
        "--live-catalog",
        action="store_true",
        help="Fetch DocLN TOC and match meta by URL (home IP; more accurate).",
    )
    args = parser.parse_args()
    apply = bool(args.apply) and not bool(args.dry_run)

    stories = list_docln_stories(story_url=args.story_url, limit=args.limit_stories)
    if not stories:
        print("No DocLN stories matched.")
        return

    totals = {"meta": 0, "keep": 0, "renumbered": 0, "skipped": 0}
    for story in stories:
        # Skip empty catalog stubs
        if int(story.get("ch_count") or 0) <= 0:
            continue
        stats = mop_story(
            story,
            apply=apply,
            renumber=bool(args.renumber),
            use_live_catalog=bool(args.live_catalog),
        )
        for key in totals:
            totals[key] += int(stats.get(key) or 0)

    mode = "APPLY" if apply else "DRY-RUN"
    print(
        f"[{mode}] stories={len(stories)} meta_hidden={totals['meta']} "
        f"keep={totals['keep']} renumbered={totals['renumbered']} "
        f"skipped={totals['skipped']}"
    )


if __name__ == "__main__":
    main()
