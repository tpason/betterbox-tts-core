#!/usr/bin/env python3
"""CLI runner for the multi-pass novel translation pipeline.

Usage examples:

  # Translate chapter 543 of Vĩnh Thoái Hiệp Sĩ (dry-run, print output only)
  python scripts/story_pipeline/run_novel_translation.py \
    --story-title "Vĩnh Thoái Hiệp Sĩ" --chapter 543

  # Save to DB
  python scripts/story_pipeline/run_novel_translation.py \
    --story-title "Vĩnh Thoái Hiệp Sĩ" --chapter 543 --save

  # Skip polish for faster debugging
  python scripts/story_pipeline/run_novel_translation.py \
    --story-title "Vĩnh Thoái Hiệp Sĩ" --chapter 543 --skip-polish --skip-final-qa

  # Bounded smoke test: run only the first chunk, never save partial output
  python scripts/story_pipeline/run_novel_translation.py \
    --story-title "Vĩnh Thoái Hiệp Sĩ" --chapter 543 --max-chunks 1

  # Use a different model
  python scripts/story_pipeline/run_novel_translation.py \
    --story-id <uuid> --chapter 543 --model qwen3:30b
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from story_db.story_pipeline_db import db, repository as repo
from scripts.story_pipeline.novel_translation.pipeline import PipelineConfig, translate_chapter
from scripts.story_pipeline.genre_prompts import detect_genre, load_char_map
from scripts.story_pipeline.chapter_save_guard import SaveGateError, commit_guarded_chapter_outputs
from scripts.story_pipeline.polish_chapter_texts_ollama import clean_for_audiobook_tts

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    stream=sys.stderr,
)
log = logging.getLogger(__name__)

STORY_MEMORY_ROOT = ROOT / "story_data" / "story_memory"
DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434"
DEFAULT_MODEL = "qwen3:14b"


def _find_story(title: str | None, story_id: str | None) -> dict:
    if story_id:
        with db.connect() as conn:
            with conn.cursor(row_factory=__import__("psycopg").rows.dict_row) as cur:
                cur.execute(
                    "SELECT * FROM stories WHERE id = %s OR source_story_id = %s LIMIT 1",
                    (story_id, story_id),
                )
                row = cur.fetchone()
        if not row:
            sys.exit(f"[ERROR] story_id not found: {story_id}")
        return dict(row)
    if title:
        stories = repo.find_stories(title_contains=title, limit=1)
        if not stories:
            sys.exit(f"[ERROR] no story found matching: {title!r}")
        return stories[0]
    sys.exit("[ERROR] --story-title or --story-id required")


def _find_memory_dir(story: dict) -> Path | None:
    sid = str(story.get("source_story_id") or story.get("id") or "")
    title = story.get("title") or story.get("display_title") or ""
    # Normalize slug from title
    import re
    slug_part = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:40]
    candidates = [
        STORY_MEMORY_ROOT / f"{sid}-{slug_part}",
        STORY_MEMORY_ROOT / sid,
    ]
    # Also scan for any dir starting with sid
    if STORY_MEMORY_ROOT.exists():
        for d in STORY_MEMORY_ROOT.iterdir():
            if d.is_dir() and (d.name.startswith(sid) or slug_part in d.name):
                candidates.insert(0, d)
    for c in candidates:
        if c.exists():
            return c
    return None


def _fetch_chapter(story_id: str, chapter_number: int) -> dict:
    with db.connect() as conn:
        with conn.cursor(row_factory=__import__("psycopg").rows.dict_row) as cur:
            cur.execute(
                """SELECT id, chapter_number, raw_text_content, polished_text_content,
                          is_translated, is_polished,
                          coalesce(nullif(raw_language,''), '') AS raw_language
                   FROM chapters WHERE story_id = %s AND chapter_number = %s LIMIT 1""",
                (story_id, chapter_number),
            )
            row = cur.fetchone()
    if not row:
        sys.exit(f"[ERROR] chapter {chapter_number} not found for story {story_id}")
    return dict(row)


def _detect_story_genre(story: dict, char_map_raw: str) -> str:
    from scripts.story_pipeline.genre_prompts import resolve_genre_from_context
    from scripts.story_pipeline.novel_translation.story_contract import (
        load_story_contract_file,
    )

    # Contract genre_hint wins over stale/wrong DB metadata (EN LitRPG canary).
    sid = str(story.get("id") or "").strip()
    if sid:
        contract = load_story_contract_file(sid)
        hint = str(getattr(contract, "genre_hint", "") or "").strip() if contract else ""
        if hint:
            return hint

    meta = story.get("metadata") or {}
    if meta.get("genre"):
        return str(meta["genre"])
    category = story.get("category") or story.get("primary_category_id") or ""
    source_code = story.get("source_code") or ""
    language = story.get("language") or ""
    return resolve_genre_from_context(
        category=str(category),
        raw_language=str(language),
        source_code=str(source_code),
        char_map=char_map_raw,
        title=str(story.get("title") or story.get("display_title") or ""),
        description=str(
            meta.get("source_description")
            or meta.get("original_description_before_vi_translate")
            or story.get("description")
            or ""
        ),
    ) or "western_fantasy"


def main() -> None:
    parser = argparse.ArgumentParser(description="Multi-pass novel translation pipeline")
    parser.add_argument("--story-title", default="")
    parser.add_argument("--story-id", default="")
    parser.add_argument("--chapter", type=int, required=True)
    parser.add_argument("--ollama-url", default=DEFAULT_OLLAMA_URL)
    parser.add_argument("--model", default=DEFAULT_MODEL,
                        help="Default model when translate/polish not set")
    parser.add_argument(
        "--translate-model",
        default="",
        help="Ollama tag for translate stage (default: --model)",
    )
    parser.add_argument(
        "--polish-model",
        default="",
        help="Ollama tag for polish/TAR/voice (default: --model). "
        "Split from translate on 16GB GPUs — pipeline unloads between stages.",
    )
    parser.add_argument("--save", action="store_true", help="Write polished output to DB")
    parser.add_argument("--skip-polish", action="store_true")
    parser.add_argument("--skip-final-qa", action="store_true")
    parser.add_argument("--genre", default="", help="Override genre detection (e.g. western_fantasy)")
    parser.add_argument(
        "--chunk-size",
        type=int,
        default=int(os.environ.get("NOVEL_CHUNK_SIZE", "1800") or 1800),
        help="Chars per segment chunk (default 1800; env NOVEL_CHUNK_SIZE). "
        "Tune 2200 after fast-profile bench if completeness stays OK.",
    )
    parser.add_argument(
        "--profile",
        default=os.environ.get("NOVEL_PIPELINE_PROFILE", ""),
        help="Named profile: fast|spine|sbp|rlp|full. Empty = inherit env only "
        "(gated fleet passes --profile fast). Env: NOVEL_PIPELINE_PROFILE",
    )
    parser.add_argument("--max-chunks", type=int, default=0,
                        help="Debug only: process at most N chunks; partial output cannot be saved")
    parser.add_argument("--verbose", "-v", action="store_true")
    args = parser.parse_args()

    if args.save and args.max_chunks > 0:
        sys.exit("[ERROR] --save is not allowed with --max-chunks partial runs")

    if args.verbose:
        logging.getLogger().setLevel(logging.DEBUG)

    # Resolve story
    story = _find_story(args.story_title or None, args.story_id or None)
    story_id = str(story["id"])
    title = story.get("display_title") or story.get("title") or story_id
    log.info("[STORY] %s (id=%s)", title, story_id)

    # Load char_map from DB metadata (legacy raw text)
    meta = story.get("metadata") or {}
    char_map_raw = meta.get("char_map_content") or ""
    genre = args.genre or _detect_story_genre(story, char_map_raw)
    log.info("[GENRE] %s", genre)

    # Find story_memory directory
    memory_dir = _find_memory_dir(story)
    log.info("[MEMORY] %s", memory_dir or "(not found)")

    # Fetch chapter
    chapter = _fetch_chapter(story_id, args.chapter)
    raw_text = chapter.get("raw_text_content") or ""
    if not raw_text:
        sys.exit(f"[ERROR] chapter {args.chapter} has no raw_text_content")
    chapter_lang = str(chapter.get("raw_language") or "").strip().lower()
    story_lang = str(story.get("language") or "").strip().lower()
    source_language = chapter_lang or story_lang or "en"
    # Novel engine is for non-VI source. VI chapters belong on polish_worker / repolish.
    if source_language in {"vi", "vn", "vietnamese"} and not os.environ.get(
        "NOVEL_ALLOW_VI_RAW", ""
    ).strip():
        sys.exit(
            f"[ERROR] chapter {args.chapter} raw_language={source_language!r} — "
            "use polish_worker/repolish for VI; set NOVEL_ALLOW_VI_RAW=1 to override"
        )
    log.info(
        "[CHAPTER] %d — raw %d chars lang=%s",
        args.chapter,
        len(raw_text),
        source_language,
    )

    # Build slug (best effort)
    import re
    slug = str(story.get("source_story_id") or "")
    if not slug:
        slug = re.sub(r"[^a-z0-9-]+", "-", title.lower()).strip("-")

    # Pipeline config (+ optional named profile: fleet=fast, ship=sbp)
    from novel_translation.spine_profile import (
        apply_named_profile_env,
        apply_spine_env_to_config,
        log_active_profile,
    )

    if (args.profile or "").strip():
        apply_named_profile_env(args.profile, clear_first=True)

    cfg = PipelineConfig(
        ollama_url=args.ollama_url,
        model=args.model,
        translate_model=(args.translate_model or "").strip(),
        polish_model=(args.polish_model or "").strip(),
        skip_polish=args.skip_polish,
        skip_final_qa=args.skip_final_qa,
        chunk_size=args.chunk_size,
        max_chunks=args.max_chunks,
        source_language=source_language,
    )
    apply_spine_env_to_config(cfg)
    if args.skip_polish:
        cfg.skip_polish = True
    if args.skip_final_qa:
        cfg.skip_final_qa = True
    try:
        log_active_profile(cfg)
    except Exception:  # noqa: BLE001
        pass
    if cfg.uses_split_models:
        log.info(
            "[MODELS] translate=%s polish=%s (unload between stages)",
            cfg.translate_model,
            cfg.polish_model,
        )

    # Run pipeline
    log.info("[RUN] starting pipeline…")
    result = translate_chapter(
        source_text=raw_text,
        story_id=story_id,
        slug=slug,
        genre=genre,
        chapter_number=args.chapter,
        memory_dir=memory_dir,
        char_map_raw=char_map_raw,
        cfg=cfg,
    )

    # Report
    print("\n" + "=" * 60)
    print(f"PIPELINE RESULT — ch{args.chapter} — {title}")
    print("=" * 60)
    print(f"success:      {result.success}")
    print(f"partial:      {'YES' if result.is_partial else 'no'}")
    print(f"elapsed:      {result.total_elapsed_s:.1f}s")
    print(f"chunks:       {len(result.chunk_results)}")
    total_violations = sum(len(cr.qa_report.violations) for cr in result.chunk_results)
    blocking_chunks = sum(1 for cr in result.chunk_results if cr.qa_report.has_blocking_issues)
    print(f"violations:   {total_violations}")
    print(f"chunk_blocks: {blocking_chunks}")
    if result.final_quality_blocking:
        print(f"final_blocking: {', '.join(result.final_quality_blocking)}")
    if result.final_quality_warnings:
        print(f"final_warnings: {', '.join(result.final_quality_warnings)}")
    if result.error:
        print(f"error:        {result.error}")
    if result.final_qa:
        print(f"final_qa:     {result.final_qa.verdict} ({len(result.final_qa.violations)} issues)")
        if result.final_qa.violations:
            for v in result.final_qa.violations:
                print(f"  [{v.severity}] {v.type} @ {v.location}: {v.description[:80]}")
    if result.needs_review:
        print("needs_review: YES — human check recommended")

    print("\n--- POLISHED OUTPUT ---")
    print(result.polished_text or "(empty)")

    # Per-chunk diagnostics
    if args.verbose:
        print("\n--- CHUNK DETAILS ---")
        for cr in result.chunk_results:
            print(f"\n{cr.chunk_id} (risk={cr.qa_report.chunk_id}):")
            if cr.qa_report.violations:
                for v in cr.qa_report.violations:
                    print(f"  violation [{v.type}] {v.line_id}: {v.reason[:60]}")
            if cr.polish_warnings:
                print(f"  polish warnings: {cr.polish_warnings}")

    # Save to DB if requested (must pass chapter_save_guard)
    if args.save:
        from scripts.story_pipeline.pilot_soft_save import pilot_soft_save_enabled

        # Soft-save: allow persist when chapter-level checks pass even if per-chunk
        # QA left success=False (ch2 attempt1 was eligible but skipped here).
        can_save = bool(result.polished_text) and (
            result.save_eligible if pilot_soft_save_enabled() else result.success
        )
        if not can_save:
            log.warning(
                "[SAVE] skipped — pipeline not eligible (success=%s save_eligible=%s)",
                result.success,
                result.save_eligible,
            )
            sys.exit(1)
        # Reader/TTS clean can flatten ‘…’ → "…" and re-trigger monologue_misquote.
        # Re-mop + dedupe after clean so save gate matches FINAL_QUALITY.
        polished = clean_for_audiobook_tts(result.polished_text).strip()
        translated = clean_for_audiobook_tts(result.translated_text or "").strip()
        try:
            from soft_voice import (
                apply_monologue_quote_fixes,
                apply_post_polish_deterministic_fixes,
            )
            from check_translation_quality import dedupe_polished_repeats

            polished, corr = apply_post_polish_deterministic_fixes(
                polished, genre=genre, story_id=story_id
            )
            polished, mono_corr = apply_monologue_quote_fixes(polished, genre=genre)
            polished, n_dedupe = dedupe_polished_repeats(polished)
            if corr or mono_corr or n_dedupe:
                log.info(
                    "[SAVE] post-tts mop corr=%s mono=%s dedupe=%s",
                    corr,
                    mono_corr,
                    n_dedupe,
                )
        except Exception as exc:  # noqa: BLE001
            log.warning("[SAVE] post-tts mop skipped: %s", exc)
        # TTS quote normalize can newly expose EN dialogue residue; recover before gate.
        try:
            from novel_translation.en_block_recover import (
                find_large_en_blocks,
                recover_large_en_blocks,
            )

            src_lang = source_language or "en"
            pending = find_large_en_blocks(polished, src_lang)
            if pending:
                recovered, en_warn, n_en = recover_large_en_blocks(
                    polished,
                    source_language=src_lang,
                    genre=genre,
                    ollama_url=args.ollama_url,
                    model=args.model,
                    timeout=300,
                    num_ctx=min(int(os.environ.get("NUM_CTX", "8192") or 8192), 8192),
                )
                if en_warn:
                    log.warning("[SAVE] EN recover warnings=%s", en_warn)
                if n_en:
                    polished = recovered
                    log.info("[SAVE] EN recover replaced %d span(s) before gate", n_en)
                    from soft_voice import apply_post_polish_deterministic_fixes

                    polished, _ = apply_post_polish_deterministic_fixes(
                        polished, genre=genre, story_id=story_id
                    )
        except Exception as exc:  # noqa: BLE001
            log.warning("[SAVE] EN recover skipped: %s", exc)
        gate_args = argparse.Namespace(
            ollama_url=args.ollama_url,
            translate_model=args.model,
            judge_model=args.model,
            llm_judge=os.environ.get("NOVEL_SAVE_LLM_JUDGE", "warn"),
            story_memory_dir=str(memory_dir or ""),
        )
        chapter_id = str(chapter["id"])
        try:
            commit_guarded_chapter_outputs(
                chapter_id,
                polished_text=polished,
                translated_text=translated,
                clear_audio=os.environ.get("CLEAR_AUDIO_ON_SAVE", "").strip().lower()
                in {"1", "true", "yes", "on"},
                verify_kwargs={
                    "source_text": raw_text,
                    "genre": genre,
                    "story_id": story_id,
                    "slug": slug,
                    "char_map": char_map_raw,
                    "source_language": source_language or "en",
                    "story_memory_dir": str(memory_dir or ""),
                    "pipeline_result": result,
                    "args": gate_args,
                    "novel_engine": True,
                    "translated_text": translated,
                },
            )
        except SaveGateError as exc:
            log.error("[SAVE] blocked by save gate: %s", ", ".join(exc.blocking))
            sys.exit(2)
        log.info("[SAVE] chapter %d passed save gate — written to DB", args.chapter)
        # Soft-save may persist when result.success is False (per-chunk QA block).
        # Exit 0 after a successful write so bulk/gated does not treat save as failure.
        sys.exit(0)

    sys.exit(0 if result.success else 1)


if __name__ == "__main__":
    main()
