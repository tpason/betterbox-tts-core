#!/usr/bin/env python3
"""Mop overused rough pronouns (mày/tao) on polished Regressor chapters.

1) Deterministic: Mày mày / Tao tao artifacts
2) Optional LLM term-fix on high-density chapters (friend/mentor mis-register)

Bulk-safe: does not retranslate / wipe.

Usage:
  viterbox/venv/bin/python scripts/story_pipeline/mop_rough_pronouns.py
  APPLY=1 LLM=1 viterbox/venv/bin/python scripts/story_pipeline/mop_rough_pronouns.py \\
    --from-chapter 1 --to-chapter 40
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = Path(__file__).resolve().parent
for p in (str(ROOT), str(SCRIPT_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from genre_prompts import find_char_map_file, resolve_genre_from_context
from soft_voice import (
    apply_rough_pronoun_artifact_fixes,
    count_rough_pronouns,
)
from relation_pronoun_matrix import (
    find_forbidden_pronoun_violations,
    merge_seed_and_override,
    relevant_relations,
)
from story_db.story_pipeline_db import repository as repo
from story_db.story_pipeline_db.db import connect

STORY_ID = "1a1af87a-e85e-476f-87b7-1aeac2dadb1d"
DEFAULT_THRESHOLD = int(os.environ.get("ROUGH_PRONOUN_OVERUSE", "12") or "12")
# GalTransl-style: mentor/office pairs with any rough pronoun → mop even under density threshold
RELATION_ROUGH_MIN = int(os.environ.get("RELATION_ROUGH_MIN", "1") or "1")


def save_artifact_polish(chapter_id: str, polished: str) -> None:
    """Persist deterministic mop fixes and invalidate stale audio (Codex audio-safety)."""
    text = (polished or "").strip()
    if not text:
        raise ValueError("refusing empty polished_text_content")
    repo.update_chapter_text_outputs(
        str(chapter_id),
        polished_text_content=text,
        clear_audio=True,
        quality_status="pending_audit",
    )


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--story-id", default=STORY_ID)
    ap.add_argument("--from-chapter", type=int, default=1)
    ap.add_argument("--to-chapter", type=int, default=50)
    ap.add_argument("--apply", action="store_true", default=os.environ.get("APPLY") == "1")
    ap.add_argument("--llm", action="store_true", default=os.environ.get("LLM") == "1")
    ap.add_argument("--threshold", type=int, default=DEFAULT_THRESHOLD)
    ap.add_argument("--ollama-url", default=os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434"))
    ap.add_argument("--num-ctx", type=int, default=16384)
    ap.add_argument("--timeout", type=int, default=600)
    args = ap.parse_args()

    overuse: list[tuple[int, int, int]] = []
    relation_hits: list[tuple[int, int, int, str]] = []
    artifact_writes = 0
    matrix = merge_seed_and_override(genre="korean_cultivation", story_id=args.story_id)

    with connect() as conn:
        rows = conn.execute(
            """
            SELECT id, chapter_number, polished_text_content, raw_text_content, quality_status
            FROM chapters
            WHERE story_id = %s::uuid
              AND chapter_number BETWEEN %s AND %s
              AND is_polished = TRUE
              AND polished_text_content IS NOT NULL
            ORDER BY chapter_number
            """,
            (args.story_id, args.from_chapter, args.to_chapter),
        ).fetchall()

        for row in rows:
            ch = int(row["chapter_number"])
            text = row["polished_text_content"] or ""
            may_n, tao_n = count_rough_pronouns(text)
            fixed, corr = apply_rough_pronoun_artifact_fixes(text)
            if corr:
                print(f"[ARTIFACT] ch{ch}: {corr}")
                if args.apply and fixed != text and fixed.strip():
                    save_artifact_polish(str(row["id"]), fixed)
                    artifact_writes += 1
                    text = fixed
                    may_n, tao_n = count_rough_pronouns(text)
            if may_n + tao_n >= args.threshold:
                overuse.append((ch, may_n, tao_n))
                print(f"[OVERUSE] ch{ch}: mày={may_n} tao={tao_n}")
            elif matrix.entries and (may_n + tao_n) >= RELATION_ROUGH_MIN:
                active = relevant_relations(matrix, text)
                viol = find_forbidden_pronoun_violations(text, active)
                rough_viol = [v for v in viol if v.startswith("relation_rough_pronoun:")]
                if rough_viol:
                    reason = rough_viol[0]
                    relation_hits.append((ch, may_n, tao_n, reason))
                    overuse.append((ch, may_n, tao_n))
                    print(f"[RELATION] ch{ch}: mày={may_n} tao={tao_n} {reason}")

    print(
        f"[SUMMARY] scanned={len(rows)} artifact_writes={artifact_writes} "
        f"overuse_chapters={len(overuse)} relation_hits={len(relation_hits)} "
        f"threshold={args.threshold}"
    )

    if not args.llm or not overuse:
        if overuse and not args.llm:
            print("[HINT] re-run with --llm --apply to term-fix overuse chapters")
        return 0

    from chapter_save_guard import SaveGateError, commit_guarded_chapter_outputs
    from term_fix_pass import resolve_quality_genre, run_term_fix_pass

    story = repo.get_story_by_id(args.story_id)
    if not story:
        print(f"[ERR] story not found: {args.story_id}")
        return 1
    slug = str(story.get("slug") or "")
    char_map = find_char_map_file(story_id=args.story_id, slug=slug) or ""
    genre = resolve_genre_from_context(
        str(story.get("category") or ""),
        raw_language=str(story.get("language") or "en"),
        source_code=str(story.get("source_code") or ""),
        char_map_file=char_map,
        title=str(story.get("title") or ""),
    )
    quality_genre = resolve_quality_genre(genre, char_map, story_id=args.story_id) or "korean_cultivation"
    fix_args = argparse.Namespace(
        ollama_url=args.ollama_url,
        num_ctx=args.num_ctx,
        timeout=args.timeout,
        term_fix_max_chars=3200,
        term_fix_story_memory_max_chars=1200,
        vi_model="qwen3:14b",
        model="qwen3:14b",
        retries=3,
        keep_alive="30m",
        min_output_ratio=0.70,
        story_memory_dir="",
        deterministic_only=False,
    )
    gate_args = argparse.Namespace(
        llm_judge="warn",
        quality_gate="warn",
        pilot_soft_save=True,
    )

    overuse_set = {c for c, _, _ in overuse}
    fixed_count = 0
    # Re-read after artifact writes
    with connect() as conn:
        fresh = {
            int(r["chapter_number"]): r
            for r in conn.execute(
                """
                SELECT id, chapter_number, polished_text_content, raw_text_content
                FROM chapters
                WHERE story_id = %s::uuid
                  AND chapter_number = ANY(%s)
                """,
                (args.story_id, list(overuse_set)),
            ).fetchall()
        }

    for ch, may0, tao0 in overuse:
        row = fresh.get(ch)
        if not row:
            continue
        text = (row["polished_text_content"] or "").strip()
        if not text:
            continue
        may_n, tao_n = count_rough_pronouns(text)
        print(f"[LLM] ch{ch} term-fix (mày={may_n} tao={tao_n}) …")
        if not args.apply:
            print(f"[LLM] ch{ch} dry-run")
            continue
        fixed = run_term_fix_pass(
            text,
            fix_args,
            genre=quality_genre,
            char_map_file=char_map,
            story_id=args.story_id,
            story_slug=slug,
            current_chapter=ch,
            source_text=str(row.get("raw_text_content") or ""),
            log=print,
        )
        if fixed.strip() == text:
            print(f"[LLM] ch{ch} unchanged")
            continue
        try:
            commit_guarded_chapter_outputs(
                str(row["id"]),
                polished_text=fixed.strip(),
                clear_audio=True,
                verify_kwargs={
                    "genre": quality_genre,
                    "story_id": args.story_id,
                    "slug": slug,
                    "char_map": char_map,
                    "source_language": str(story.get("language") or "en"),
                    "story_memory_dir": "",
                    "args": gate_args,
                    "novel_engine": False,
                },
            )
            may2, tao2 = count_rough_pronouns(fixed)
            print(f"[LLM] ch{ch} saved mày {may_n}→{may2} tao {tao_n}→{tao2}")
            fixed_count += 1
        except SaveGateError as exc:
            print(f"[LLM] ch{ch} save blocked: {', '.join(getattr(exc, 'blocking', [str(exc)]))}")

    print(f"[DONE] llm_fixed={fixed_count}/{len(overuse)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
