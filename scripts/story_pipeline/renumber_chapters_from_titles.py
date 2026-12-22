#!/usr/bin/env python3
"""Renumber chapters to match Chương/Chapter N parsed from titles.

Only remaps stories where:
  - every chapter title yields a parseable number
  - those numbers are unique within the story
  - at least one chapter_number differs from the titled number

Uses a two-phase update (temp negative numbers) to satisfy
UNIQUE (story_id, chapter_number). Also syncs reader_* chapter_number
columns by chapter_id and stories.total_chapters.

Usage:
  viterbox/venv/bin/python scripts/story_pipeline/renumber_chapters_from_titles.py
  viterbox/venv/bin/python scripts/story_pipeline/renumber_chapters_from_titles.py --apply
  viterbox/venv/bin/python scripts/story_pipeline/renumber_chapters_from_titles.py --story-id <uuid> --apply
"""
from __future__ import annotations

import argparse
import re
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from story_db.story_pipeline_db.db import connect  # noqa: E402

# Strict prefix; decimals like 10.1 / 8.5 encoded as base*100 + sub.
_TITLE_NUM_RE = re.compile(
    r"(?:chương|chuong|chapter|chap)\s*[:.\-]?\s*0*(\d{1,5})(?:\s*[\.\-]\s*(\d{1,3}))?\b",
    re.IGNORECASE,
)
_BOOK_CHAPTER_RE = re.compile(
    r"(?:book\s+of\s+[^,]+,\s*)?chapter\s*0*(\d{1,5})\b",
    re.IGNORECASE,
)
_DAY_ONLY_RE = re.compile(r"^day\s*0*(\d{1,5})\b", re.IGNORECASE)
_SKIP_TITLE_RE = re.compile(
    r"(author note|announcement|non-story|next .+ story is out|character sheet|interlude|vacation|phiên ngoại)",
    re.IGNORECASE,
)

_REMAINING_MISMATCH_STORY_IDS: tuple[str, ...] = (
    "fb6363a1-4a67-4bbb-b2cd-ffc8b14838bc",  # AFTER TRANSFORMATION
    "6fdd6830-ffda-4545-9ed0-b12dd3ae41f1",  # Tôi bắt gặp
    "f295e6b6-d1eb-4051-a706-c99408c8c6d3",  # Vợ Tôi
    "5150da11-370f-4996-8004-cb03ad950fe8",  # Blue Core
    "cff82a09-9497-4072-866b-453829570966",  # Empress
    "8aff16c5-aa93-4566-b8c5-b4212c219e24",  # Sovereign
    "dcec43f9-49b5-48b3-a1fe-b499a465cb51",  # The 108
    "e7a4de0b-ed8a-4a27-8f48-517e7f8b4e29",  # Bound Before
    "d9518e1f-8674-477b-828d-fcac02cbfffb",  # Butcher
    "6c355915-1625-45dd-a347-85998f8e9453",  # Tunnel Rat
    "202b00c8-123b-475c-b6f0-4767c1c07770",  # Villain (re-fix if regressed)
)

_READER_TABLES = (
    "reader_bookmarks",
    "reader_paragraph_bookmarks",
    "reader_reading_progress",
    "reader_reading_sessions",
)


def _encode_decimal(base: int, sub: int | None) -> int:
    if sub is None:
        return base
    return base * 100 + sub


def parse_title_number(title: str) -> int | None:
    text = title or ""
    match = _TITLE_NUM_RE.search(text)
    if match:
        return _encode_decimal(int(match.group(1)), int(match.group(2)) if match.group(2) else None)
    match = _BOOK_CHAPTER_RE.search(text)
    if match:
        return int(match.group(1))
    return None


def parse_day_number(title: str) -> int | None:
    match = _DAY_ONLY_RE.match((title or "").strip())
    return int(match.group(1)) if match else None


def is_skippable_meta_title(title: str) -> bool:
    return bool(_SKIP_TITLE_RE.search(title or ""))


def story_has_ch1_title_mismatch(chapters: list[dict[str, Any]]) -> bool:
    for ch in chapters:
        if int(ch["chapter_number"]) != 1:
            continue
        titled = parse_title_number(str(ch.get("title") or ""))
        return titled is not None and titled > 1
    return False


