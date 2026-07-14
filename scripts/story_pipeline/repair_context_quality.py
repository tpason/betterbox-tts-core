#!/usr/bin/env python3
"""One-shot repair: char-map pronouns + optional polished-text pronoun fix in DB.

Usage:
  viterbox/venv/bin/python scripts/story_pipeline/repair_context_quality.py --all-matrix
  viterbox/venv/bin/python scripts/story_pipeline/repair_context_quality.py --story-id <uuid> --fix-text-pronouns
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = Path(__file__).resolve().parent
for p in (str(ROOT), str(SCRIPT_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from check_translation_quality import (
    _WRONG_PRONOUN_GENRES,
    _count_wrong_pronouns,
    _fix_pronouns_in_text,
)
from genre_prompts import infer_genre_from_char_map, normalize_char_map_for_genre, validate_char_map
from story_db.story_pipeline_db import repository as repo
from story_db.story_pipeline_db.db import connect

MATRIX_STORY_IDS = [
    "55a98abd-8584-474b-8385-53e2823f9539",
    "1a1af87a-e85e-476f-87b7-1aeac2dadb1d",
    "28a91d4c-af97-40b5-b453-ced0dbfdb449",
    "13cc6d36-4fe7-4dc1-980f-c001ecd9e535",
]


def repair_char_map(story_id: str, *, dry_run: bool = False) -> dict:
    story = repo.get_story_by_id(story_id)
    if not story:
        return {"story_id": story_id, "error": "not_found"}
    meta = story.get("metadata") or {}
    raw = str(meta.get("char_map_content") or "")
    genre = str(meta.get("genre") or infer_genre_from_char_map(raw) or "")
    before_issues = validate_char_map(raw) if raw else []
    fixed, changes = normalize_char_map_for_genre(raw, genre)
    after_issues = validate_char_map(fixed) if fixed else []
    result = {
        "story_id": story_id,
        "title": story.get("title", ""),
        "genre": genre,
        "char_map_bytes": len(raw.encode("utf-8")),
        "char_map_fixes": len(changes),
        "char_map_issues_before": len(before_issues),
        "char_map_issues_after": len(after_issues),
        "dry_run": dry_run,
    }
    if changes and not dry_run:
        repo.update_story_metadata(story_id, {"char_map_content": fixed})
        result["char_map_persisted"] = True
    elif changes:
        result["char_map_persisted"] = False
        result["sample_char_map_fixes"] = changes[:5]
    return result


def fix_polished_pronouns(
    story_id: str,
    genre: str,
    *,
    from_chapter: int = 0,
    to_chapter: int = 0,
    dry_run: bool = False,
) -> dict:
    if genre not in _WRONG_PRONOUN_GENRES:
        return {"text_pronoun_fixes": 0, "skipped": "genre_ok_for_pronouns"}
    clauses = ["story_id = %(sid)s::uuid", "polished_text_content IS NOT NULL"]
    params: dict = {"sid": story_id}
    if from_chapter:
        clauses.append("chapter_number >= %(from)s")
        params["from"] = from_chapter
    if to_chapter:
        clauses.append("chapter_number <= %(to)s")
        params["to"] = to_chapter
    sql = f"""
        SELECT id, chapter_number, polished_text_content, polished_text_path
        FROM chapters
        WHERE {' AND '.join(clauses)}
        ORDER BY chapter_number
    """
    fixed_n = 0
    with connect() as conn:
        rows = conn.execute(sql, params).fetchall()
        for row in rows:
            text = row["polished_text_content"] or ""
            if _count_wrong_pronouns(text) < 3:
                continue
            new_text, n = _fix_pronouns_in_text(text)
            if n <= 0:
                continue
            if dry_run:
                fixed_n += 1
                continue
            conn.execute(
                "UPDATE chapters SET polished_text_content = %(content)s WHERE id = %(id)s::uuid",
                {"content": new_text, "id": str(row["id"])},
            )
            p_path = row["polished_text_path"] or ""
            if p_path:
                p = Path(p_path) if Path(p_path).is_absolute() else ROOT / p_path
                if p.exists():
                    p.write_text(new_text, encoding="utf-8")
            fixed_n += 1
    return {"text_pronoun_fixes": fixed_n}


def main() -> int:
    parser = argparse.ArgumentParser(description="Repair char-map + polished text quality context")
    parser.add_argument("--story-id", action="append", default=[])
    parser.add_argument("--all-matrix", action="store_true")
    parser.add_argument("--fix-text-pronouns", action="store_true", help="Fix hắn/nàng in polished_text_content")
    parser.add_argument("--from-chapter", type=int, default=0)
    parser.add_argument("--to-chapter", type=int, default=0)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    story_ids = list(args.story_id)
    if args.all_matrix:
        story_ids.extend(MATRIX_STORY_IDS)
    if not story_ids:
        parser.error("Provide --story-id or --all-matrix")

    for sid in dict.fromkeys(story_ids):
        r = repair_char_map(sid, dry_run=args.dry_run)
        line = (
            f"{r.get('title', sid)}: char_map fixes={r.get('char_map_fixes', 0)} "
            f"issues {r.get('char_map_issues_before', '?')}->{r.get('char_map_issues_after', '?')}"
        )
        if args.fix_text_pronouns:
            pr = fix_polished_pronouns(
                sid,
                str(r.get("genre") or ""),
                from_chapter=args.from_chapter,
                to_chapter=args.to_chapter,
                dry_run=args.dry_run,
            )
            line += f", text_pronoun_fixes={pr.get('text_pronoun_fixes', 0)}"
        if args.dry_run:
            line += " (dry-run)"
        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
