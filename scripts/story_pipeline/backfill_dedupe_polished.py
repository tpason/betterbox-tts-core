#!/usr/bin/env python3
"""Backfill: strip scene-level paragraph loops from polished_text_content.

Root cause: polish chunk stitching echoed short dialogue scenes; the quality
gate only looked at paragraphs >=120 chars, so short-quote scene copies passed.

Usage:
  # dry-run
  viterbox/venv/bin/python scripts/story_pipeline/backfill_dedupe_polished.py \\
    --story-id 1a1af87a-e85e-476f-87b7-1aeac2dadb1d --from-chapter 1 --to-chapter 31

  # apply
  ... --apply
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = Path(__file__).resolve().parent
for path in (ROOT, SCRIPT_DIR, ROOT / "story_db"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from check_translation_quality import (  # noqa: E402
    _has_repeated_content,
    dedupe_polished_repeats,
)

REGRESSOR_ID = "1a1af87a-e85e-476f-87b7-1aeac2dadb1d"


def _clear_reader_formatted(conn, chapter_id: str) -> None:
    conn.execute(
        """
        UPDATE chapters SET
          reader_formatted_text_content = NULL,
          reader_formatted_content_version = NULL,
          reader_formatted_source = NULL,
          reader_formatted_source_hash = NULL,
          reader_formatted_at = NULL,
          updated_at = now()
        WHERE id = %s::uuid
        """,
        (chapter_id,),
    )


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--story-id", default=os.environ.get("STORY_ID", REGRESSOR_ID))
    p.add_argument("--from-chapter", type=int, default=1)
    p.add_argument("--to-chapter", type=int, default=50)
    p.add_argument("--apply", action="store_true")
    p.add_argument("--json", action="store_true")
    args = p.parse_args(argv)

    from story_pipeline_db.db import connect

    report: list[dict] = []
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT id::text AS chapter_id, chapter_number,
                   coalesce(polished_text_content, '') AS polished
            FROM chapters
            WHERE story_id = %s::uuid
              AND chapter_number BETWEEN %s AND %s
              AND is_polished = TRUE
              AND coalesce(polished_text_content, '') <> ''
            ORDER BY chapter_number
            """,
            (args.story_id, args.from_chapter, args.to_chapter),
        ).fetchall()

        for row in rows:
            before = row["polished"]
            after, removed = dedupe_polished_repeats(before)
            if removed <= 0 or after == before:
                continue
            item = {
                "chapter": row["chapter_number"],
                "chapter_id": row["chapter_id"],
                "removed": removed,
                "chars_before": len(before),
                "chars_after": len(after),
                "still_repeated": _has_repeated_content(after),
            }
            report.append(item)
            if args.apply:
                conn.execute(
                    """
                    UPDATE chapters
                    SET polished_text_content = %s,
                        updated_at = now()
                    WHERE id = %s::uuid
                    """,
                    (after, row["chapter_id"]),
                )
                _clear_reader_formatted(conn, row["chapter_id"])
        if args.apply and report:
            conn.commit()

    out = {
        "story_id": args.story_id,
        "range": [args.from_chapter, args.to_chapter],
        "apply": args.apply,
        "fixed": len(report),
        "chapters": report,
    }
    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
    else:
        print(
            f"[DEDUP_BACKFILL] fixed={len(report)} apply={args.apply} "
            f"ch{args.from_chapter}-{args.to_chapter}"
        )
        for item in report:
            print(
                f"  ch{item['chapter']}: -{item['removed']} "
                f"{item['chars_before']}→{item['chars_after']} "
                f"still_repeated={item['still_repeated']}"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