def resolve_target_numbers(
    chapters: list[dict[str, Any]], *, allow_arc_restart: bool = False
) -> tuple[list[int | None], str | None]:
    """Assign target chapter_number per TOC row. Returns (targets, skip_reason)."""
    seen: dict[int, int] = {}
    arc_offset = 0
    prev_titled: int | None = None
    max_assigned = 0
    targets: list[int | None] = []

    for ch in chapters:
        title = str(ch.get("title") or "")
        if is_skippable_meta_title(title):
            targets.append(None)
            continue

        titled = parse_title_number(title)
        if titled is None:
            targets.append(None)
            continue

        if (
            allow_arc_restart
            and prev_titled is not None
            and titled <= 5
            and prev_titled >= 100
            and max_assigned >= 100
        ):
            arc_offset = max_assigned + 100
        prev_titled = titled
        base = titled + arc_offset

        count = seen.get(base, 0)
        seen[base] = count + 1
        target = base if count == 0 else base + count * 1000
        max_assigned = max(max_assigned, target)
        targets.append(target)

    parsed = [t for t in targets if t is not None]
    if not parsed:
        return targets, "no_parseable"
    if len(set(parsed)) != len(parsed):
        return targets, "duplicate_targets"
    return targets, None


def fetch_chapters(conn, story_id: str | None = None) -> list[dict[str, Any]]:
    sql = """
        SELECT c.id, c.story_id, c.chapter_number, c.title,
               s.title AS story_title, src.code AS source_code
        FROM chapters c
        JOIN stories s ON s.id = c.story_id
        JOIN sources src ON src.id = s.source_id
        WHERE s.is_active
    """
    params: list[Any] = []
    if story_id:
        sql += " AND s.id = %s"
        params.append(story_id)
    sql += " ORDER BY c.story_id, c.chapter_number"
    with conn.cursor() as cur:
        cur.execute(sql, params)
        return list(cur.fetchall())


