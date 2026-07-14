#!/usr/bin/env python3
"""Normalize duplicated chapter titles like "Chương 1: Chương 1".

Only rewrites when the chapter-number marker appears ≥2 times
(e.g. "Chương 50: Chương 50: Subtitle" → "Chương 50: Subtitle").
Does NOT rewrite healthy "Chapter 1: Prologue" / "Chương 1: Khởi đầu".

Dry-run by default. Apply with --apply.

Usage:
  viterbox/venv/bin/python scripts/story_pipeline/normalize_duplicate_chapter_titles.py
  viterbox/venv/bin/python scripts/story_pipeline/normalize_duplicate_chapter_titles.py --apply
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from story_db.story_pipeline_db.db import connect  # noqa: E402


def strip_leading_chapter_markers(chapter_number: int, title: str) -> str:
    text = (title or "").strip()
    if not text:
        return ""

    markers = [
        re.compile(
            rf"^(?:chương|chapter|ch\.?)\s*0*{chapter_number}(?![0-9])\s*[-–—:.\|]*\s*",
            re.IGNORECASE,
        ),
        re.compile(rf"^0*{chapter_number}(?![0-9])\s*[-–—:.]\s+", re.IGNORECASE),
    ]

    for _ in range(6):
        changed = False
        for marker in markers:
            if marker.match(text):
                text = marker.sub("", text).strip()
                changed = True
        if not changed:
            break

    if re.fullmatch(rf"(?:chương|chapter)\s*0*{chapter_number}", text, re.IGNORECASE):
        return ""
    return text


def chapter_marker_hits(chapter_number: int, title: str) -> int:
    pattern = re.compile(rf"(?:chương|chapter)\s*0*{chapter_number}(?![0-9])", re.IGNORECASE)
    return len(pattern.findall(title or ""))


def format_chapter_label(chapter_number: int, title: str | None) -> str:
    body = strip_leading_chapter_markers(chapter_number, title or "")
    if not body:
        return f"Chương {chapter_number}"
    return f"Chương {chapter_number}: {body}"


def normalize_duplicate_title(chapter_number: int, title: str) -> str | None:
    """Return cleaned title only when the chapter number prefix is duplicated."""
    if chapter_marker_hits(chapter_number, title) < 2:
        return None
    cleaned = format_chapter_label(chapter_number, title)
    return cleaned if cleaned != (title or "").strip() else None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="Write changes (default: dry-run)")
    parser.add_argument("--limit", type=int, default=0, help="Max rows to update (0 = all)")
    parser.add_argument("--story-id", default=None, help="Optional story UUID filter")
    args = parser.parse_args()

    where = ["TRUE"]
    params: list[object] = []
    if args.story_id:
        where.append("story_id = %s")
        params.append(args.story_id)

    # Cheap prefilter: title mentions Chương/Chapter + this chapter number.
    where.append("(title ~* ('(chương|chapter)[[:space:]]*' || chapter_number::text))")

    sql = f"""
        SELECT id, story_id, chapter_number, title
        FROM chapters
        WHERE {' AND '.join(where)}
        ORDER BY story_id, chapter_number
    """

    changed: list[tuple[str, int, str, str]] = []
    with connect() as conn:
        rows = conn.execute(sql, params).fetchall()
        for row in rows:
            chapter_number = int(row["chapter_number"])
            old = row["title"]
            new = normalize_duplicate_title(chapter_number, old)
            if new is None:
                continue
            changed.append((row["id"], chapter_number, old, new))
            if args.limit and len(changed) >= args.limit:
                break

        print(f"candidates scanned: {len(rows)}")
        print(f"titles to rewrite: {len(changed)}")
        for _id, num, old, new in changed[:30]:
            print(f"  ch.{num}: {old!r} → {new!r}")
        if len(changed) > 30:
            print(f"  … and {len(changed) - 30} more")

        if not args.apply:
            print("dry-run only (pass --apply to write)")
            return 0

        if not changed:
            print("nothing to update")
            return 0

        with conn.cursor() as cur:
            for chapter_id, _num, _old, new in changed:
                cur.execute(
                    """
                    UPDATE chapters
                    SET title = %s, updated_at = NOW()
                    WHERE id = %s AND title IS DISTINCT FROM %s
                    """,
                    (new, chapter_id, new),
                )
        print(f"updated: {len(changed)}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
