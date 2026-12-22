#!/usr/bin/env python3
"""Bridge polish_worker jobs → novel_translation.translate_chapter()."""
from __future__ import annotations

import argparse
import re
from pathlib import Path
from typing import Any

from story_db.story_pipeline_db import repository as repo

from novel_translation.pipeline import PipelineConfig, PipelineResult, translate_chapter
from ollama_context import cap_repair_hints, resolve_num_ctx, scale_novel_num_ctx

ROOT = Path(__file__).resolve().parents[2]
STORY_MEMORY_ROOT = ROOT / "story_data" / "story_memory"


def resolve_translation_engine(args: argparse.Namespace, raw_language: str) -> str:
    import os

    engine = (
        str(getattr(args, "translation_engine", "") or "").strip()
        or os.environ.get("POLISH_TRANSLATION_ENGINE", "auto")
        or "auto"
    ).lower()
    if engine == "auto":
        return "novel" if raw_language == "en" else "legacy"
    return engine


def find_memory_dir(story_id: str, slug: str, story_title: str = "") -> Path | None:
    slug_part = re.sub(r"[^a-z0-9]+", "-", (story_title or slug or "").lower()).strip("-")[:40]
    candidates = [
        STORY_MEMORY_ROOT / f"{story_id}-{slug_part}",
        STORY_MEMORY_ROOT / story_id,
    ]
    if STORY_MEMORY_ROOT.exists():
        for d in STORY_MEMORY_ROOT.iterdir():
            if d.is_dir() and (d.name.startswith(story_id) or (slug_part and slug_part in d.name)):
                candidates.insert(0, d)
    for c in candidates:
        if c.exists():
            return c
    return None


def fetch_context_tail(story_id: str, chapter_number: int, *, max_chars: int = 1000) -> str:
    """Tail from previous chapter — prefer polished VI for voice continuity."""
    if chapter_number <= 1:
        return ""
    row = repo.get_chapter_by_story_number(story_id, chapter_number - 1)
    if not row:
        return ""
    text = (row.get("polished_text_content") or row.get("translated_text_content") or row.get("raw_text_content") or "").strip()
    return text[-max_chars:] if len(text) > max_chars else text


def build_pipeline_config(args: argparse.Namespace, *, source_language: str) -> PipelineConfig:
    from novel_translation.spine_profile import (
        apply_fast_profile_env,
        apply_spine_env_to_config,
        env_flag,
    )

    if env_flag("NOVEL_FAST_PROFILE", default=False):
        apply_fast_profile_env()

    polish = str(getattr(args, "vi_model", "") or getattr(args, "translate_model", "") or "qwen3:14b")
    translate = str(getattr(args, "translate_model", "") or polish or "qwen3:14b")
    timeout = int(getattr(args, "timeout", 600) or 600)  # was 300; long EN chunks need >5m
    num_ctx = resolve_num_ctx(getattr(args, "num_ctx", None))
    layers = scale_novel_num_ctx(num_ctx)
    cfg = PipelineConfig(
        ollama_url=str(getattr(args, "ollama_url", "http://127.0.0.1:11434")),
        model=polish,
        translate_model=translate,
        polish_model=polish,
        chunk_size=int(getattr(args, "novel_chunk_size", 1800) or 1800),
        source_language=source_language,
        skip_final_qa=bool(getattr(args, "novel_skip_final_qa", False)),
        skip_polish=bool(getattr(args, "novel_skip_polish", False)),
        repair_hints=cap_repair_hints(str(getattr(args, "chapter_repair_hints", "") or "").strip()),
        timeout_translator=timeout,
        timeout_polisher=timeout,
        timeout_qa=min(timeout, max(180, timeout // 2)),
        timeout_final_qa=timeout,
        timeout_resolver=min(timeout, 180),
        num_ctx_base=num_ctx,
        num_ctx_resolver=layers["resolver"],
        num_ctx_translator=layers["translator"],
        num_ctx_qa=layers["qa"],
        num_ctx_polisher=layers["polisher"],
        num_ctx_final_qa=layers["final_qa"],
        ctx_tracker=getattr(args, "ctx_tracker", None),
    )
    # Opt-in spine/bulk env (defaults unchanged when unset).
    apply_spine_env_to_config(cfg)
    # CLI --novel-skip-* wins when passed.
    if bool(getattr(args, "novel_skip_final_qa", False)):
        cfg.skip_final_qa = True
    if bool(getattr(args, "novel_skip_polish", False)):
        cfg.skip_polish = True
    return cfg


def run_novel_translation_for_job(
    job: dict[str, Any],
    args: argparse.Namespace,
    *,
    source_text: str,
    genre: str,
    slug: str,
    char_map_raw: str = "",
    chapter_number: int,
) -> PipelineResult:
    story_id = str(job.get("story_id") or "")
    memory_dir = find_memory_dir(story_id, slug, story_title=str(job.get("story_title") or ""))
    context_tail = fetch_context_tail(story_id, chapter_number)
    raw_language = str((job.get("payload") or {}).get("raw_language") or "en").lower()
    cfg = build_pipeline_config(args, source_language=raw_language)
    return translate_chapter(
        source_text=source_text,
        story_id=story_id,
        slug=slug,
        genre=genre,
        chapter_number=chapter_number,
        memory_dir=memory_dir,
        char_map_raw=char_map_raw,
        cfg=cfg,
        context_tail=context_tail,
    )


def load_char_map_raw(story_id: str) -> str:
    story = repo.get_story_by_id(story_id)
    meta = story.get("metadata") or {}
    return str(meta.get("char_map_content") or "")
