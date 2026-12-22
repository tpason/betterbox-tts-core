#!/usr/bin/env python3
"""Generic quality ratchet — improve forward, then backfill earlier chapters.

No external reference required (DocLN is optional). Works for any story:

  1. Measure polished chapter N (soft_voice + quality issues)
  2. Persist learnings → quality_catchup.json (+ promote glossary)
  3. Grow soft-voice surfaces from recurring stiff phrases (same story window)
  4. Deterministic mop chapter N
  5. **Catchup mop** chapters ``catchup_from`` … N-1 so early chapters get
     the same fixes discovered later

Philosophy: first pass may be mediocre; each chapter teaches the system;
later chapters are better; then we revisit early chapters with the new mop.

Usage:
  # After saving ch5 — learn from ch5, mop ch5, backfill ch1–4
  viterbox/venv/bin/python scripts/story_pipeline/quality_ratchet.py \\
    --story-id <uuid> --chapter 5 --write --apply-mop --catchup-from 1

  # Batch: ratchet each chapter in range (forward), catchup once at end
  viterbox/venv/bin/python scripts/story_pipeline/quality_ratchet.py \\
    --story-id <uuid> --from-chapter 1 --to-chapter 5 --write --apply-mop

  # Optional DocLN plugin (Regressor only, when reference exists)
  ... --with-docln-curriculum
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = Path(__file__).resolve().parent
for path in (ROOT, SCRIPT_DIR, ROOT / "story_db"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from soft_edit_improve_loop import (  # noqa: E402
    append_surfaces,
    candidates_from_counts,
    existing_surface_froms,
    scan_stiff_phrases,
)
from soft_voice import (  # noqa: E402
    apply_post_polish_deterministic_fixes,
    load_soft_voice_pack,
    soft_voice_quality_issues,
)

LOG_PATH = Path(os.environ.get("LOG_DIR", "/tmp/betterbox-regressor")) / "quality_ratchet.jsonl"


def _load_chapter_row(story_id: str, chapter: int) -> dict[str, Any] | None:
    from story_db.story_pipeline_db.db import connect

    with connect() as c:
        return c.execute(
            """
            SELECT id, chapter_number, polished_text_content, raw_text_content,
                   quality_status
            FROM chapters
            WHERE story_id=%s::uuid AND chapter_number=%s
            """,
            (story_id, chapter),
        ).fetchone()


def _story_meta(story_id: str) -> tuple[str, str]:
    from story_db.story_pipeline_db import repository as repo

    story = repo.get_story_by_id(story_id) or {}
    meta = story.get("metadata") or {}
    slug = str(meta.get("slug") or story.get("slug") or story_id)
    genre = str(meta.get("genre") or meta.get("inferred_genre") or "").strip()
    return slug, genre


def _mop_chapter(
    story_id: str,
    chapter: int,
    *,
    genre: str,
    slug: str,
    dry_run: bool,
) -> dict[str, Any]:
    from chapter_save_guard import SaveGateError, commit_guarded_chapter_outputs
    from check_translation_quality import dedupe_polished_repeats
    from polish_chapter_texts_ollama import clean_for_audiobook_tts
    from soft_voice import apply_monologue_quote_fixes

    row = _load_chapter_row(story_id, chapter)
    if not row or not (row.get("polished_text_content") or "").strip():
        return {"chapter": chapter, "ok": False, "error": "no_polished"}
    before = row["polished_text_content"]
    text = clean_for_audiobook_tts(before).strip()
    text, corr = apply_post_polish_deterministic_fixes(text, genre=genre)
    text, mono = apply_monologue_quote_fixes(text, genre=genre)
    text, nd = dedupe_polished_repeats(text)
    issues_after = soft_voice_quality_issues(text, genre=genre)
    out: dict[str, Any] = {
        "chapter": chapter,
        "ok": True,
        "changed": text != before,
        "corr": corr,
        "mono": mono,
        "dedupe": nd,
        "soft_after": [i for i in issues_after if not str(i).startswith("stiff_style")][:8],
    }
    if dry_run or text == before:
        return out
    import argparse

    gate = argparse.Namespace(
        ollama_url=os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434"),
        llm_judge=os.environ.get("NOVEL_SAVE_LLM_JUDGE", "warn"),
        # soft-save forces warn judge — disable when mop asks for off
        pilot_soft_save=os.environ.get("NOVEL_SAVE_LLM_JUDGE", "warn").strip().lower()
        not in {"off", "0", "false", "no"},
        story_memory_dir="",
    )
    try:
        commit_guarded_chapter_outputs(
            str(row["id"]),
            polished_text=text,
            verify_kwargs={
                "source_text": row.get("raw_text_content") or "",
                "genre": genre,
                "story_id": story_id,
                "slug": slug,
                "char_map": "",
                "source_language": "en",
                "story_memory_dir": "",
                "args": gate,
                "novel_engine": False,
            },
        )
    except SaveGateError as exc:
        out["ok"] = False
        out["error"] = "save_blocked"
        out["blocking"] = list(exc.blocking)
    return out


def ratchet_chapter(
    story_id: str,
    chapter: int,
    *,
    genre: str,
    slug: str,
    write: bool,
    apply_mop: bool,
    catchup_from: int,
    learn_window: int,
    min_phrase_count: int,
) -> dict[str, Any]:
    from check_translation_quality import run_full_quality_check
    from quality_catchup import persist_quality_learnings

    row = _load_chapter_row(story_id, chapter)
    record: dict[str, Any] = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "story_id": story_id,
        "chapter": chapter,
        "genre": genre,
    }
    if not row or not (row.get("polished_text_content") or "").strip():
        record["error"] = "no_polished"
        return record

    text = row["polished_text_content"]
    soft = soft_voice_quality_issues(text, genre=genre)
    blocking, warnings = run_full_quality_check(text, genre=genre, source_language="en")
    record["soft_issues"] = soft[:16]
    record["blocking"] = blocking[:12]
    record["warnings"] = warnings[:8]

    # 1) Persist catchup learnings (prompt/glossary for future translates)
    n_learn = persist_quality_learnings(
        story_id=story_id,
        slug=slug,
        genre=genre,
        chapter_number=chapter,
        issues=list(blocking) + list(soft),
    )
    record["catchup_learnings"] = n_learn

    # 2) Grow surfaces from stiff phrases in recent window (incl. this chapter)
    load_soft_voice_pack.cache_clear()
    existing = existing_surface_froms()
    window_from = max(1, chapter - max(0, learn_window - 1))
    texts: list[str] = []
    for ch in range(window_from, chapter + 1):
        r = _load_chapter_row(story_id, ch)
        if r and (r.get("polished_text_content") or "").strip():
            texts.append(r["polished_text_content"])
    counts, display = scan_stiff_phrases(texts, existing=existing)
    proposed = candidates_from_counts(
        counts, display, min_count=min_phrase_count, existing=existing
    )
    record["surfaces_proposed"] = len(proposed)
    added_rows: list[dict[str, str]] = []
    if proposed and write:
        added_rows = append_surfaces(proposed)
        load_soft_voice_pack.cache_clear()
    record["surfaces_added"] = len(added_rows)

    # 3) Mop current chapter
    if apply_mop:
        record["mop_current"] = _mop_chapter(
            story_id, chapter, genre=genre, slug=slug, dry_run=False
        )

    # 4) Catchup earlier chapters with *updated* pack
    catchup_results: list[dict[str, Any]] = []
    if apply_mop and catchup_from > 0 and catchup_from < chapter:
        for ch in range(catchup_from, chapter):
            catchup_results.append(
                _mop_chapter(story_id, ch, genre=genre, slug=slug, dry_run=False)
            )
        record["catchup"] = {
            "from": catchup_from,
            "to": chapter - 1,
            "changed": sum(1 for r in catchup_results if r.get("changed")),
            "blocked": sum(1 for r in catchup_results if not r.get("ok")),
        }

    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    with LOG_PATH.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")

    print(
        f"[ch{chapter}] learn={n_learn} surfaces+={len(added_rows)} "
        f"mop={record.get('mop_current', {}).get('changed', '-')} "
        f"catchup_changed={record.get('catchup', {}).get('changed', 0)}",
        flush=True,
    )
    return record


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--story-id", required=True)
    p.add_argument("--chapter", type=int, default=0)
    p.add_argument("--from-chapter", type=int, default=0)
    p.add_argument("--to-chapter", type=int, default=0)
    p.add_argument("--genre", default="", help="Override; default from story metadata")
    p.add_argument("--write", action="store_true", help="Append soft-voice surfaces")
    p.add_argument("--apply-mop", action="store_true", help="Write mopped text to DB")
    p.add_argument(
        "--catchup-from",
        type=int,
        default=1,
        help="After mopping chapter N, re-mop catchup_from..N-1 (0=disable)",
    )
    p.add_argument(
        "--learn-window",
        type=int,
        default=10,
        help="Scan this many recent chapters for recurring stiff phrases",
    )
    p.add_argument("--min-phrase-count", type=int, default=2)
    p.add_argument(
        "--with-docln-curriculum",
        action="store_true",
        help="Optional: also run DocLN compare learn (only if reference exists)",
    )
    args = p.parse_args(argv)

    slug, genre_meta = _story_meta(args.story_id)
    genre = (args.genre or genre_meta or "korean_cultivation").strip()

    if args.chapter:
        chapters = [args.chapter]
    elif args.from_chapter and args.to_chapter:
        chapters = list(range(args.from_chapter, args.to_chapter + 1))
    else:
        p.error("Need --chapter N or --from-chapter/--to-chapter")

    # When batching: catchup only on the last chapter to avoid O(n²) mop storms
    batch = len(chapters) > 1
    results = []
    for i, ch in enumerate(chapters):
        is_last = i == len(chapters) - 1
        catchup_from = args.catchup_from if (not batch or is_last) else 0
        try:
            results.append(
                ratchet_chapter(
                    args.story_id,
                    ch,
                    genre=genre,
                    slug=slug,
                    write=bool(args.write),
                    apply_mop=bool(args.apply_mop),
                    catchup_from=catchup_from if bool(args.apply_mop) else 0,
                    learn_window=args.learn_window,
                    min_phrase_count=args.min_phrase_count,
                )
            )
        except Exception as exc:  # noqa: BLE001
            print(f"[ch{ch}] ERROR {type(exc).__name__}: {exc}", flush=True)
            results.append({"chapter": ch, "error": str(exc)})

        if args.with_docln_curriculum:
            try:
                from docln_quality_curriculum import learn_chapter

                learn_chapter(
                    ch,
                    story_id=args.story_id,
                    genre=genre,
                    write=bool(args.write),
                    apply_mop=False,  # mop already done by ratchet
                    pairwise_quick=True,
                    model=os.environ.get("POLISH_VI_MODEL", "qwen3:14b"),
                    ollama_url=os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434"),
                    timeout=180,
                    refresh_docln=False,
                    max_pairs=4,
                )
            except Exception as exc:  # noqa: BLE001
                print(f"[ch{ch}] docln plugin skip: {exc}", flush=True)

    n_ok = sum(1 for r in results if not r.get("error"))
    print(f"[DONE] ratchet {n_ok}/{len(chapters)} → {LOG_PATH}", flush=True)
    return 0 if n_ok == len(chapters) else 1


if __name__ == "__main__":
    raise SystemExit(main())