def plan_remaps_strict(
    rows: list[dict[str, Any]],
    *,
    only_ch1_mismatch: bool = False,
    story_id_blocklist: set[str] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Original safe remapper: all titles parse, unique, strictly increasing in TOC."""
    by_story: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_story[str(row["story_id"])].append(row)

    safe: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []

    for story_id, chapters in by_story.items():
        if story_id_blocklist and story_id in story_id_blocklist:
            continue
        if only_ch1_mismatch and not story_has_ch1_title_mismatch(chapters):
            continue
        parsed = [(ch, parse_title_number(str(ch.get("title") or ""))) for ch in chapters]
        titled = [n for _, n in parsed]
        meta = {
            "story_id": story_id,
            "story_title": chapters[0]["story_title"],
            "source_code": chapters[0]["source_code"],
            "chapter_count": len(chapters),
        }
        if any(n is None for n in titled):
            skipped.append({**meta, "reason": "unparsed_titles"})
            continue
        nums = [int(n) for n in titled if n is not None]
        if any(n < 1 for n in nums):
            skipped.append({**meta, "reason": "non_positive_numbers"})
            continue
        if len(set(nums)) != len(nums):
            skipped.append({**meta, "reason": "duplicate_title_numbers"})
            continue
        if any(nums[i] >= nums[i + 1] for i in range(len(nums) - 1)):
            skipped.append({**meta, "reason": "not_strictly_increasing"})
            continue
        changes = [
            {"chapter_id": str(ch["id"]), "old": int(ch["chapter_number"]), "new": int(n)}
            for (ch, n) in parsed
            if n is not None and int(ch["chapter_number"]) != int(n)
        ]
        if not changes:
            continue
        safe.append({**meta, "changes": changes, "min_new": min(nums), "max_new": max(nums)})
    return safe, skipped


def plan_remaps(
    rows: list[dict[str, Any]],
    *,
    only_ch1_mismatch: bool = False,
    allow_arc_restart: bool = False,
    story_id_allowlist: set[str] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    by_story: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_story[str(row["story_id"])].append(row)

    safe: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []

    for story_id, chapters in by_story.items():
        if story_id_allowlist is not None and story_id not in story_id_allowlist:
            continue
        if only_ch1_mismatch and not story_has_ch1_title_mismatch(chapters):
            continue
        targets, skip_reason = resolve_target_numbers(chapters, allow_arc_restart=allow_arc_restart)
        meta = {
            "story_id": story_id,
            "story_title": chapters[0]["story_title"],
            "source_code": chapters[0]["source_code"],
            "chapter_count": len(chapters),
        }
        if skip_reason:
            skipped.append({**meta, "reason": skip_reason})
            continue

        # Fill unparsed gaps with high meta slots (announcements/interludes).
        meta_slot = max(t for t in targets if t is not None) + 1
        final_targets: list[int] = []
        for t in targets:
            if t is None:
                final_targets.append(meta_slot)
                meta_slot += 1
            else:
                final_targets.append(t)

        if len(set(final_targets)) != len(final_targets):
            skipped.append({**meta, "reason": "duplicate_targets_after_meta_fill"})
            continue

        changes = [
            {"chapter_id": str(ch["id"]), "old": int(ch["chapter_number"]), "new": int(n)}
            for ch, n in zip(chapters, final_targets)
            if int(ch["chapter_number"]) != int(n)
        ]
        if not changes:
            continue
        safe.append(
            {
                **meta,
                "changes": changes,
                "min_new": min(final_targets),
                "max_new": max(final_targets),
            }
        )
    return safe, skipped


def apply_story_remap(conn, plan: dict[str, Any]) -> int:
    story_id = plan["story_id"]
    changes = plan["changes"]
    with conn.cursor() as cur:
        # Phase 1: move colliding numbers to unique negatives
        for idx, ch in enumerate(changes, start=1):
            cur.execute(
                """
                UPDATE chapters
                SET chapter_number = %s, updated_at = NOW()
                WHERE id = %s::uuid AND story_id = %s::uuid
                """,
                (-idx, ch["chapter_id"], story_id),
            )
        # Phase 2: set final titled numbers
        for ch in changes:
            cur.execute(
                """
                UPDATE chapters
                SET chapter_number = %s, updated_at = NOW()
                WHERE id = %s::uuid AND story_id = %s::uuid
                """,
                (ch["new"], ch["chapter_id"], story_id),
            )
        # Sync reader denormalized chapter_number (by chapter_id)
        for table in _READER_TABLES:
            cur.execute(
                f"""
                UPDATE {table} r
                SET chapter_number = c.chapter_number
                FROM chapters c
                WHERE r.chapter_id = c.id
                  AND c.story_id = %s::uuid
                  AND r.chapter_number IS DISTINCT FROM c.chapter_number
                """,
                (story_id,),
            )
        cur.execute(
            """
            UPDATE stories
            SET total_chapters = GREATEST(COALESCE(total_chapters, 0), %s),
                updated_at = NOW()
            WHERE id = %s::uuid
            """,
            (plan["max_new"], story_id),
        )
    return len(changes)


def main() -> None:
    parser = argparse.ArgumentParser(description="Renumber chapters from title numbers.")
    parser.add_argument("--apply", action="store_true", help="Apply changes (default: dry-run).")
    parser.add_argument("--story-id", default="", help="Limit to one story UUID.")
    parser.add_argument("--limit", type=int, default=0, help="Max stories to apply.")
    parser.add_argument("--strict-safe", action="store_true", help="Strict increasing titled-number remap (batch 1).")
    parser.add_argument("--only-ch1-mismatch", action="store_true", help="Only stories whose ch1 title number > 1.")
    parser.add_argument("--remaining-batch", action="store_true", help="Fix known remaining mismatch story IDs.")
    parser.add_argument("--allow-arc-restart", action="store_true", help="Offset reposted arcs (Sovereign-style).")
    args = parser.parse_args()

    allowlist = set(_REMAINING_MISMATCH_STORY_IDS) if args.remaining_batch else None
    blocklist = set(_REMAINING_MISMATCH_STORY_IDS) if args.strict_safe else None

    with connect() as conn:
        rows = fetch_chapters(conn, args.story_id or None)
        if args.strict_safe:
            safe, skipped = plan_remaps_strict(
                rows,
                only_ch1_mismatch=args.only_ch1_mismatch,
                story_id_blocklist=blocklist,
            )
        else:
            safe, skipped = plan_remaps(
                rows,
                only_ch1_mismatch=args.only_ch1_mismatch,
                allow_arc_restart=args.allow_arc_restart,
                story_id_allowlist=allowlist,
            )

        by_reason: dict[str, int] = defaultdict(int)
        for item in skipped:
            by_reason[str(item["reason"])] += 1

        print(f"[{'APPLY' if args.apply else 'DRY-RUN'}] candidate stories={len(safe)} skipped={len(skipped)}")
        if by_reason:
            print("skipped:", dict(by_reason))

        to_apply = safe[: args.limit] if args.limit else safe
        total_changes = 0
        for plan in to_apply:
            n = len(plan["changes"])
            total_changes += n
            title = str(plan["story_title"])[:50]
            print(
                f"  {plan['source_code']}: {title} | "
                f"remap {n}/{plan['chapter_count']} → range {plan['min_new']}-{plan['max_new']}"
            )
            if args.apply:
                changed = apply_story_remap(conn, plan)
                print(f"    updated {changed} chapters")

        if args.apply:
            conn.commit()
            print(f"[DONE] stories={len(to_apply)} chapter_updates={total_changes}")
        else:
            print(f"[DRY-RUN] would update stories={len(to_apply)} chapters={total_changes}")
            print("Re-run with --apply to execute.")


if __name__ == "__main__":
    main()
