#!/usr/bin/env python3
"""Remove duplicate chapter rows that share the same source chapter URL id.

Keeps the row with the lowest chapter_number (or most raw content).

Usage:
  viterbox/venv/bin/python scripts/story_pipeline/prune_duplicate_chapter_urls.py --story-id <uuid>
  viterbox/venv/bin/python scripts/story_pipeline/prune_duplicate_chapter_urls.py --apply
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

_CHAPTER_ID_RE = re.compile(r"/chapter/(\d+)")


def chapter_url_key(url: str) -> str | None:
    match = _CHAPTER_ID_RE.search(url or "")
    return match.group(1) if match else None


def fetch_dup_groups(conn, story_id: str | None = None) -> list[dict]:
    sql = """
        SELECT c.id, c.story_id, c.chapter_number, c.title, c.source_url,
               length(COALESCE(c.raw_text_content, '')) AS raw_len,
               s.title AS story_title
        FROM chapters c
        JOIN stories s ON s.id = c.story_id
        WHERE s.is_active AND c.source_url IS NOT NULL AND c.source_url <> ''
    """
    params: list = []
    if story_id:
        sql += " AND s.id = %s::uuid"
        params.append(story_id)
    with conn.cursor() as cur:
        cur.execute(sql, params)
        rows = cur.fetchall()

    by_story_key: dict[tuple[str, str], list] = {}
    for row in rows:
        key = chapter_url_key(str(row["source_url"]))
        if not key:
            continue
        by_story_key.setdefault((str(row["story_id"]), key), []).append(row)

    groups = []
    for (sid, _), items in by_story_key.items():
        if len(items) < 2:
            continue
        items.sort(
            key=lambda r: (
                -int(r["raw_len"] or 0),
                int(r["chapter_number"]),
            )
        )
        keep, drop = items[0], items[1:]
        groups.append(
            {
                "story_id": sid,
                "story_title": keep["story_title"],
                "keep_id": str(keep["id"]),
                "keep_n": int(keep["chapter_number"]),
                "drop": [
                    {"id": str(d["id"]), "n": int(d["chapter_number"]), "title": d["title"]}
                    for d in drop
                ],
            }
        )
    return groups


def main() -> None:
    parser = argparse.ArgumentParser(description="Prune duplicate chapters by source chapter URL id.")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--story-id", default="")
    args = parser.parse_args()

    with connect() as conn:
        groups = fetch_dup_groups(conn, args.story_id or None)
        print(f"[{'APPLY' if args.apply else 'DRY-RUN'}] duplicate URL groups={len(groups)}")
        deleted = 0
        for g in groups:
            print(f"  {g['story_title'][:50]} keep ch{g['keep_n']} drop {len(g['drop'])}")
            for d in g["drop"]:
                print(f"    drop ch{d['n']}: {str(d['title'])[:55]}")
                if args.apply:
                    with conn.cursor() as cur:
                        cur.execute("DELETE FROM chapters WHERE id = %s::uuid", (d["id"],))
                    deleted += 1
        if args.apply:
            conn.commit()
            print(f"[DONE] deleted={deleted}")


if __name__ == "__main__":
    main()
