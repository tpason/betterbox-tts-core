#!/usr/bin/env python3
"""Verify translate/polish quality across char-map + glossary context tiers.

Matrix cases (by design):
  B_FULL_CHARMAP     — rich char-map + glossary (reference: Heavenly Demon)
  C_PARTIAL_CHARMAP  — thin char-map, may have strong glossary (Regressor, Black Knight)
  B_CURATED_CHARMAP  — small hand-tuned map (Vĩnh Thoái Hiệp Sĩ)
  A_NO_CHARMAP       — same EN stories scanned with char_map disabled (ablation)
  VI_NO_CHARMAP      — VI polish path, no char-map (Đô Thị sample)

Usage:
  viterbox/venv/bin/python scripts/story_pipeline/verify_context_quality_matrix.py
  viterbox/venv/bin/python scripts/story_pipeline/verify_context_quality_matrix.py --sample 8 --json
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = Path(__file__).resolve().parent
for p in (str(ROOT), str(SCRIPT_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from story_db.story_pipeline_db.db import connect
from check_translation_quality import run_full_quality_check, _count_wrong_pronouns
from genre_prompts import find_char_map_file, load_char_map, resolve_genre_from_context, validate_char_map
from story_memory import DEFAULT_MEMORY_ROOT, find_story_memory_dir, load_story_memory

# ponytail: fixed matrix — extend when new EN stories reach polish quota
MATRIX_CASES: list[dict[str, Any]] = [
    {
        "case_id": "B_FULL",
        "label": "EN full char-map + glossary",
        "story_id": "55a98abd-8584-474b-8385-53e2823f9539",
        "title": "Heavenly Demon Cultivation Simulation",
        "use_char_map": True,
        "use_story_memory": True,
        "chapter_mode": "recent",
    },
    {
        "case_id": "C_PARTIAL_GL",
        "label": "EN partial char-map, strong glossary",
        "story_id": "1a1af87a-e85e-476f-87b7-1aeac2dadb1d",
        "title": "A Regressor's Tale of Cultivation",
        "use_char_map": True,
        "use_story_memory": True,
        "chapter_mode": "early",
    },
    {
        "case_id": "C_PARTIAL_CM",
        "label": "EN partial char-map + mid glossary",
        "story_id": "28a91d4c-af97-40b5-b453-ced0dbfdb449",
        "title": "Black Knight Seeks Quiet Life",
        "use_char_map": True,
        "use_story_memory": True,
        "chapter_mode": "recent",
    },
    {
        "case_id": "B_CURATED",
        "label": "EN/KR curated small char-map (reference)",
        "story_id": "13cc6d36-4fe7-4dc1-980f-c001ecd9e535",
        "title": "Vĩnh Thoái Hiệp Sĩ",
        "use_char_map": True,
        "use_story_memory": True,
        "chapter_mode": "mid",
        "from_chapter": 540,
        "to_chapter": 550,
    },
    {
        "case_id": "A_NO_CM_HEAVENLY",
        "label": "Ablation: Heavenly Demon WITHOUT char-map",
        "story_id": "55a98abd-8584-474b-8385-53e2823f9539",
        "title": "Heavenly Demon (no char-map)",
        "use_char_map": False,
        "use_story_memory": True,
        "chapter_mode": "recent",
    },
    {
        "case_id": "A_NO_MEM_REGRESSOR",
        "label": "Ablation: Regressor WITHOUT story memory/glossary",
        "story_id": "1a1af87a-e85e-476f-87b7-1aeac2dadb1d",
        "title": "Regressor (no glossary)",
        "use_char_map": True,
        "use_story_memory": False,
        "chapter_mode": "early",
    },
    {
        "case_id": "VI_NO_CHARMAP",
        "label": "VI polish, no char-map",
        "story_id": "c7bf6c5c-602f-457e-9cf1-d805fa4948e1",
        "title": "Đô Thị Toàn Năng Hệ Thống",
        "use_char_map": False,
        "use_story_memory": False,
        "chapter_mode": "recent",
    },
]


@dataclass
class StoryContextInfo:
    story_id: str
    title: str
    source_code: str
    language: str
    genre: str
    polished_chapters: int
    max_polished_chapter: int
    char_map_entries: int
    char_map_updated_to: int
    char_map_bytes: int
    char_map_validate_issues: int
    char_map_pronoun_conflicts: int
    glossary_terms: int
    story_memory_dir: str


@dataclass
class CaseSummary:
    case_id: str
    label: str
    story_id: str
    chapters_sampled: int
    chapter_numbers: list[int] = field(default_factory=list)
    blocking_chapters: int = 0
    warning_chapters: int = 0
    clean_chapters: int = 0
    issue_counts: dict[str, int] = field(default_factory=dict)
    avg_narrative_han: float = 0.0
    context: dict[str, Any] = field(default_factory=dict)
    sample_issues: list[dict[str, Any]] = field(default_factory=list)


def _glossary_term_count(story_id: str) -> int:
    best = 0
    for d in DEFAULT_MEMORY_ROOT.glob(f"{story_id}*"):
        g = d / "glossary.json"
        if not g.exists():
            continue
        try:
            data = json.loads(g.read_text(encoding="utf-8") or "[]")
            terms = data if isinstance(data, list) else (data.get("terms") or [])
            if isinstance(terms, dict):
                terms = list(terms.values())
            best = max(best, len(terms))
        except Exception:
            pass
    return best


def _char_map_stats(story_id: str) -> tuple[int, int, int, list[str]]:
    with connect() as conn:
        row = conn.execute(
            "SELECT metadata FROM stories WHERE id = %s",
            (story_id,),
        ).fetchone()
    meta = (row["metadata"] if row else None) or {}
    if isinstance(meta, str):
        meta = json.loads(meta)
    cm = str(meta.get("char_map_content") or "")
    entries = cm.count("### ")
    updated = int(
        meta.get("char_map_updated_to_chapter")
        or meta.get("char_map_scanned_to_chapter")
        or 0
    )
    issues = validate_char_map(cm) if cm.strip() else []
    return entries, updated, len(cm.encode("utf-8")), issues


def load_story_context(story_id: str) -> StoryContextInfo:
    with connect() as conn:
        row = conn.execute(
            """
            SELECT s.id, s.title, s.language, s.category, s.metadata,
                   src.code AS source_code,
                   (SELECT count(*) FROM chapters c WHERE c.story_id = s.id AND c.is_polished) AS pol,
                   (SELECT max(c.chapter_number) FROM chapters c WHERE c.story_id = s.id AND c.is_polished) AS max_ch
            FROM stories s
            JOIN sources src ON src.id = s.source_id
            WHERE s.id = %s
            """,
            (story_id,),
        ).fetchone()
    if not row:
        raise SystemExit(f"story not found: {story_id}")

    meta = row["metadata"] or {}
    if isinstance(meta, str):
        meta = json.loads(meta)
    slug = str(meta.get("slug") or "")
    cm_file = find_char_map_file(story_id=story_id, slug=slug)
    genre = resolve_genre_from_context(
        str(row["category"] or meta.get("genre") or ""),
        raw_language=str(row["language"] or ""),
        source_code=str(row["source_code"] or ""),
        char_map_file=cm_file,
        title=str(row["title"] or ""),
        description=str(meta.get("source_description") or ""),
    )
    entries, updated, cm_bytes, cm_issues = _char_map_stats(story_id)
    mem_dir = find_story_memory_dir(story_id=story_id, slug=slug) or ""
    return StoryContextInfo(
        story_id=story_id,
        title=str(row["title"] or ""),
        source_code=str(row["source_code"] or ""),
        language=str(row["language"] or ""),
        genre=genre,
        polished_chapters=int(row["pol"] or 0),
        max_polished_chapter=int(row["max_ch"] or 0),
        char_map_entries=entries,
        char_map_updated_to=updated,
        char_map_bytes=cm_bytes,
        char_map_validate_issues=len(cm_issues),
        char_map_pronoun_conflicts=sum(1 for i in cm_issues if "pronoun_genre_conflict" in i),
        glossary_terms=_glossary_term_count(story_id),
        story_memory_dir=mem_dir,
    )


def _pick_chapters(
    story_id: str,
    *,
    mode: str,
    sample: int,
    from_chapter: int = 0,
    to_chapter: int = 0,
) -> list[int]:
    with connect() as conn:
        if from_chapter and to_chapter:
            rows = conn.execute(
                """
                SELECT chapter_number FROM chapters
                WHERE story_id = %s AND is_polished
                  AND chapter_number BETWEEN %s AND %s
                ORDER BY chapter_number
                """,
                (story_id, from_chapter, to_chapter),
            ).fetchall()
            nums = [int(r["chapter_number"]) for r in rows]
            return nums[:sample] if len(nums) > sample else nums

        order = "DESC" if mode == "recent" else "ASC"
        rows = conn.execute(
            f"""
            SELECT chapter_number FROM chapters
            WHERE story_id = %s AND is_polished
            ORDER BY chapter_number {order}
            LIMIT %s
            """,
            (story_id, sample),
        ).fetchall()
    nums = [int(r["chapter_number"]) for r in rows]
    return sorted(nums)


def _issue_bucket(issue: str) -> str:
    base = issue.split(":")[0].split("`")[0].strip()
    if base.startswith("term/name drift"):
        return "term_name_drift"
    if base.startswith("term_alignment"):
        return "term_alignment"
    if base.startswith("judge"):
        return "judge"
    if base.startswith("register drift"):
        return "register_drift"
    if base.startswith("dialogue register"):
        return "dialogue_register"
    return base


def audit_case(case: dict[str, Any], *, sample: int) -> CaseSummary:
    ctx = load_story_context(case["story_id"])
    slug = ""
    with connect() as conn:
        meta = conn.execute("SELECT metadata FROM stories WHERE id=%s", (case["story_id"],)).fetchone()
        if meta:
            m = meta["metadata"] or {}
            if isinstance(m, str):
                m = json.loads(m)
            slug = str(m.get("slug") or "")

    char_map_path = ""
    if case.get("use_char_map", True):
        char_map_path = find_char_map_file(story_id=case["story_id"], slug=slug)

    memory_dir = ctx.story_memory_dir if case.get("use_story_memory", True) else ""

    chapters = _pick_chapters(
        case["story_id"],
        mode=str(case.get("chapter_mode") or "recent"),
        sample=sample,
        from_chapter=int(case.get("from_chapter") or 0),
        to_chapter=int(case.get("to_chapter") or 0),
    )

    summary = CaseSummary(
        case_id=str(case["case_id"]),
        label=str(case["label"]),
        story_id=case["story_id"],
        chapters_sampled=len(chapters),
        chapter_numbers=chapters,
        context={
            "genre": ctx.genre,
            "source": ctx.source_code,
            "lang": ctx.language,
            "char_map_entries": ctx.char_map_entries,
            "char_map_updated_to": ctx.char_map_updated_to,
            "char_map_pronoun_conflicts": ctx.char_map_pronoun_conflicts,
            "glossary_terms": ctx.glossary_terms if case.get("use_story_memory", True) else 0,
            "use_char_map": bool(case.get("use_char_map", True)),
            "use_story_memory": bool(case.get("use_story_memory", True)),
        },
    )

    han_scores: list[float] = []
    with connect() as conn:
        for ch_num in chapters:
            row = conn.execute(
                """
                SELECT polished_text_content, raw_text_content, raw_language
                FROM chapters
                WHERE story_id = %s AND chapter_number = %s
                """,
                (case["story_id"], ch_num),
            ).fetchone()
            text = (row["polished_text_content"] or "").strip()
            source = (row["raw_text_content"] or "").strip()
            if len(text) < 100:
                summary.issue_counts["no_polished_text"] = summary.issue_counts.get("no_polished_text", 0) + 1
                continue

            blocking, warnings = run_full_quality_check(
                text,
                genre=ctx.genre,
                char_map=char_map_path,
                story_id="" if not case.get("use_story_memory", True) else case["story_id"],
                slug="" if not case.get("use_story_memory", True) else slug,
                story_memory_dir=memory_dir,
                source_text=source,
                source_language=str(row["raw_language"] or ctx.language or ""),
            )
            han_scores.append(float(_count_wrong_pronouns(text)))

            if blocking:
                summary.blocking_chapters += 1
            elif warnings:
                summary.warning_chapters += 1
            else:
                summary.clean_chapters += 1

            for issue in blocking + warnings:
                bucket = _issue_bucket(issue)
                summary.issue_counts[bucket] = summary.issue_counts.get(bucket, 0) + 1

            if (blocking or warnings) and len(summary.sample_issues) < 4:
                summary.sample_issues.append({
                    "chapter": ch_num,
                    "blocking": blocking[:4],
                    "warnings": warnings[:4],
                })

    summary.avg_narrative_han = round(sum(han_scores) / len(han_scores), 2) if han_scores else 0.0
    return summary


def print_report(summaries: list[CaseSummary]) -> None:
    print("\n=== CONTEXT QUALITY MATRIX ===\n")
    hdr = f"{'case':<22} {'ch':>3} {'blk':>3} {'wrn':>3} {'ok':>3} {'hắn_n':>5}  top issues"
    print(hdr)
    print("-" * len(hdr))
    for s in summaries:
        top = sorted(s.issue_counts.items(), key=lambda x: -x[1])[:3]
        top_s = ", ".join(f"{k}:{v}" for k, v in top) or "-"
        print(
            f"{s.case_id:<22} {s.chapters_sampled:>3} {s.blocking_chapters:>3} "
            f"{s.warning_chapters:>3} {s.clean_chapters:>3} {s.avg_narrative_han:>5.1f}  {top_s}"
        )

    print("\n=== CONTEXT SNAPSHOT ===\n")
    for s in summaries:
        c = s.context
        print(
            f"[{s.case_id}] {s.label}\n"
            f"  genre={c.get('genre')} src={c.get('source')} "
            f"cm_entries={c.get('char_map_entries')} cm_conflicts={c.get('char_map_pronoun_conflicts')} "
            f"glossary={c.get('glossary_terms')} "
            f"char_map={'on' if c.get('use_char_map') else 'OFF'} "
            f"memory={'on' if c.get('use_story_memory') else 'OFF'}\n"
            f"  chapters={s.chapter_numbers}"
        )
        for sample in s.sample_issues[:2]:
            print(f"    ch{sample['chapter']:04d} block={sample['blocking']} warn={sample['warnings']}")

    # Paired ablation hints
    by_story: dict[str, list[CaseSummary]] = {}
    for s in summaries:
        by_story.setdefault(s.story_id, []).append(s)

    print("\n=== ABLATION DELTA (same story, different context) ===\n")
    for sid, group in by_story.items():
        if len(group) < 2:
            continue
        base = group[0]
        for other in group[1:]:
            blk_delta = other.blocking_chapters - base.blocking_chapters
            han_delta = other.avg_narrative_han - base.avg_narrative_han
            print(
                f"  {base.case_id} → {other.case_id}: "
                f"blocking Δ{blk_delta:+d}, narrative_hắn Δ{han_delta:+.1f}"
            )


def main() -> None:
    parser = argparse.ArgumentParser(description="Verify quality across char-map/glossary matrix")
    parser.add_argument("--sample", type=int, default=6, help="Chapters per case (default 6)")
    parser.add_argument("--json", action="store_true", help="Print JSON only")
    args = parser.parse_args()

    summaries = [audit_case(case, sample=args.sample) for case in MATRIX_CASES]
    if args.json:
        print(json.dumps([asdict(s) for s in summaries], ensure_ascii=False, indent=2))
        return
    print_report(summaries)


if __name__ == "__main__":
    main()
