#!/usr/bin/env python3
from __future__ import annotations

import argparse
import logging
import os
import socket
import subprocess
import sys
import tempfile
import time
from argparse import Namespace
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from pathlib import Path
import re
from typing import Any

import requests

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
SCRIPT_DIR = Path(__file__).resolve().parent

from story_db.story_pipeline_db import repository as repo
from scripts.story_pipeline.reader_realtime_broadcast import broadcast_chapter_update
from genre_prompts import (
    clean_source_noise,
    detect_genre,
    find_char_map_file,
    load_char_map,
    normalize_char_map_for_genre,
    resolve_genre_from_context,
    validate_char_map,
)
from extract_char_map import update_char_map_incremental
from polish_chapter_texts_ollama import clean_for_audiobook_tts, polish_file
from reader_content_format import format_polished_content as format_reader_polished_content
from translate_chapter_texts_ollama import single_pass_translate_polish_file, translate_file
from check_translation_quality import (
    BLOCKING_QUALITY_ISSUES,
    _WRONG_PRONOUN_GENRES,
    _fix_pronouns_in_text,
    check_polished_quality,
    fix_western_register_in_text,
    is_strict_quality_gate,
    issue_to_repair_hint,
    run_full_quality_check,
)
from story_memory import (
    apply_seed_glossary_replacements,
    apply_story_memory_replacements,
    find_story_memory_quality_issues,
    load_story_memory,
    save_chapter_recap,
)
from extract_term_glossary import glossary_path_for, update_term_glossary
from llm_quality_judge import judge_chapter_quality
from chapter_save_guard import SaveGateError, commit_guarded_chapter_outputs
from pilot_soft_save import pilot_soft_save_enabled
from novel_translation.pipeline import collect_pipeline_blocking_issues
from novel_translation_adapter import (
    load_char_map_raw,
    resolve_translation_engine,
    run_novel_translation_for_job,
)
from pipeline_io import setup_pipeline_io
from ollama_context import OllamaContextTracker, cap_repair_hints, resolve_num_ctx
from quality_remediation import build_repair_hints


def _reader_prose_preserve_enabled() -> bool:
    """Keep reading-voice punctuation in polished DB text (TTS cleans at audio time)."""
    raw = os.environ.get("READER_PROSE_PRESERVE", "1").strip().lower()
    return raw not in {"0", "false", "off", "no"}


def _text_for_polished_store(text: str) -> str:
    """Save path for polished_text_content — default preserves reader prose."""
    body = (text or "").strip()
    if _reader_prose_preserve_enabled():
        return body
    return clean_for_audiobook_tts(body).strip()


def story_slug_for_job(job: dict, input_path: Path) -> str:
    payload = job.get("payload") or {}
    return str(payload.get("story_slug") or input_path.parent.name)


def build_metadata_context_for_job(job: dict, args: argparse.Namespace) -> str:
    payload = job.get("payload") or {}
    story_id = str(job.get("story_id") or payload.get("story_id") or "")
    story = repo.get_story_by_id(story_id) if story_id else {}
    metadata = story.get("metadata") or {}
    slug = str(payload.get("story_slug") or metadata.get("slug") or "")
    char_map_file = str(payload.get("char_map_file") or getattr(args, "char_map_file", "") or "")

    from scripts.story_pipeline.translate_chapters_from_db import build_metadata_translation_context

    return build_metadata_translation_context(
        story_id=story_id,
        story_slug_value=slug,
        source_code=str(job.get("source_code") or payload.get("source_code") or ""),
        story_title=str(story.get("title") or payload.get("source_story_title") or ""),
        original_title=str(story.get("original_title") or payload.get("source_story_title") or ""),
        display_title=str(story.get("display_title") or ""),
        description=str(
            metadata.get("source_description")
            or metadata.get("original_description_before_vi_translate")
            or story.get("description")
            or payload.get("source_story_description")
            or ""
        ),
        category=str(story.get("category") or metadata.get("genre") or payload.get("genre") or ""),
        raw_language=str(payload.get("raw_language") or story.get("language") or ""),
        char_map_file=char_map_file,
        story_memory_dir=str(getattr(args, "story_memory_dir", "") or ""),
    )


def build_args(
    args: argparse.Namespace,
    model: str,
    max_chars: int,
    genre: str = "",
    story_id: str = "",
    story_slug: str = "",
) -> Namespace:
    return Namespace(
        ollama_url=args.ollama_url,
        model=model,
        temperature=args.temperature,
        num_ctx=args.num_ctx,
        timeout=args.timeout,
        retries=args.retries,
        keep_alive=args.keep_alive,
        max_chars_per_chunk=max_chars,
        prompt_profile=args.prompt_profile,
        polish_mode=args.polish_mode,
        min_output_ratio=args.min_output_ratio,
        genre=genre,
        story_id=story_id,
        story_slug=story_slug,
        char_map_file=getattr(args, "char_map_file", ""),
        story_memory_dir=getattr(args, "story_memory_dir", ""),
        fail_on_story_memory_issues=getattr(args, "fail_on_story_memory_issues", False),
        no_chunk_glossary=getattr(args, "no_chunk_glossary", False),
        story_memory_max_chars=int(getattr(args, "story_memory_max_chars", 2800) or 2800),
        current_chapter=int(getattr(args, "current_chapter", 0) or 0),
        vi_model=getattr(args, "vi_model", ""),
        max_quality_retries=int(getattr(args, "max_quality_retries", 2) or 2),
        term_fix_max_chars=int(getattr(args, "term_fix_max_chars", 3200) or 3200),
        term_fix_story_memory_max_chars=int(
            getattr(args, "term_fix_story_memory_max_chars", 1200) or 1200
        ),
    )


def resolve_genre(job: dict, char_map_file: str = "") -> str:
    """Detect genre from job payload or story category in DB (language-aware)."""
    payload = job.get("payload") or {}
    story_id = job.get("story_id")
    if story_id:
        try:
            story = repo.get_story_by_id(story_id)
            metadata = story.get("metadata") or {}
            if metadata.get("genre"):
                return str(metadata["genre"])
            category = str(story.get("category") or "")
            raw_language = str(payload.get("raw_language") or story.get("language") or "")
            source_code = str(job.get("source_code") or "")
            resolved = resolve_genre_from_context(
                category,
                raw_language=raw_language,
                source_code=source_code,
                char_map_file=char_map_file,
                title=str(story.get("original_title") or story.get("title") or ""),
                description=str(
                    metadata.get("source_description")
                    or metadata.get("original_description_before_vi_translate")
                    or story.get("description")
                    or ""
                ),
            )
            if resolved:
                return resolved
        except Exception:
            pass
    # Legacy: genre pinned in job payload (may be stale after glossary fixes).
    if payload.get("genre"):
        return str(payload["genre"])
    return ""


def post_translate_mode(job: dict, args: argparse.Namespace) -> str:
    payload = job.get("payload") or {}
    arg_mode = str(getattr(args, "post_translate", "") or "")
    if arg_mode and arg_mode != "polish":
        return arg_mode
    return str(payload.get("post_translate") or arg_mode or "polish")


def log(message: str) -> None:
    print(message, flush=True)


def job_progress_label(job: dict) -> str:
    payload = job.get("payload") or {}
    chapter_number = payload.get("chapter_number")
    chapter_text = f"ch{int(chapter_number):04d}" if chapter_number is not None else "ch????"
    story_title = (
        str(payload.get("source_story_title") or "").strip()
        or str(payload.get("story_slug") or "").strip()
        or str(job.get("story_id") or "unknown-story")
    )
    source = str(job.get("source_code") or "?")
    return f"{story_title} | {chapter_text} | {source}"


def choose_char_map_text_source(args: argparse.Namespace, raw_language: str) -> str:
    configured = str(getattr(args, "char_map_text_source", "auto") or "auto").strip().lower()
    if configured in {"raw", "translated", "polished"}:
        return configured
    return "raw" if raw_language.lower() in {"vi", "vn", "vietnamese"} else "translated"


def maybe_auto_update_char_map(
    job: dict,
    args: argparse.Namespace,
    *,
    slug: str,
    current_chapter: int,
    existing_char_map: str,
    text_source: str,
    genre: str = "",
) -> str:
    """Create/update char map opportunistically. Never fail the story job.

    Hai mode tạo char-map:
    - Batch (build_char_map_from_story.py): scan toàn bộ story, nặng, dùng khi cần rebuild.
      Bị tắt bởi --no-batch-char-map (default ON).
    - Seed (extract_char_map.py --to-chapter 10): scan 10 chapter đầu, nhẹ, dùng khi chưa có map.
      Chạy tự động khi chưa có char-map, ngay cả khi --no-batch-char-map bật.
    - Incremental (_run_incremental_char_map): cập nhật sau mỗi chapter polish xong.
    """
    if getattr(args, "no_auto_char_map", False):
        return existing_char_map
    story_id = str(job.get("story_id") or "")
    if not story_id:
        return existing_char_map

    metadata: dict = {}
    try:
        story = repo.get_story_by_id(story_id)
        metadata = story.get("metadata") or {}
        updated_to = int(
            metadata.get("char_map_updated_to_chapter")
            or metadata.get("char_map_scanned_to_chapter")
            or metadata.get("char_map_sampled_to_chapter")
            or 0
        )
    except Exception:
        updated_to = 0

    should_create = not existing_char_map
    interval = int(getattr(args, "char_map_update_interval", 0) or 0)
    should_update = bool(existing_char_map and interval > 0 and current_chapter >= updated_to + interval)

    no_batch = getattr(args, "no_batch_char_map", False)

    # Nếu --no-batch-char-map: skip batch update, nhưng vẫn tạo seed nếu chưa có map.
    if no_batch and not should_create:
        return existing_char_map
    if not should_create and not should_update:
        return existing_char_map

    # Cooldown sau failed create: tránh hammering Ollama mỗi chapter.
    if should_create:
        failed_at = int(metadata.get("char_map_create_failed_at_chapter") or 0)
        cooldown = int(getattr(args, "char_map_create_cooldown", 30) or 30)
        if failed_at > 0 and current_chapter < failed_at + cooldown:
            log(
                f"[CHAR_MAP] skip create (last attempt failed at ch{failed_at:04d}, "
                f"retry at ch{failed_at + cooldown:04d})"
            )
            return existing_char_map

    model = str(getattr(args, "char_map_model", "") or getattr(args, "vi_model", "qwen3:14b"))
    char_map_timeout = max(30, int(getattr(args, "char_map_timeout", 180) or 180))

    # Seed mode: tạo char-map từ 10 chapter đầu khi --no-batch-char-map bật (hoặc khi tạo lần đầu nhẹ hơn).
    if should_create and no_batch:
        seed_end = max(1, min(10, current_chapter or 10))
        log(f"[CHAR_MAP] seed create ch1-{seed_end:04d} story_id={story_id} slug={slug} text_source={text_source}")
        cmd = [
            sys.executable,
            str(SCRIPT_DIR / "extract_char_map.py"),
            "--story-id", story_id,
            "--text-source", text_source,
            "--from-chapter", "1",
            "--to-chapter", str(seed_end),
            "--sample-chapters", str(seed_end),
            "--model", model,
            "--ollama-url", args.ollama_url,
            "--timeout", str(char_map_timeout),
        ]
        if genre:
            cmd.extend(["--genre", genre])
        try:
            result = subprocess.run(
                cmd, cwd=ROOT, text=True,
                timeout=char_map_timeout * 3,
            )
            if result.returncode != 0:
                log(f"[CHAR_MAP WARN] seed extract failed rc={result.returncode}")
                _record_char_map_create_failure(story_id, current_chapter)
            else:
                # Mark raw coverage so lookahead knows seed already scanned ch1-seed_end
                try:
                    repo.update_story_metadata(story_id, {"char_map_raw_covered_to": seed_end})
                except Exception:
                    pass
                # Codex finding 1: refresh path — existing_char_map was empty before seed
                refreshed = find_char_map_file(story_id=story_id, slug=slug)
                if refreshed:
                    log(f"[CHAR_MAP] seed ready {refreshed}")
                    return refreshed
                return existing_char_map
        except Exception as exc:
            log(f"[CHAR_MAP WARN] seed extract failed: {type(exc).__name__}: {exc}")
            _record_char_map_create_failure(story_id, current_chapter)
        return existing_char_map

    # Batch mode: build_char_map_from_story.py (full scan hoặc append update).
    cmd = [
        sys.executable,
        str(SCRIPT_DIR / "build_char_map_from_story.py"),
        "--story-id", story_id,
        "--text-source", text_source,
        "--model", model,
        "--ollama-url", args.ollama_url,
        "--timeout", str(char_map_timeout),
        "--min-frequency", str(max(1, int(getattr(args, "char_map_min_frequency", 1) or 1))),
    ]
    if should_create and genre:
        cmd.extend(["--genre", genre])
    if should_update:
        from_chapter = max(1, updated_to + 1)
        cmd.extend(["--from-chapter", str(from_chapter), "--to-chapter", str(current_chapter), "--append-only"])

    reason = "create" if should_create else f"update ch{updated_to + 1:04d}→ch{current_chapter:04d}"
    log(f"[CHAR_MAP] batch {reason} story_id={story_id} slug={slug} text_source={text_source}")
    try:
        result = subprocess.run(
            cmd, cwd=ROOT, text=True,
            timeout=max(180, char_map_timeout * 4),
        )
        if result.returncode != 0:
            log(f"[CHAR_MAP WARN] batch extract failed rc={result.returncode}")
            if should_create:
                _record_char_map_create_failure(story_id, current_chapter)
            return existing_char_map
        refreshed = find_char_map_file(story_id=story_id, slug=slug)
        if refreshed:
            log(f"[CHAR_MAP] ready {refreshed}")
            return refreshed
    except Exception as exc:
        log(f"[CHAR_MAP WARN] batch extract failed: {type(exc).__name__}: {exc}")
        if should_create:
            _record_char_map_create_failure(story_id, current_chapter)
    return existing_char_map


def _record_char_map_create_failure(story_id: str, chapter: int) -> None:
    try:
        repo.update_story_metadata(story_id, {"char_map_create_failed_at_chapter": chapter})
        log(f"[CHAR_MAP] recorded create failure at ch{chapter:04d} — cooldown active")
    except Exception as exc:
        log(f"[CHAR_MAP WARN] could not record failure: {exc}")


def _run_incremental_char_map(
    polished_text: str,
    chapter_num: int,
    char_map_path: str,
    story_id: str,
    slug: str,
    genre: str,
    args: argparse.Namespace,
) -> None:
    """
    Gọi update_char_map_incremental sau khi chapter được polish xong.
    Không bao giờ raise exception — lỗi chỉ được log.
    """
    if getattr(args, "no_auto_char_map", False):
        return
    if getattr(args, "no_incremental_char_map", False):
        return
    if not polished_text or not story_id:
        return
    try:
        # story title chỉ cần cho lần đầu tạo file
        story_title = ""
        try:
            story = repo.get_story_by_id(story_id)
            story_title = str(story.get("display_title") or story.get("title") or "")
        except Exception:
            pass

        model = str(getattr(args, "char_map_model", "") or getattr(args, "vi_model", "qwen3:14b"))
        update_char_map_incremental(
            chapter_text=polished_text,
            chapter_num=chapter_num,
            char_map_path=char_map_path,
            story_id=story_id,
            story_title=story_title,
            slug=slug,
            genre=genre,
            ollama_url=args.ollama_url,
            model=model,
            timeout=int(getattr(args, "char_map_timeout", 90) or 90),
        )
    except Exception as exc:
        log(f"[CHAR_MAP_INC WARN] ch{chapter_num:04d}: {exc}")


def _lookahead_coverage_key(text_source: str) -> str:
    """Return the metadata key tracking lookahead coverage for a given text_source."""
    return "char_map_raw_covered_to" if text_source == "raw" else f"char_map_{text_source}_covered_to"


def _run_lookahead_char_map(
    job: dict,
    args: argparse.Namespace,
    *,
    current_chapter: int,
    char_map_path: str,
    slug: str,
    genre: str,
    text_source: str = "raw",
) -> None:
    """Pre-extract characters N chapters ahead of current_chapter.

    Uses source-aware coverage metadata so raw and translated lookahead
    track independently (char_map_raw_covered_to vs char_map_translated_covered_to).

    Each call extends coverage by exactly 1 chapter (incremental sliding window),
    so the overhead per chapter is a single LLM call (~30-60s). No block pipeline.
    """
    if getattr(args, "no_auto_char_map", False):
        return
    if getattr(args, "no_incremental_char_map", False):
        return
    lookahead = int(getattr(args, "char_map_lookahead", 10) or 10)
    if lookahead <= 0 or not char_map_path or not current_chapter:
        return
    story_id = str(job.get("story_id") or "")
    if not story_id:
        return

    target = current_chapter + lookahead
    coverage_key = _lookahead_coverage_key(text_source)

    try:
        story = repo.get_story_by_id(story_id)
        metadata = story.get("metadata") or {}
        covered = int(metadata.get(coverage_key) or 0)
    except Exception:
        covered = 0

    if covered >= target:
        return  # already ahead enough

    from_ch = covered + 1
    # ponytail: cap window — covered=0 at ch3418 must not scan ch1→ch3428 in one subprocess
    scan_start = max(from_ch, target - lookahead + 1)
    scan_end = target
    if scan_start > scan_end:
        return
    from_ch = scan_start
    model = str(getattr(args, "char_map_model", "") or getattr(args, "vi_model", "qwen3:14b"))
    char_map_timeout = max(30, int(getattr(args, "char_map_timeout", 90) or 90))
    n_new = scan_end - from_ch + 1

    story_label = job_progress_label(job)
    log(
        f"[CHAR_MAP LOOKAHEAD] {story_label} ch{from_ch:04d}→ch{scan_end:04d} "
        f"(text_source={text_source}, {n_new} chaps)"
    )
    cmd = [
        sys.executable,
        str(SCRIPT_DIR / "extract_char_map.py"),
        "--story-id", story_id,
        "--text-source", text_source,
        "--from-chapter", str(from_ch),
        "--to-chapter", str(scan_end),
        "--sample-chapters", str(n_new),
        "--append-only",
        "--model", model,
        "--ollama-url", args.ollama_url,
        "--timeout", str(char_map_timeout),
    ]
    if genre:
        cmd.extend(["--genre", genre])
    try:
        result = subprocess.run(
            cmd, cwd=ROOT, text=True,
            timeout=char_map_timeout * (n_new + 2),
        )
        if result.returncode != 0:
            log(f"[CHAR_MAP LOOKAHEAD WARN] failed rc={result.returncode}")
            return
        repo.update_story_metadata(story_id, {coverage_key: scan_end})
        log(f"[CHAR_MAP LOOKAHEAD] done — {story_label} {coverage_key}={scan_end}")
    except Exception as exc:
        log(f"[CHAR_MAP LOOKAHEAD WARN] {type(exc).__name__}: {exc}")


# ─── Resource guard ────────────────────────────────────────────────────────────

def _free_vram_mb() -> int:
    """Free VRAM in MB from nvidia-smi. Returns -1 if unavailable."""
    try:
        out = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheaders,nounits"],
            timeout=10, text=True,
        )
        values = [int(v.strip()) for v in out.strip().splitlines() if v.strip().isdigit()]
        return min(values) if values else -1
    except Exception:
        return -1


def _free_ram_mb() -> int:
    """Free system RAM in MB via psutil. Returns -1 if unavailable."""
    try:
        import psutil
        return psutil.virtual_memory().available // (1024 * 1024)
    except Exception:
        return -1


def _cpu_pct() -> float:
    """1-second CPU usage percent via psutil. Returns -1.0 if unavailable."""
    try:
        import psutil
        return psutil.cpu_percent(interval=1)
    except Exception:
        return -1.0


def _ollama_loaded_models(base_url: str) -> list[str]:
    """Return names of models currently loaded in Ollama via /api/ps."""
    try:
        resp = requests.get(base_url.rstrip("/") + "/api/ps", timeout=10)
        if resp.ok:
            return [m.get("name", "") for m in resp.json().get("models", [])]
    except Exception:
        pass
    return []


def unload_ollama_model(base_url: str, model: str) -> None:
    """Unload a model from GPU memory by sending keep_alive=0 to Ollama."""
    try:
        requests.post(
            base_url.rstrip("/") + "/api/generate",
            json={"model": model, "keep_alive": 0},
            timeout=30,
        )
        log(f"[GPU] unload requested: {model}")
    except Exception as exc:
        log(f"[GPU WARN] could not unload {model}: {exc}")


def wait_for_resources(
    base_url: str,
    *,
    label: str = "",
    min_vram_mb: int = 0,
    max_cpu_pct: float = 90.0,
    min_ram_mb: int = 1500,
    unloaded_model: str = "",
    max_wait: int = 600,
    poll: int = 20,
) -> None:
    """Block until GPU VRAM, CPU and RAM are within acceptable limits.

    If unloaded_model is set, also waits until that model is gone from Ollama.
    Raises RuntimeError if max_wait seconds are exceeded.
    """
    prefix = f"[RESOURCE:{label}] " if label else "[RESOURCE] "
    deadline = time.monotonic() + max_wait

    while True:
        reasons: list[str] = []

        if unloaded_model:
            loaded = _ollama_loaded_models(base_url)
            if any(unloaded_model in m for m in loaded):
                reasons.append(f"{unloaded_model} still in VRAM")

        vram = _free_vram_mb()
        if min_vram_mb > 0 and vram != -1 and vram < min_vram_mb:
            reasons.append(f"VRAM free {vram}MB < {min_vram_mb}MB")

        ram = _free_ram_mb()
        if ram != -1 and ram < min_ram_mb:
            reasons.append(f"RAM free {ram}MB < {min_ram_mb}MB")

        cpu = _cpu_pct()
        if cpu != -1.0 and cpu > max_cpu_pct:
            reasons.append(f"CPU {cpu:.0f}% > {max_cpu_pct:.0f}%")

        if not reasons:
            parts = []
            if vram != -1:
                parts.append(f"VRAM {vram}MB free")
            if ram != -1:
                parts.append(f"RAM {ram}MB free")
            if cpu != -1.0:
                parts.append(f"CPU {cpu:.0f}%")
            if parts:
                log(f"{prefix}OK — {', '.join(parts)}")
            return

        if time.monotonic() >= deadline:
            raise RuntimeError(
                f"{prefix}timeout {max_wait}s waiting for: {'; '.join(reasons)}"
            )

        elapsed = time.monotonic() - (deadline - max_wait)
        log(f"{prefix}waiting {poll}s — {'; '.join(reasons)} (elapsed {elapsed:.0f}s)")
        time.sleep(poll)


def _check_resources(args: argparse.Namespace, *, label: str = "", unloaded_model: str = "") -> None:
    """Call wait_for_resources unless --no-resource-check is set."""
    if getattr(args, "no_resource_check", False):
        return
    wait_for_resources(
        args.ollama_url,
        label=label,
        min_vram_mb=getattr(args, "min_vram_mb", 0),
        max_cpu_pct=getattr(args, "max_cpu_pct", 90.0),
        min_ram_mb=getattr(args, "min_ram_mb", 1500),
        unloaded_model=unloaded_model,
        max_wait=getattr(args, "resource_wait", 600),
        poll=getattr(args, "resource_poll", 20),
    )


# ─── End resource guard ────────────────────────────────────────────────────────


def _dedupe_repeated_paragraphs(text: str, *, min_block: int = 60) -> tuple[str, int]:
    """Remove scene-run copies + exact/near-duplicate paragraphs from model loops."""
    from check_translation_quality import dedupe_polished_repeats

    return dedupe_polished_repeats(text, min_block=min_block)


_CJK_PAREN_RE = re.compile(r"\s*[\(（][^\n()（）]{0,80}[\u3400-\u9fff\u3040-\u30ff\uac00-\ud7af][^\n()（）]{0,80}[\)）]")


def _strip_cjk_parentheticals(text: str) -> tuple[str, int]:
    """Remove source-script parentheticals like `Đoạn Sơn Kiếm Pháp (斷岳劍法)`.

    Korean cultivation chapters often include Hanja/Hangul in parentheses after
    an already translated technique/title. Keeping those brackets trips the CJK
    contamination gate and hurts TTS, but CJK outside parentheses must still fail.
    """
    if not text:
        return text, 0
    return _CJK_PAREN_RE.subn("", text)


def read_formatted_output(output_path: Path, job: dict, *, write_back: bool, label: str) -> str:
    content = output_path.read_text(encoding="utf-8")
    formatted = format_reader_polished_content(content, job)
    result = formatted or content.strip()
    result, removed_cjk_parentheticals = _strip_cjk_parentheticals(result)
    if removed_cjk_parentheticals:
        log(f"[CJK_CLEAN] removed {removed_cjk_parentheticals} source-script parenthetical(s) from {label} output")
    result, removed_repeats = _dedupe_repeated_paragraphs(result)
    if removed_repeats:
        log(f"[DEDUP] removed {removed_repeats} repeated paragraph(s) from {label} output")
    if write_back and result.strip() != content.strip():
        output_path.write_text(result.strip() + "\n", encoding="utf-8")
        log(f"[FORMAT] cleaned {label} output: {output_path}")
    return result


def read_formatted_polished_output(output_path: Path, job: dict, *, write_back: bool) -> str:
    return read_formatted_output(output_path, job, write_back=write_back, label="polished")


def maybe_auto_update_term_glossary(
    job: dict,
    args: argparse.Namespace,
    *,
    slug: str,
    current_chapter: int,
    genre: str,
) -> None:
    """Auto seed/update terminology glossary cho story memory. Never fail the job.

    - Seed: chưa có glossary.json → mine từ raw chapters 1..max(10, current).
    - Incremental: mỗi --glossary-update-interval chapters, mine terms mới.
    Glossary được story_memory inject tự động vào translate + polish, và
    quality gate enforce wrong_translations/forbidden.
    """
    if getattr(args, "no_auto_glossary", False):
        return
    story_id = str(job.get("story_id") or "")
    if not story_id or current_chapter <= 0:
        return
    try:
        interval = max(5, int(getattr(args, "glossary_update_interval", 20)))
        story = repo.get_story_by_id(story_id)
        metadata = story.get("metadata") or {}
        failed_at = int(metadata.get("glossary_failed_at_chapter") or 0)
        if failed_at and current_chapter < failed_at + interval:
            return
        g_path = glossary_path_for(story_id, slug)
        updated_to = int(metadata.get("glossary_updated_to_chapter") or 0)

        if not g_path.exists():
            from_chapter, to_chapter = 1, max(20, current_chapter)
            label = "seed"
        elif current_chapter >= updated_to + interval:
            from_chapter, to_chapter = max(1, updated_to + 1), current_chapter
            label = "incremental"
        else:
            return

        log(f"[GLOSSARY] auto-{label} story={story_id} ch{from_chapter}-{to_chapter}")
        result = update_term_glossary(
            story_id=story_id,
            from_chapter=from_chapter,
            to_chapter=to_chapter,
            text_source="raw",
            ollama_url=args.ollama_url,
            model=args.translate_model or "qwen3:14b",
            genre=genre,
        )
        if result.get("status") == "ok":
            log(f"[GLOSSARY] auto-{label}: +{result.get('added', 0)} terms (total {result.get('total', 0)})")
        # update_term_glossary tự ghi glossary_updated_to_chapter; với no_new_terms
        # vẫn bump để không re-scan cùng khoảng chương mỗi job.
        if result.get("status") in {"ok", "no_new_terms"}:
            repo.update_story_metadata(story_id, {"glossary_updated_to_chapter": int(to_chapter)})
    except Exception as exc:  # noqa: BLE001 — glossary là enhancement, không chặn pipeline
        log(f"[GLOSSARY] auto-update failed (cooldown {getattr(args, 'glossary_update_interval', 20)} chapters): {exc}")
        try:
            repo.update_story_metadata(story_id, {"glossary_failed_at_chapter": int(current_chapter)})
        except Exception:
            pass


_RECAP_PROMPT = """/no_think
Tóm tắt chương truyện dưới đây trong TỐI ĐA 3 câu tiếng Việt. Tập trung vào:
nhân vật xuất hiện (và cách họ xưng hô với nhau), sự kiện chính, thuật ngữ/danh xưng mới xuất hiện.
Chỉ trả về phần tóm tắt, không tiêu đề, không giải thích.

{chapter_text}"""


def maybe_update_chapter_recap(
    job: dict,
    args: argparse.Namespace,
    *,
    slug: str,
    chapter_number: int,
    polished_text: str,
    genre: str,
) -> None:
    """Sinh recap <= 3 câu cho chapter vừa polish và lưu vào story memory
    (recaps.json — atomic, per-story lock). Recap các chương trước được inject
    vào translate/polish prompt của chương sau để giữ mạch truyện qua chương.

    Never-fail: lỗi LLM/IO chỉ log warning, không fail job. --no-chapter-recap để tắt.
    """
    if getattr(args, "no_chapter_recap", False):
        return
    story_id = str(job.get("story_id") or "")
    if not story_id or chapter_number <= 0 or not polished_text.strip():
        return
    try:
        # Cùng convention dir với glossary: story_data/story_memory/{story_id}-{slug}/
        memory_dir = glossary_path_for(story_id, slug).parent
        # Bound prompt: đầu + cuối chương đủ cho recap 3 câu.
        text = polished_text.strip()
        if len(text) > 4000:
            text = text[:2800] + "\n[...]\n" + text[-1200:]
        recap_model = str(getattr(args, "judge_model", "") or args.translate_model or "qwen3:14b")
        payload = {
            "model": recap_model,
            "messages": [{"role": "user", "content": _RECAP_PROMPT.format(chapter_text=text)}],
            "stream": False,
            "options": {"temperature": 0, "num_ctx": 4096},
            "keep_alive": args.keep_alive,
        }
        try:
            from ollama_context import with_think

            payload = with_think(payload, False)
        except ImportError:
            pass
        log(f"[RECAP] ch{chapter_number}: calling Ollama ({recap_model}, timeout={args.timeout}s)")
        response = requests.post(
            f"{args.ollama_url.rstrip('/')}/api/chat", json=payload, timeout=args.timeout,
        )
        response.raise_for_status()
        recap = response.json().get("message", {}).get("content", "")
        recap = re.sub(r"<think>.*?</think>", "", recap, flags=re.DOTALL).strip()
        # Bound recap: model lan man → cắt cứng, recap chỉ là context block.
        if len(recap) > 500:
            recap = recap[:500].rsplit(" ", 1)[0] + "…"
        if not recap:
            log(f"[RECAP] ch{chapter_number}: empty recap, skipped")
            return
        if save_chapter_recap(memory_dir, chapter_number, recap):
            log(f"[RECAP] ch{chapter_number}: saved ({len(recap)} chars)")
        else:
            log(f"[RECAP WARN] ch{chapter_number}: cannot write recaps.json (lock/fs) — skipped")
    except Exception as exc:  # noqa: BLE001 — recap là enhancement, không chặn pipeline
        log(f"[RECAP WARN] ch{chapter_number}: {exc}")


class QualityGateError(RuntimeError):
    """Raised when output still has blocking quality issues after all retries.

    run_one() may auto-enqueue repair (when --auto-quality-repair) instead of blind retry.
    """

    def __init__(self, message: str, *, issues: list[str] | None = None) -> None:
        super().__init__(message)
        self.issues: list[str] = list(issues or [])


def _save_chapter_to_db(
    job: dict,
    args: argparse.Namespace,
    *,
    polished_text: str,
    translated_text: str | None = None,
    polished_text_path: str | None = None,
    translated_text_path: str | None = None,
    clear_audio: bool = False,
    gate_source_text: str = "",
    genre: str = "",
    story_id: str = "",
    slug: str = "",
    char_map: str = "",
    raw_language: str = "",
    pipeline_result=None,
    novel_engine: bool = False,
) -> None:
    payload = job.get("payload") or {}
    lease_by = str(payload.get("polish_locked_by") or job.get("locked_by") or "") or None
    lease_at = str(payload.get("polish_locked_at") or "") or None
    if hasattr(job.get("locked_at"), "isoformat") and not lease_at:
        lease_at = job["locked_at"].isoformat()
    # Chapter-claim jobs must always bind save to the soft-lock lease.
    if job.get("claim_source") == "chapter" and (not lease_by or not lease_at):
        raise repo.StalePolishClaimError("missing polish claim lease on chapter-claim job")
    try:
        commit_guarded_chapter_outputs(
            job["chapter_id"],
            polished_text=polished_text,
            translated_text=translated_text,
            polished_text_path=polished_text_path,
            translated_text_path=translated_text_path,
            clear_audio=clear_audio,
            verify_kwargs={
                "source_text": gate_source_text,
                "genre": genre,
                "story_id": story_id,
                "slug": slug,
                "char_map": char_map,
                "source_language": raw_language,
                "story_memory_dir": str(getattr(args, "story_memory_dir", "") or ""),
                "pipeline_result": pipeline_result,
                "args": args,
                "novel_engine": novel_engine,
                "translated_text": translated_text or "",
            },
            require_polish_locked_by=lease_by if job.get("claim_source") == "chapter" else None,
            require_polish_locked_at=lease_at if job.get("claim_source") == "chapter" else None,
        )
    except repo.StalePolishClaimError:
        raise
    except SaveGateError as exc:
        raise QualityGateError(f"save_gate: {', '.join(exc.blocking)}") from exc


def _fix_pronouns_for_genre(text: str, genre: str, output_path: Path | None) -> str:
    """Deterministic post-fix: hắn→anh ta, nàng→cô ấy... cho genre cấm đại từ cổ phong.

    Chạy TRƯỚC quality gate (giảm false gate-fail vì wrong_pronoun) và ghi lại file
    output để file trên disk và DB content luôn cùng một bản — audio pipeline đọc
    polished_text_path khi file tồn tại.
    """
    if not text or genre not in _WRONG_PRONOUN_GENRES:
        return text
    try:
        fixed, n_fixed = _fix_pronouns_in_text(text)
    except Exception as exc:  # noqa: BLE001 — fix là enhancement, không chặn pipeline
        log(f"[PRONOUN_FIX WARN] {exc}")
        return text
    if n_fixed <= 0:
        return text
    log(f"[PRONOUN_FIX] fixed {n_fixed} pronouns ({genre})")
    if output_path is not None:
        try:
            output_path.write_text(fixed.strip() + "\n", encoding="utf-8")
        except OSError as exc:
            log(f"[PRONOUN_FIX WARN] cannot write back {output_path}: {exc}")
    return fixed


def _apply_story_memory_replacements_to_text(
    text: str,
    args: argparse.Namespace,
    *,
    genre: str,
    story_id: str,
    slug: str,
    char_map_file: str,
    output_path: Path | None,
    chapter_number: int = 0,
) -> str:
    if not (text or "").strip():
        return text
    try:
        from story_memory import (
            apply_seed_glossary_replacements,
            apply_story_memory_replacements_tracked,
            auto_update_wrong_translations,
            load_story_memory,
        )

        memory = load_story_memory(
            story_memory_dir=str(getattr(args, "story_memory_dir", "") or ""),
            story_id=story_id,
            slug=slug,
            char_map_file=char_map_file,
        )
        memory = apply_seed_glossary_replacements(memory, genre)
        fixed, corrections = apply_story_memory_replacements_tracked(text, memory)
        if corrections:
            n_gloss = auto_update_wrong_translations(memory, corrections)
            if n_gloss:
                log(f"[GLOSSARY_LEARN] {n_gloss} new wrong_translation(s) from post-fix")
            try:
                from quality_catchup import persist_quality_learnings

                n_catch = persist_quality_learnings(
                    story_id=story_id,
                    slug=slug,
                    story_memory_dir=str(getattr(args, "story_memory_dir", "") or ""),
                    genre=genre,
                    chapter_number=chapter_number,
                    corrections=corrections,
                )
                if n_catch:
                    log(f"[QUALITY_CATCHUP] recorded {n_catch} glossary correction(s)")
            except ImportError:
                pass
    except Exception as exc:  # noqa: BLE001
        log(f"[STORY_MEMORY_FIX WARN] {exc}")
        return text
    if fixed == text:
        return text
    log("[STORY_MEMORY_FIX] applied glossary/name replacements")
    if output_path is not None:
        try:
            output_path.write_text(fixed.strip() + "\n", encoding="utf-8")
        except OSError as exc:
            log(f"[STORY_MEMORY_FIX WARN] cannot write back {output_path}: {exc}")
    return fixed


def _apply_post_polish_deterministic_fixes(
    text: str,
    output_path: Path | None = None,
    *,
    genre: str = "",
    story_id: str = "",
) -> str:
    """EN titles + known soft calques after LLM — always, no GPU."""
    if not (text or "").strip():
        return text
    try:
        from soft_voice import apply_post_polish_deterministic_fixes

        fixed, corrections = apply_post_polish_deterministic_fixes(
            text, genre=genre, story_id=story_id
        )
    except Exception as exc:  # noqa: BLE001
        log(f"[SOFT_FIX WARN] {exc}")
        return text
    if not corrections:
        return text
    log(f"[SOFT_FIX] {corrections}")
    if output_path is not None:
        try:
            output_path.write_text(fixed.strip() + "\n", encoding="utf-8")
        except OSError as exc:
            log(f"[SOFT_FIX WARN] cannot write back {output_path}: {exc}")
    return fixed


def _fix_register_for_genre(text: str, genre: str, output_path: Path | None) -> str:
    if not text or genre != "western_fantasy":
        return text
    try:
        fixed, n_fixed = fix_western_register_in_text(text)
    except Exception as exc:  # noqa: BLE001
        log(f"[REGISTER_FIX WARN] {exc}")
        return text
    if n_fixed <= 0:
        return text
    log(f"[REGISTER_FIX] fixed {n_fixed} western register surface(s)")
    if output_path is not None:
        try:
            output_path.write_text(fixed.strip() + "\n", encoding="utf-8")
        except OSError as exc:
            log(f"[REGISTER_FIX WARN] cannot write back {output_path}: {exc}")
    return fixed


def _maybe_term_fix_pass(
    text: str,
    output_path: Path | None,
    args: argparse.Namespace,
    *,
    genre: str,
    char_map_file: str,
    story_id: str,
    slug: str,
    current_chapter: int,
    ctx_tracker: OllamaContextTracker | None = None,
    quality_issues: list[str] | None = None,
) -> str:
    mode = str(getattr(args, "term_fix_pass", "auto") or "auto").lower()
    if mode == "off" or not (text or "").strip():
        return text
    if mode == "auto":
        try:
            from term_fix_pass import needs_term_fix_pass
            from story_memory import apply_seed_glossary_replacements

            story_memory = load_story_memory(
                story_memory_dir=str(getattr(args, "story_memory_dir", "") or ""),
                story_id=story_id,
                slug=slug,
                char_map_file=char_map_file,
            )
            story_memory = apply_seed_glossary_replacements(story_memory, genre)
            if not needs_term_fix_pass(
                text,
                story_memory=story_memory,
                genre=genre,
                char_map_file=char_map_file,
                story_id=story_id,
                story_slug=slug,
                story_memory_dir=str(getattr(args, "story_memory_dir", "") or ""),
                quality_issues=quality_issues,
            ):
                return text
        except Exception as exc:  # noqa: BLE001
            log(f"[TERM_FIX WARN] auto check failed: {exc}")
            return text
    try:
        from term_fix_pass import run_term_fix_pass

        fixed = run_term_fix_pass(
            text,
            args,
            genre=genre,
            char_map_file=char_map_file,
            story_id=story_id,
            story_slug=slug,
            current_chapter=current_chapter,
            log=log,
            ctx_tracker=ctx_tracker,
        )
    except Exception as exc:  # noqa: BLE001
        log(f"[TERM_FIX WARN] {exc}")
        return text
    if fixed != text and output_path is not None:
        try:
            output_path.write_text(fixed.strip() + "\n", encoding="utf-8")
        except OSError as exc:
            log(f"[TERM_FIX WARN] cannot write back {output_path}: {exc}")
    return fixed


def _maybe_record_quality_catchup(
    *,
    story_id: str,
    slug: str,
    args: argparse.Namespace,
    genre: str,
    chapter_number: int,
    issues: list[str],
) -> None:
    if not story_id or not issues:
        return
    if not getattr(args, "auto_quality_loop", True):
        try:
            from quality_catchup import persist_quality_learnings

            n = persist_quality_learnings(
                story_id=story_id,
                slug=slug,
                story_memory_dir=str(getattr(args, "story_memory_dir", "") or ""),
                genre=genre,
                chapter_number=chapter_number,
                issues=issues,
            )
            if n:
                log(f"[QUALITY_CATCHUP] recorded {n} learning(s) from ch{chapter_number}")
        except Exception as exc:  # noqa: BLE001
            log(f"[QUALITY_CATCHUP WARN] {exc}")
        return
    try:
        from quality_improvement_flow import apply_chapter_quality_learning

        stats = apply_chapter_quality_learning(
            story_id=story_id,
            slug=slug,
            story_memory_dir=str(getattr(args, "story_memory_dir", "") or ""),
            genre=genre,
            chapter_number=chapter_number,
            issues=issues,
        )
        if any(stats.values()):
            log(
                f"[QUALITY_LEARN] ch{chapter_number}: recorded={stats.get('recorded', 0)} "
                f"cm_rules+={stats.get('char_map_rules', 0)}"
            )
    except Exception as exc:  # noqa: BLE001
        log(f"[QUALITY_LEARN WARN] {exc}")


def _maybe_record_pipeline_gotchas(
    issues: list[str],
    *,
    source: str = "polish_worker",
    context: str = "",
) -> None:
    if not issues:
        return
    try:
        from pipeline_gotchas import maybe_record_pipeline_gotchas

        maybe_record_pipeline_gotchas(
            issues,
            source=source,
            context=context,
            log_fn=log,
        )
    except Exception as exc:  # noqa: BLE001
        log(f"[GOTCHA WARN] {exc}")


def _polish_output_with_postfix(
    output_path: Path,
    job: dict,
    args: argparse.Namespace,
    *,
    genre: str,
    char_map_file: str,
    story_id: str,
    slug: str,
    current_chapter: int,
    ctx_tracker: OllamaContextTracker | None = None,
) -> str:
    text = read_formatted_polished_output(output_path, job, write_back=True)
    pre_issues: list[str] = []
    if story_id and text.strip():
        try:
            b, w = run_full_quality_check(
                text,
                genre=genre,
                char_map=char_map_file,
                story_id=story_id,
                slug=slug,
                story_memory_dir=str(getattr(args, "story_memory_dir", "") or ""),
                strict=False,
            )
            pre_issues = list(b) + list(w)
        except Exception:  # noqa: BLE001
            pre_issues = []

    text = _fix_pronouns_for_genre(text, genre, output_path)
    text = _apply_story_memory_replacements_to_text(
        text,
        args,
        genre=genre,
        story_id=story_id,
        slug=slug,
        char_map_file=char_map_file,
        output_path=output_path,
        chapter_number=current_chapter,
    )
    text = _apply_post_polish_deterministic_fixes(
        text, output_path, genre=genre, story_id=story_id
    )
    text = _fix_register_for_genre(text, genre, output_path)
    text = _maybe_term_fix_pass(
        text,
        output_path,
        args,
        genre=genre,
        char_map_file=char_map_file,
        story_id=story_id,
        slug=slug,
        current_chapter=current_chapter,
        ctx_tracker=ctx_tracker,
        quality_issues=pre_issues,
    )
    if pre_issues:
        _maybe_record_quality_catchup(
            story_id=story_id,
            slug=slug,
            args=args,
            genre=genre,
            chapter_number=current_chapter,
            issues=pre_issues,
        )
    return text


def _quality_check(
    text: str,
    genre: str,
    char_map: str,
    label: str,
    *,
    story_id: str = "",
    slug: str = "",
    story_memory_dir: str = "",
    source_text: str = "",
    source_language: str = "",
    args: argparse.Namespace | None = None,
) -> tuple[list[str], list[str]]:
    """Check quality and log. Returns (blocking, warnings).

    Thin wrapper quanh run_full_quality_check (shared với CLI scanner) — chỉ thêm
    worker-style logging.
    """
    blocking, warnings = run_full_quality_check(
        text,
        genre=genre,
        char_map=char_map,
        story_id=story_id,
        slug=slug,
        story_memory_dir=story_memory_dir,
        source_text=source_text,
        source_language=source_language,
        log=lambda msg: log(f"{msg} ({label})"),
        strict=is_strict_quality_gate(args),
    )
    if source_text:
        try:
            from term_alignment_check import check_term_alignment
            for issue in check_term_alignment(source_text, text, genre=genre):
                blocking.append(issue)
                log(f"[QUALITY_FAIL] {label}: {issue}")
        except Exception as exc:  # noqa: BLE001
            log(f"[QUALITY] term alignment error ({label}): {exc}")
    if blocking:
        log(f"[QUALITY_FAIL] {label}: {', '.join(blocking)}")
    if warnings:
        log(f"[QUALITY_WARN] {label}: {', '.join(warnings)}")
    return blocking, warnings


# Style/surface leftovers after deterministic soft_voice — soft_edit, not polish_file rewrite.
_STYLE_SURFACE_PREFIXES = (
    "en_title_leak",
    "stiff_calque",
    "stiff_style",
    "stiff_prose",
    "dry_rhythm",
    "monologue_misquote",
)


def _is_style_surface_issue(issue: str) -> bool:
    base = str(issue or "").split(":", 1)[0]
    return any(str(issue).startswith(p) or base == p for p in _STYLE_SURFACE_PREFIXES)


def _rewrite_trigger_issues(issues: list[str]) -> list[str]:
    """Issues that still justify another full LLM polish pass."""
    return [i for i in issues if not _is_style_surface_issue(i)]


def _gated_pass(
    run_pass,
    read_output,
    *,
    args: argparse.Namespace,
    genre: str,
    char_map: str,
    label: str,
    story_id: str = "",
    slug: str = "",
    source_text: str = "",
    source_language: str = "",
    chapter_number: int = 0,
    cleanup_on_fail: tuple[Path, ...] = (),
) -> str:
    """Run an LLM pass with a chapter-level quality gate.

    - mode=block (default): re-run toàn bộ pass khi còn blocking issues
      (tối đa --chapter-quality-retries lần); hết retry → QualityGateError,
      caller KHÔNG ghi DB. Mỗi lần re-run nhận repair hints cụ thể từ các
      blocking issues của lần trước (run_pass(repair_hints)).
    - mode=warn: check + log nhưng vẫn trả text (hành vi cũ).
    - mode=off: không check deterministic (judge vẫn chạy nếu bật).

    Style/surface leftovers (`en_title_leak`/`stiff_calque`/`stiff_style`) after
    deterministic postfix do NOT trigger another full LLM rewrite — they raise
    QualityGateError so auto-repair can enqueue soft_edit_chapter.

    Stage 2 — LLM judge (--llm-judge off|warn|block, default warn): sampled
    semantic QA, chỉ chạy khi deterministic checks pass. judge=block chỉ có
    tác dụng re-run khi quality_gate=block (dùng chung retry budget).

    Chunk-level retry với repair hints vẫn chạy bên trong run_pass như cũ;
    gate này bắt các lỗi sống sót qua chunk retry (cross-chunk, glossary drift).
    """
    mode = str(getattr(args, "quality_gate", "block") or "block").lower()
    judge_mode = str(getattr(args, "llm_judge", "warn") or "warn").lower()
    retries = max(0, int(getattr(args, "chapter_quality_retries", 1)))
    attempts = (retries + 1) if mode in {"block", "strict"} else 1
    text = ""
    gate_issues: list[str] = []
    repair_hints = ""
    for attempt in range(1, attempts + 1):
        if attempt == 1:
            log(f"[PASS] {label}: starting LLM pass (gate={mode}, judge={judge_mode})")
        run_pass(repair_hints)
        text = read_output()
        if mode == "off" and judge_mode == "off":
            return text
        if mode == "off":
            gate_issues = []
        else:
            blocking, warnings = _quality_check(
                text,
                genre,
                char_map,
                label,
                story_id=story_id,
                slug=slug,
                story_memory_dir=str(getattr(args, "story_memory_dir", "") or ""),
                source_text=source_text,
                source_language=source_language,
                args=args,
            )
            gate_issues = list(blocking)
            if mode == "strict":
                gate_issues.extend(warnings)

        # Stage 2: LLM judge — chỉ khi deterministic pass, tránh tốn call vô ích.
        if not gate_issues and judge_mode != "off" and source_text:
            judge = judge_chapter_quality(
                source_text,
                text,
                genre=genre,
                ollama_url=args.ollama_url,
                model=str(getattr(args, "judge_model", "") or args.translate_model or "qwen3:14b"),
                num_ctx=int(getattr(args, "num_ctx", 8192) or 8192),
                timeout=int(getattr(args, "timeout", 600) or 600),
                seed=label,
                attempt=attempt - 1,
            )
            if judge.warnings:
                log(f"[JUDGE_WARN] {label}: {', '.join(judge.warnings)}")
            if judge.issues:
                if judge_mode == "block" or mode == "strict":
                    gate_issues = list(judge.issues)
                    log(f"[JUDGE_FAIL] {label}: {', '.join(judge.issues)}")
                else:
                    log(f"[JUDGE_WARN] {label} (major, warn-only): {', '.join(judge.issues)}")
            if mode == "strict":
                gate_issues.extend(judge.warnings)

        if not gate_issues or mode not in {"block", "strict"}:
            return text

        # M2: style surfaces after deterministic postfix → soft_edit, not another polish_file.
        rewrite_issues = _rewrite_trigger_issues(gate_issues)
        if not rewrite_issues:
            log(
                f"[QUALITY_GATE] {label}: style-only leftovers → soft_edit "
                f"({', '.join(gate_issues[:5])})"
            )
            break

        if (
            attempt < attempts
            and story_id
            and getattr(args, "auto_quality_loop", True)
        ):
            _maybe_record_quality_catchup(
                story_id=story_id,
                slug=slug,
                args=args,
                genre=genre,
                chapter_number=chapter_number,
                issues=gate_issues,
            )
        repair_hints = cap_repair_hints(
            "\n".join(f"- {issue_to_repair_hint(i)}" for i in rewrite_issues)
        )
        if attempt < attempts:
            log(
                f"[QUALITY_GATE] {label}: re-run {attempt}/{retries} — "
                f"{', '.join(rewrite_issues)}"
            )
    # Xóa output hỏng trên disk — nếu để lại, lần retry job sau sẽ dính nhánh
    # skip-exists và ghi thẳng output hỏng vào DB, bypass toàn bộ gate.
    for p in cleanup_on_fail:
        try:
            p.unlink(missing_ok=True)
            log(f"[QUALITY_GATE] {label}: removed failed output {p}")
        except OSError as exc:
            log(f"[QUALITY_GATE] {label}: cannot remove {p}: {exc}")
    raise QualityGateError(f"quality_gate {label}: {', '.join(gate_issues)}", issues=gate_issues)


def _maybe_editor_pass(
    text: str,
    *,
    output_path: Path,
    source_text: str,
    args: argparse.Namespace,
    genre: str,
    char_map: str,
    story_id: str,
    slug: str,
    current_chapter: int,
    job: dict,
    ctx_tracker: OllamaContextTracker | None,
    build_args_fn,
    model: str,
    max_chars: int,
    postfix_fn,
    had_warnings: bool = False,
    label: str = "",
) -> str:
    """Stage 3 — structured editor review + optional polish-only fix (ainovel editor loop)."""
    mode = str(
        getattr(args, "editor_pass", None)
        or os.environ.get("POLISH_EDITOR_PASS", "off")
        or "off"
    ).lower()
    try:
        from editor_review import run_editor_review, should_run_editor_pass
        from editor_polish_pass import run_editor_polish_pass
        from genre_prompts import load_char_map
    except ImportError:
        return text

    if not should_run_editor_pass(
        current_chapter, mode, seed=story_id, had_warnings=had_warnings,
    ):
        return text
    if not source_text.strip() or not text.strip():
        return text

    char_excerpt = (load_char_map(char_map, story_id) or "")[:4000]
    editor_model = str(
        getattr(args, "editor_model", "")
        or getattr(args, "judge_model", "")
        or args.translate_model
        or "qwen3:14b"
    )
    review = run_editor_review(
        source_text,
        text,
        genre=genre,
        char_map_excerpt=char_excerpt,
        ollama_url=args.ollama_url,
        model=editor_model,
        num_ctx=int(args.num_ctx or 16384),
        timeout=int(args.timeout or 600),
    )
    log(
        f"[EDITOR] {label} verdict={review.final_verdict} "
        f"reason={review.escalation_reason or '-'} err={review.error or '-'}"
    )
    if review.error:
        if mode == "strict":
            raise QualityGateError(f"editor review: {review.error}", issues=["editor:error"])
        return text

    try:
        from quality_catchup import persist_editor_review_learnings

        persist_editor_review_learnings(
            story_id=story_id,
            slug=slug,
            chapter_number=current_chapter,
            review=review.to_dict(),
        )
    except Exception as exc:  # noqa: BLE001
        log(f"[EDITOR_CATCHUP WARN] {exc}")

    if review.final_verdict == "accept":
        return text
    if review.final_verdict == "retranslate":
        raise QualityGateError(
            f"editor retranslate: {review.escalation_reason or review.summary[:100]}",
            issues=["editor:retranslate"],
        )

    run_editor_polish_pass(
        text,
        output_path=output_path,
        polish_fn=polish_file,
        build_polish_args=lambda hints: build_args_fn(model, max_chars, genre, hints),
        existing_hints=str(getattr(args, "chapter_repair_hints", "") or ""),
        review=review,
    )
    return postfix_fn()


def _apply_editor_pass_after_gate(
    text: str,
    *,
    output_path: Path,
    gate_source_text: str,
    args: argparse.Namespace,
    genre: str,
    char_map: str,
    story_id: str,
    slug: str,
    current_chapter: int,
    job: dict,
    ctx_tracker: OllamaContextTracker | None,
    build_args_fn,
    model: str,
    max_chars: int,
    label: str,
) -> str:
    return _maybe_editor_pass(
        text,
        output_path=output_path,
        source_text=gate_source_text,
        args=args,
        genre=genre,
        char_map=char_map,
        story_id=story_id,
        slug=slug,
        current_chapter=current_chapter,
        job=job,
        ctx_tracker=ctx_tracker,
        build_args_fn=build_args_fn,
        model=model,
        max_chars=max_chars,
        postfix_fn=lambda: _polish_output_with_postfix(
            output_path,
            job,
            args,
            genre=genre,
            char_map_file=char_map,
            story_id=story_id,
            slug=slug,
            current_chapter=current_chapter,
            ctx_tracker=ctx_tracker,
        ),
        label=label,
    )


def story_metadata_args(args: argparse.Namespace) -> Namespace:
    return Namespace(
        ollama_url=args.ollama_url,
        story_model=args.story_model,
        translate_model=args.translate_model,
        temperature=args.temperature,
        num_ctx=args.num_ctx,
        ollama_timeout=args.timeout,
        ollama_retries=args.retries,
        keep_alive=args.keep_alive,
    )


def maybe_update_translated_chapter_title(
    job: dict,
    polished_or_translated_text: str,
    args: argparse.Namespace | None = None,
) -> str:
    """Sync chapter title with polished body: heading line first, else LLM source title."""
    from scripts.story_pipeline.translate_chapters_from_db import (
        chapter_title_from_content,
        translate_chapter_title,
    )

    args = args or argparse.Namespace()
    overwrite = getattr(args, "overwrite", False)
    current_title = str(job.get("chapter_title") or "").strip()
    payload = job.get("payload") or {}

    title = chapter_title_from_content(polished_or_translated_text)
    if not title:
        source_chapter_title = str(
            payload.get("source_chapter_title") or payload.get("chapter_title") or ""
        ).strip()
        if source_chapter_title:
            try:
                title = translate_chapter_title(
                    source_chapter_title,
                    story_metadata_args(args),
                    context=build_metadata_context_for_job(job, args),
                )
            except Exception as exc:  # noqa: BLE001
                log(f"[TITLE] LLM chapter title failed ({exc})")

    if not title:
        return current_title
    # Data-safety: never replace an existing curated/source title without --overwrite.
    if current_title and not overwrite:
        return current_title

    repo.update_chapter_title(job["chapter_id"], title)
    if title != current_title:
        log(f"[TITLE] ch{payload.get('chapter_number', '?')}: {current_title[:40]!r} → {title[:60]!r}")
    return title


def maybe_translate_story_metadata(job: dict, args: argparse.Namespace, overwrite: bool = False) -> None:
    payload = job.get("payload") or {}
    if not payload.get("translate_story_metadata") or not job.get("story_id"):
        return

    from scripts.story_pipeline.translate_chapters_from_db import (
        translate_story_author,
        translate_story_description,
        translate_story_title,
        update_story_translation,
    )

    story = repo.get_story_by_id(job["story_id"])
    metadata = story.get("metadata") or {}
    if not overwrite and metadata.get("story_metadata_translated_to") == "vi" and story.get("display_title"):
        return

    source_title = str(payload.get("source_story_title") or story.get("original_title") or story.get("title") or "").strip()
    source_author = str(payload.get("source_story_author") or metadata.get("source_author") or story.get("author") or "").strip()
    source_description = str(
        payload.get("source_story_description")
        or metadata.get("source_description")
        or metadata.get("original_description_before_vi_translate")
        or story.get("description")
        or ""
    ).strip()
    if not source_title and not source_author and not source_description:
        return

    meta_args = story_metadata_args(args)
    metadata_context = build_metadata_context_for_job(job, args)
    display_title = translate_story_title(source_title, meta_args, context=metadata_context) if source_title and (overwrite or not story.get("display_title")) else None
    author = translate_story_author(source_author, meta_args) if source_author else None
    description = translate_story_description(source_description, meta_args, context=metadata_context) if source_description else None

    update_story_translation(
        job["story_id"],
        display_title=display_title,
        author=author,
        description=description,
        original_description=source_description or None,
        model=args.story_model or args.translate_model,
    )
    repo.update_story_metadata(
        job["story_id"],
        {
            "source_author": source_author or metadata.get("source_author"),
            "story_author_translated_to": "vi" if author else metadata.get("story_author_translated_to"),
        },
    )
    log(f"[STORY] metadata translated story_id={job['story_id']}")


def _resolve_input_for_polish(job: dict) -> tuple[Path, bool]:
    """Return (input_path, is_temp). Fetch from DB if file is missing.

    For raw_language=vi jobs (post-translate queue flow), the job input is the
    translated file — fall back to translated_text_content, not raw_text_content,
    to avoid polishing untranslated source text.
    """
    raw_input = job.get("input_path") or ""
    input_path = Path(raw_input) if raw_input else None
    if input_path and input_path.exists():
        return input_path, False

    payload = job.get("payload") or {}

    repair_action = str(payload.get("repair_action") or "").strip().lower()
    raw_language = (payload.get("raw_language") or "vi").lower()

    if repair_action == "repolish":
        content = repo.get_chapter_translated_content(job["chapter_id"])
        content_label = "translated_text_content"
    elif repair_action == "retranslate":
        content = repo.get_chapter_raw_content(job["chapter_id"])
        content_label = "raw_text_content"
    else:
        is_post_translate = raw_language == "vi" and bool(
            payload.get("is_post_translate") or payload.get("translated_text_path")
        )
        if is_post_translate:
            content = repo.get_chapter_translated_content(job["chapter_id"])
            content_label = "translated_text_content"
        else:
            content = repo.get_chapter_raw_content(job["chapter_id"])
            content_label = "raw_text_content"

    if not content:
        raise FileNotFoundError(
            f"Input missing for chapter_id={job['chapter_id']}: "
            f"file not found at {input_path!r} and no {content_label} in DB"
        )
    suffix = Path(raw_input).suffix if raw_input else ".txt"
    tmp = tempfile.NamedTemporaryFile(
        mode="w", suffix=suffix, encoding="utf-8", delete=False,
        prefix=f"polish_in_{payload.get('chapter_number', 0):04d}_",
    )
    tmp.write(content)
    tmp.close()
    log(f"[TMP] input from DB ({content_label}) -> {tmp.name}")
    return Path(tmp.name), True


def process_job(job: dict, args: argparse.Namespace) -> None:
    args.chapter_repair_hints = ""
    payload = job.get("payload") or {}
    ctx_tracker = OllamaContextTracker(num_ctx=int(args.num_ctx or 16384))
    repair_action = str(payload.get("repair_action") or "").strip().lower()
    repair_hints = cap_repair_hints(str(payload.get("repair_hints") or "").strip())
    if repair_hints:
        args.chapter_repair_hints = repair_hints
    if repair_action == "repolish" and not repo.get_chapter_translated_content(job["chapter_id"]):
        log("[REPAIR] repolish skipped — no translated_text_content; forcing retranslate from raw")
        repair_action = "retranslate"
        payload = {**payload, "repair_action": "retranslate"}
        job = {**job, "payload": payload}
    # M3: style-only must never fall into legacy polish_file via repair_action=repolish.
    if repair_action == "repolish":
        try:
            from quality_remediation import route_repair_action

            hint_issues = [
                line.lstrip("- ").strip()
                for line in str(payload.get("repair_hints") or "").splitlines()
                if line.strip()
            ]
            # Prefer structured issues in payload when present.
            payload_issues = list(payload.get("issues") or [])
            issues_for_route = payload_issues or hint_issues
            if issues_for_route and route_repair_action(issues_for_route) == "soft_edit":
                from quality_remediation import request_chapter_repair

                log("[REPAIR] divert style-only repolish → soft_edit_chapter")
                rep = request_chapter_repair(str(job["chapter_id"]), issues_for_route)
                repo.complete_story_job(
                    job["id"],
                    result_payload={
                        "diverted": "soft_edit_chapter",
                        "repair": rep,
                    },
                )
                return
        except Exception as divert_exc:  # noqa: BLE001
            log(f"[REPAIR WARN] soft_edit divert failed: {divert_exc}")
    if repair_action:
        log(f"[REPAIR] action={repair_action} quality_repair={bool(payload.get('quality_repair'))}")
    raw_language = (payload.get("raw_language") or "vi").lower()
    input_path, input_is_temp = _resolve_input_for_polish(job)
    raw_output_path = job.get("output_path") or ""
    _tmp_out_dir: tempfile.TemporaryDirectory | None = None
    if getattr(args, "no_save_files", False) or not raw_output_path:
        # DB-only mode: write to temp, save content to DB, discard files after.
        _tmp_out_dir = tempfile.TemporaryDirectory(prefix="polish_out_")
        _stem = Path(raw_output_path).name if raw_output_path else "chapter.txt"
        output_path = Path(_tmp_out_dir.name) / _stem
    else:
        output_path = Path(raw_output_path)
        try:
            output_path.parent.mkdir(parents=True, exist_ok=True)
        except OSError:
            # Fallback to temp when directory cannot be created (e.g. read-only mount)
            _tmp_out_dir = tempfile.TemporaryDirectory(prefix="polish_out_")
            output_path = Path(_tmp_out_dir.name) / output_path.name
            log(f"[WARN] cannot create output dir, using temp: {output_path}")

    # Source text cho completeness check trong quality gate (length ratio /
    # structure drift — warning-only). Strip noise giống translate pass để ratio
    # so trên cùng nội dung thực.
    try:
        gate_source_text = clean_source_noise(input_path.read_text(encoding="utf-8")).strip()
    except Exception as exc:  # noqa: BLE001 — completeness là enhancement
        log(f"[QUALITY] cannot read source for completeness check: {exc}")
        gate_source_text = ""

    # Auto-resolve char map: payload > --char-map-file arg > convention-based lookup
    story_id = str(job.get("story_id") or "")
    job_slug = story_slug_for_job(job, input_path)
    effective_char_map = (
        payload.get("char_map_file")
        or getattr(args, "char_map_file", "")
        or find_char_map_file(story_id=story_id, slug=job_slug)
    )
    char_map_text_source = choose_char_map_text_source(args, raw_language)
    current_chapter = int(payload.get("chapter_number") or 0)
    # Pre-resolve genre from DB only (no char_map yet) so auto-create can inject genre header
    pre_genre = resolve_genre(job, char_map_file="")
    # Seed char-map from raw when missing — EN raw_text_content exists right after crawl.
    char_map_seed_source = "raw" if not effective_char_map else char_map_text_source
    effective_char_map = maybe_auto_update_char_map(
        job,
        args,
        slug=job_slug,
        current_chapter=current_chapter,
        existing_char_map=effective_char_map,
        text_source=char_map_seed_source,
        genre=pre_genre,
    )
    if effective_char_map:
        log(f"[CHAR_MAP] {effective_char_map} (story_id={story_id})")
        try:
            raw_cm = load_char_map(effective_char_map, story_id, normalize=False)
            fixed_cm, cm_changes = normalize_char_map_for_genre(raw_cm, pre_genre)
            if cm_changes and story_id:
                try:
                    repo.update_story_metadata(story_id, {"char_map_content": fixed_cm})
                    shown = ", ".join(cm_changes[:4])
                    more = f" (+{len(cm_changes) - 4} more)" if len(cm_changes) > 4 else ""
                    log(f"[CHARMAP_FIX] persisted {len(cm_changes)} pronoun fix(es): {shown}{more}")
                except Exception as exc:  # noqa: BLE001
                    log(f"[CHARMAP_WARN] persist normalize failed: {exc}")
            cm_issues = validate_char_map(fixed_cm)
            if cm_issues:
                shown = ", ".join(cm_issues[:8])
                more = f" (+{len(cm_issues) - 8} more)" if len(cm_issues) > 8 else ""
                log(f"[CHARMAP_WARN] {len(cm_issues)} issue(s): {shown}{more}")
        except Exception as exc:  # noqa: BLE001 — validation chỉ là cảnh báo
            log(f"[CHARMAP_WARN] validate error: {exc}")

    # Lookahead: pre-extract characters N chapters ahead so the char-map is
    # already populated when those chapters are translated (sliding window, 1 new
    # chapter per call → minimal overhead). Runs only if char_map already exists.
    if effective_char_map and current_chapter > 0:
        _run_lookahead_char_map(
            job,
            args,
            current_chapter=current_chapter,
            char_map_path=effective_char_map,
            slug=job_slug,
            genre=pre_genre,
            text_source=char_map_text_source,
        )

    genre = resolve_genre(job, effective_char_map)
    if genre:
        log(f"[GENRE] {genre} (story_id={job.get('story_id')})")

    # Auto-glossary: chạy TRƯỚC translate để glossary kịp inject vào chapter này.
    maybe_auto_update_term_glossary(
        job, args, slug=job_slug, current_chapter=current_chapter, genre=genre,
    )

    # Story title/description: sau char-map + glossary seed để metadata dùng cùng context.
    maybe_translate_story_metadata(job, args, overwrite=args.overwrite)

    if output_path.exists() and not args.overwrite:
        # Output cũ cũng phải qua quality gate trước khi ghi DB — output hỏng
        # (từ run cũ hoặc trước khi có gate) sẽ rơi xuống re-run thay vì skip.
        existing_polished = read_formatted_polished_output(output_path, job, write_back=True)
        existing_blocking: list[str] = []
        gate_mode = str(getattr(args, "quality_gate", "block") or "block").lower()
        if gate_mode in {"block", "strict"}:
            existing_blocking, existing_warnings = _quality_check(
                existing_polished,
                genre,
                effective_char_map or "",
                f"existing ch{current_chapter}",
                story_id=story_id,
                slug=job_slug,
                story_memory_dir=str(getattr(args, "story_memory_dir", "") or ""),
                source_text=gate_source_text,
                source_language=raw_language,
                args=args,
            )
            if gate_mode == "strict":
                existing_blocking = list(existing_blocking) + list(existing_warnings)
        if existing_blocking:
            log(f"[QUALITY_GATE] existing output failed check → re-running pass: {output_path}")
            output_path.unlink(missing_ok=True)
        else:
            log(f"[SKIP] output exists: {output_path}")
            translated_path = None
            if raw_language in {"zh", "cn", "ko", "kr", "en"}:
                translated_path = (
                    payload.get("translated_text_path")
                    or (Path(args.translated_output_root) / story_slug_for_job(job, input_path) / output_path.name).as_posix()
                )
            existing_translated = (
                read_formatted_output(Path(translated_path), job, write_back=True, label="translated")
                if translated_path and Path(translated_path).exists()
                else None
            )
            _save_chapter_to_db(
                job,
                args,
                polished_text=existing_polished,
                translated_text=existing_translated,
                polished_text_path=output_path.as_posix() if _tmp_out_dir is None else None,
                translated_text_path=translated_path,
                gate_source_text=gate_source_text,
                genre=genre,
                story_id=story_id,
                slug=job_slug,
                char_map=effective_char_map or "",
                raw_language=raw_language,
            )
            if existing_polished:
                maybe_update_translated_chapter_title(job, existing_polished, args=args)
            # Codex finding 3: nếu recap chưa có (worker crash sau write text nhưng trước recap),
            # backfill từ existing_polished trước khi complete job.
            maybe_update_chapter_recap(
                job,
                args,
                slug=job_slug,
                chapter_number=current_chapter,
                polished_text=existing_polished,
                genre=genre,
            )
            repo.complete_story_job(job["id"], result_payload={"skipped": "output_exists"})
            return

    def _build_args_with_char_map(
        model: str, max_chars: int, genre: str = "", repair_hints: str = ""
    ) -> Namespace:
        ns = build_args(args, model, max_chars, genre, story_id=story_id, story_slug=job_slug)
        ns.char_map_file = effective_char_map
        ns.chapter_repair_hints = repair_hints
        # Cho story memory chọn recap các chương < current (continuity qua chương).
        # --no-chapter-recap tắt cả inject (current_chapter=0 → bỏ recap block).
        ns.current_chapter = 0 if getattr(args, "no_chapter_recap", False) else current_chapter
        ns.ctx_tracker = ctx_tracker
        return ns

    translation_engine = resolve_translation_engine(args, raw_language)

    if translation_engine == "novel" and raw_language == "en" and repair_action != "repolish":
        log(f"[NOVEL] 7-pass pipeline ch{current_chapter} engine=novel slug={job_slug}")
        _check_resources(args, label="novel-translate")
        pipeline_result = run_novel_translation_for_job(
            job,
            args,
            source_text=gate_source_text,
            genre=genre,
            slug=job_slug,
            char_map_raw=load_char_map_raw(story_id),
            chapter_number=current_chapter,
        )
        if not (
            pipeline_result.save_eligible
            if pilot_soft_save_enabled(args)
            else pipeline_result.success
        ):
            gate_issues = collect_pipeline_blocking_issues(pipeline_result)
            detail = pipeline_result.error or ", ".join(gate_issues[:5]) or "unknown"
            raise QualityGateError(f"novel pipeline: {detail}", issues=gate_issues)
        polished_text_content = _text_for_polished_store(pipeline_result.polished_text)
        translated_text_content = clean_for_audiobook_tts(pipeline_result.translated_text).strip()
        output_path.write_text(polished_text_content + "\n", encoding="utf-8")
        polished_text_content = _polish_output_with_postfix(
            output_path,
            job,
            args,
            genre=genre,
            char_map_file=effective_char_map or "",
            story_id=story_id,
            slug=job_slug,
            current_chapter=current_chapter,
            ctx_tracker=ctx_tracker,
        ).strip()
        _save_chapter_to_db(
            job,
            args,
            polished_text=polished_text_content,
            translated_text=translated_text_content,
            polished_text_path=output_path.as_posix() if _tmp_out_dir is None else None,
            clear_audio=args.overwrite,
            gate_source_text=gate_source_text,
            genre=genre,
            story_id=story_id,
            slug=job_slug,
            char_map=effective_char_map or "",
            raw_language=raw_language,
            pipeline_result=pipeline_result,
            novel_engine=True,
        )
        translated_chapter_title = maybe_update_translated_chapter_title(
            job, polished_text_content, args=args,
        )
    elif raw_language == "vi" or repair_action == "repolish":
        model = job.get("model") or args.vi_model
        max_chars = int(payload.get("polish_max_chars_per_chunk") or args.polish_max_chars_per_chunk)
        _check_resources(args, label="polish")
        polished_text_content = _gated_pass(
            lambda hints: polish_file(
                input_path,
                output_path,
                _build_args_with_char_map(model, max_chars, genre, hints),
            ),
            lambda: _polish_output_with_postfix(
                output_path,
                job,
                args,
                genre=genre,
                char_map_file=effective_char_map or "",
                story_id=story_id,
                slug=job_slug,
                current_chapter=current_chapter,
                ctx_tracker=ctx_tracker,
            ),
            args=args,
            genre=genre,
            char_map=effective_char_map or "",
            label=f"vi ch{current_chapter}",
            story_id=story_id,
            slug=job_slug,
            chapter_number=current_chapter,
            source_text=gate_source_text,
            # ponytail: repolish EN reads translated_text_content (VI) but paragraph
            # density still follows EN source — use raw_language for structure_drift floor.
            source_language=raw_language,
            cleanup_on_fail=(output_path,),
        )
        polished_text_content = _apply_editor_pass_after_gate(
            polished_text_content,
            output_path=output_path,
            gate_source_text=gate_source_text,
            args=args,
            genre=genre,
            char_map=effective_char_map or "",
            story_id=story_id,
            slug=job_slug,
            current_chapter=current_chapter,
            job=job,
            ctx_tracker=ctx_tracker,
            build_args_fn=_build_args_with_char_map,
            model=model,
            max_chars=max_chars,
            label=f"vi ch{current_chapter}",
        )
        _save_chapter_to_db(
            job,
            args,
            polished_text=polished_text_content,
            polished_text_path=output_path.as_posix() if _tmp_out_dir is None else None,
            clear_audio=args.overwrite,
            gate_source_text=gate_source_text,
            genre=genre,
            story_id=story_id,
            slug=job_slug,
            char_map=effective_char_map or "",
            raw_language=raw_language,
        )
    elif args.single_pass and raw_language == "en":
        # Single-pass EN→VI: translate + polish in one Ollama call.
        single_pass_max_chars = int(payload.get("translate_max_chars_per_chunk") or args.single_pass_max_chars_per_chunk)
        translate_model = job.get("model") or args.translate_model
        _check_resources(args, label="translate")

        def _single_pass_run(hints: str) -> None:
            sp_args = _build_args_with_char_map(translate_model, single_pass_max_chars, genre, hints)
            sp_args.num_ctx = args.single_pass_num_ctx
            single_pass_translate_polish_file(input_path, output_path, sp_args)

        polished_text_content = _gated_pass(
            _single_pass_run,
            lambda: _polish_output_with_postfix(
                output_path,
                job,
                args,
                genre=genre,
                char_map_file=effective_char_map or "",
                story_id=story_id,
                slug=job_slug,
                current_chapter=current_chapter,
                ctx_tracker=ctx_tracker,
            ),
            args=args,
            genre=genre,
            char_map=effective_char_map or "",
            label=f"single-pass ch{current_chapter}",
            story_id=story_id,
            slug=job_slug,
            chapter_number=current_chapter,
            source_text=gate_source_text,
            source_language=raw_language,
            cleanup_on_fail=(output_path,),
        )
        polished_text_content = _apply_editor_pass_after_gate(
            polished_text_content,
            output_path=output_path,
            gate_source_text=gate_source_text,
            args=args,
            genre=genre,
            char_map=effective_char_map or "",
            story_id=story_id,
            slug=job_slug,
            current_chapter=current_chapter,
            job=job,
            ctx_tracker=ctx_tracker,
            build_args_fn=_build_args_with_char_map,
            model=translate_model,
            max_chars=single_pass_max_chars,
            label=f"single-pass ch{current_chapter}",
        )
        _save_chapter_to_db(
            job,
            args,
            polished_text=polished_text_content,
            polished_text_path=output_path.as_posix() if _tmp_out_dir is None else None,
            clear_audio=args.overwrite,
            gate_source_text=gate_source_text,
            genre=genre,
            story_id=story_id,
            slug=job_slug,
            char_map=effective_char_map or "",
            raw_language=raw_language,
        )
        # For single-pass, polished output IS the translated output — use it for chapter title and char-map.
        translated_chapter_title = maybe_update_translated_chapter_title(job, polished_text_content, args=args)
        effective_char_map = maybe_auto_update_char_map(
            job,
            args,
            slug=job_slug,
            current_chapter=current_chapter,
            existing_char_map=effective_char_map,
            text_source="polished",
            genre=genre,
        )
        if effective_char_map:
            log(f"[CHAR_MAP] {effective_char_map} (story_id={story_id})")
    else:
        if args.single_pass and raw_language != "en":
            log(f"[SINGLE_PASS] WARNING: --single-pass only supports EN; raw_language={raw_language!r} → falling back to two-pass")
        translate_model = job.get("model") or args.translate_model
        translate_max_chars = int(payload.get("translate_max_chars_per_chunk") or args.translate_max_chars_per_chunk)
        polish_max_chars = int(payload.get("polish_max_chars_per_chunk") or args.polish_max_chars_per_chunk)
        no_save = getattr(args, "no_save_files", False)
        if no_save:
            _trans_tmp = tempfile.NamedTemporaryFile(suffix=".txt", delete=False, mode="w", encoding="utf-8")
            translated_path = Path(_trans_tmp.name)
            _trans_tmp.close()
        else:
            translated_path = Path(args.translated_output_root) / story_slug_for_job(job, input_path) / output_path.name
            translated_path.parent.mkdir(parents=True, exist_ok=True)
        _check_resources(args, label="translate")
        # Gate translate trước: nếu bản dịch còn blocking issues sau retries thì
        # fail sớm, không tốn polish pass. DB write của translated DỜI xuống sau
        # khi polished cũng pass gate — chapter fail không ghi gì vào DB.
        translated_text_content = _gated_pass(
            lambda hints: translate_file(
                input_path,
                translated_path,
                _build_args_with_char_map(translate_model, translate_max_chars, genre, hints),
            ),
            lambda: _fix_pronouns_for_genre(
                read_formatted_output(translated_path, job, write_back=True, label="translated"),
                genre,
                translated_path,
            ),
            args=args,
            genre=genre,
            char_map=effective_char_map or "",
            label=f"translate ch{current_chapter}",
            story_id=story_id,
            slug=job_slug,
            chapter_number=current_chapter,
            source_text=gate_source_text,
            source_language=raw_language,
            cleanup_on_fail=(translated_path,),
        )
        effective_char_map = maybe_auto_update_char_map(
            job,
            args,
            slug=job_slug,
            current_chapter=current_chapter,
            existing_char_map=effective_char_map,
            text_source=char_map_text_source,
            genre=genre,
        )
        if effective_char_map:
            log(f"[CHAR_MAP] {effective_char_map} (story_id={story_id})")
        genre = resolve_genre(job, effective_char_map)
        mode = post_translate_mode(job, args)
        if mode == "copy":
            def _copy_pass(_hints: str = "") -> None:
                output_path.parent.mkdir(parents=True, exist_ok=True)
                output_path.write_text(clean_for_audiobook_tts(translated_text_content).strip() + "\n", encoding="utf-8")
                log(f"[COPY] translated output reused as polished output: {output_path}")

            # Copy là deterministic — không retry; translated đã pass gate nên chỉ check 1 lần.
            _copy_args = Namespace(**vars(args))
            _copy_args.chapter_quality_retries = 0
            polished_text_content = _gated_pass(
                _copy_pass,
                lambda: _polish_output_with_postfix(
                    output_path,
                    job,
                    args,
                    genre=genre,
                    char_map_file=effective_char_map or "",
                    story_id=story_id,
                    slug=job_slug,
                    current_chapter=current_chapter,
                    ctx_tracker=ctx_tracker,
                ),
                args=_copy_args,
                genre=genre,
                char_map=effective_char_map or "",
                label=f"copy ch{current_chapter}",
                story_id=story_id,
                slug=job_slug,
                source_text=gate_source_text,
                source_language=raw_language,
                cleanup_on_fail=(output_path, translated_path) if no_save else (output_path,),
            )
        else:
            # Unload translate model trước khi load polish model để tránh chiếm VRAM cùng lúc.
            if translate_model != args.vi_model:
                unload_ollama_model(args.ollama_url, translate_model)
            _check_resources(args, label="polish", unloaded_model=translate_model if translate_model != args.vi_model else "")
            polished_text_content = _gated_pass(
                lambda hints: polish_file(
                    translated_path,
                    output_path,
                    _build_args_with_char_map(args.vi_model, polish_max_chars, genre, hints),
                ),
                lambda: _polish_output_with_postfix(
                    output_path,
                    job,
                    args,
                    genre=genre,
                    char_map_file=effective_char_map or "",
                    story_id=story_id,
                    slug=job_slug,
                    current_chapter=current_chapter,
                    ctx_tracker=ctx_tracker,
                ),
                args=args,
                genre=genre,
                char_map=effective_char_map or "",
                label=f"two-pass ch{current_chapter}",
                story_id=story_id,
                slug=job_slug,
                chapter_number=current_chapter,
                source_text=gate_source_text,
                source_language=raw_language,
                cleanup_on_fail=(output_path, translated_path) if no_save else (output_path,),
            )
            polished_text_content = _apply_editor_pass_after_gate(
                polished_text_content,
                output_path=output_path,
                gate_source_text=gate_source_text,
                args=args,
                genre=genre,
                char_map=effective_char_map or "",
                story_id=story_id,
                slug=job_slug,
                current_chapter=current_chapter,
                job=job,
                ctx_tracker=ctx_tracker,
                build_args_fn=_build_args_with_char_map,
                model=args.vi_model,
                max_chars=polish_max_chars,
                label=f"two-pass ch{current_chapter}",
            )
        # Discard temp translated file only after polish finishes reading it.
        if no_save:
            translated_path.unlink(missing_ok=True)
        _save_chapter_to_db(
            job,
            args,
            polished_text=polished_text_content,
            translated_text=translated_text_content,
            polished_text_path=output_path.as_posix() if _tmp_out_dir is None else None,
            translated_text_path=None if no_save else translated_path.as_posix(),
            clear_audio=args.overwrite,
            gate_source_text=gate_source_text,
            genre=genre,
            story_id=story_id,
            slug=job_slug,
            char_map=effective_char_map or "",
            raw_language=raw_language,
        )
        translated_chapter_title = maybe_update_translated_chapter_title(job, polished_text_content, args=args)

    # Incremental char-map update: extract nhân vật mới từ chapter vừa polished.
    # Chạy sau mỗi chapter để char-map dần dày context cho các chapter tiếp theo.
    polished_text_content = locals().get("polished_text_content") or ""
    if polished_text_content and current_chapter > 0:
        _run_incremental_char_map(
            polished_text=polished_text_content,
            chapter_num=current_chapter,
            char_map_path=effective_char_map or "",
            story_id=story_id,
            slug=job_slug,
            genre=genre,
            args=args,
        )
        # Rolling recap: chương sau sẽ thấy tóm tắt chương này trong prompt.
        maybe_update_chapter_recap(
            job,
            args,
            slug=job_slug,
            chapter_number=current_chapter,
            polished_text=polished_text_content,
            genre=genre,
        )

    repo.complete_story_job(
        job["id"],
        result_payload={
            "output_path": output_path.as_posix(),
            "raw_language": raw_language,
            "translated_chapter_title": locals().get("translated_chapter_title") or None,
            **({"single_pass": True} if args.single_pass and raw_language == "en" else {}),
            "ctx_metrics": ctx_tracker.to_payload(),
        },
    )
    cm = ctx_tracker.to_payload()
    log(
        f"[CTX_SUMMARY] ch{current_chapter} prompt_eval_max={cm['prompt_eval_max']} "
        f"ctx_pct_max={cm['ctx_pct_max']}% compact_retries={cm['compact_retries']} "
        f"ollama_calls={cm['ollama_calls']} term_fix_calls={cm['term_fix_calls']}"
    )
    if cm.get("ctx_alert"):
        log(
            f"[CTX_ALERT] ch{current_chapter} ctx_pct_max={cm['ctx_pct_max']}% "
            f">= threshold {cm.get('ctx_alert_threshold', 70)}% — review prompt size or raise num_ctx"
        )
    polished_text_content = locals().get("polished_text_content") or ""
    if polished_text_content and story_id and current_chapter > 0:
        broadcast_chapter_update(story_id=story_id, chapter_number=current_chapter)
    log(f"[DONE] {job['id']} -> {output_path}")

    if input_is_temp:
        input_path.unlink(missing_ok=True)
    if _tmp_out_dir is not None:
        _tmp_out_dir.cleanup()


def _auto_enqueue_pending_polish_jobs(args: argparse.Namespace) -> int:
    """Legacy no-op: polish claims chapters by flags (no story_jobs materialize)."""
    if not getattr(args, "auto_enqueue_pending", False):
        return 0
    from polish_job_enqueue import enqueue_pending_polish_jobs

    return enqueue_pending_polish_jobs(
        args,
        reason="auto_enqueue_pending",
        log_fn=log,
    )


def process_soft_edit_job(job: dict, args: argparse.Namespace) -> None:
    """Handle soft_edit_chapter — auto-apply on gate when spawned from quality repair."""
    from soft_edit_pass import process_soft_edit_for_chapter, resolve_soft_edit_db_overwrite

    payload = job.get("payload") or {}
    chapter_id = str(job.get("chapter_id") or "")
    overwrite = resolve_soft_edit_db_overwrite(payload)
    if bool(payload.get("overwrite")) and not overwrite and not payload.get("auto_apply_on_gate"):
        log(
            f"[SOFT_EDIT] chapter={chapter_id} forcing overwrite=false "
            "(need SOFT_EDIT_AUTO_OVERWRITE=1 or payload.human_approved_overwrite)"
        )
    if payload.get("auto_apply_on_gate") and overwrite:
        log(f"[SOFT_EDIT] chapter={chapter_id} auto_apply_on_gate=1 (write if gate passes)")
    result = process_soft_edit_for_chapter(
        chapter_id,
        overwrite=overwrite,
        model=str(payload.get("model") or job.get("model") or getattr(args, "soft_edit_model", "") or ""),
        ollama_url=str(getattr(args, "ollama_url", "http://127.0.0.1:11434")),
        max_edit_ratio=float(payload.get("max_edit_ratio") or 0.10),
        num_ctx=int(getattr(args, "num_ctx", 8192) or 8192),
        timeout=int(getattr(args, "timeout", 600) or 600),
        temperature=float(getattr(args, "soft_edit_temperature", 0.2) or 0.2),
        export_dir=str(payload.get("export_dir") or getattr(args, "soft_edit_export_dir", "") or ""),
        fingerprint=str(payload.get("soft_edit_fingerprint") or ""),
        genre_override=str(payload.get("genre") or ""),
        voice_match_mode=str(
            payload.get("voice_match_mode") or os.environ.get("VOICE_MATCH_MODE") or "warn"
        ),
        edit_mode=str(payload.get("edit_mode") or "stiff_paragraphs"),
        auto_apply_on_gate=bool(payload.get("auto_apply_on_gate")),
    )
    # Soft-edit never marks chapter quality as fully passed (meaning gate stays separate).
    repo.complete_story_job(
        job["id"],
        result_payload={
            "soft_edit_outcome": result.get("outcome"),
            "soft_edit": result,
            "quality_passed": False,
            "auto_apply_on_gate": bool(payload.get("auto_apply_on_gate")),
            "db_written": bool(result.get("db_written")),
        },
    )
    log(
        f"[SOFT_EDIT] ch{result.get('chapter_number')} outcome={result.get('outcome')} "
        f"export={result.get('export_dir')} write={result.get('db_written')} "
        f"gate={(result.get('auto_gate') or {}).get('decision')}"
    )


def run_one(job: dict, args: argparse.Namespace) -> None:
    # Clone per job so QUALITY_LOOP overwrite/hints cannot leak across chapters/workers.
    args = argparse.Namespace(**vars(args))
    label = job_progress_label(job)
    payload = job.get("payload") or {}
    story_id = str(job.get("story_id") or "")
    slug = str(payload.get("story_slug") or "")
    genre = str(payload.get("genre") or "")
    chapter_number = int(payload.get("chapter_number") or 0)
    inline_retries = max(0, int(getattr(args, "quality_inline_retries", 1)))

    if str(job.get("job_type") or "") == "soft_edit_chapter":
        try:
            log(f"[START] soft_edit {label} | job={job.get('id')}")
            process_soft_edit_job(job, args)
        except Exception as exc:  # noqa: BLE001
            log(f"[ERROR] soft_edit {label} | job={job.get('id')}: {exc}")
            repo.fail_story_job(job["id"], str(exc), retry_delay_seconds=args.retry_delay)
        return

    def _on_quality_gate_fail(exc: QualityGateError) -> list[str]:
        issues = list(exc.issues) or [str(exc)]
        _maybe_record_quality_catchup(
            story_id=story_id,
            slug=slug,
            args=args,
            genre=genre or resolve_genre(job, str(payload.get("char_map_file") or "")),
            chapter_number=chapter_number,
            issues=issues,
        )
        _maybe_record_pipeline_gotchas(
            issues,
            source="polish_worker",
            context=f"story={story_id} ch={chapter_number}",
        )
        return issues

    try:
        log(
            f"[START] {label} | job={job.get('id')} | "
            f"raw_language={(job.get('payload') or {}).get('raw_language', 'vi')}"
        )
        process_job(job, args)
    except repo.StalePolishClaimError as exc:
        # Lost soft-lock lease — do not retry quality or enqueue repair for this worker.
        log(f"[STALE_CLAIM] {label} | job={job.get('id')}: {exc}")
        repo.complete_story_job(
            job["id"],
            result_payload={"skipped": "stale_polish_claim", "error": str(exc)},
        )
        return
    except QualityGateError as exc:
        log(f"[ERROR] {label} | job={job.get('id')}: {exc}")
        issues = _on_quality_gate_fail(exc)

        # Style-only → enqueue soft_edit; do not burn inline full-rewrite retries.
        style_only = bool(issues) and all(_is_style_surface_issue(i) for i in issues)
        if not style_only:
            for inline_i in range(inline_retries):
                log(f"[QUALITY_LOOP] inline retry {inline_i + 1}/{inline_retries} (context updated)")
                args.overwrite = True
                args.chapter_repair_hints = build_repair_hints(issues)
                try:
                    process_job(job, args)
                    log(f"[QUALITY_LOOP] ch{chapter_number} passed after inline retry")
                    return
                except QualityGateError as exc2:
                    log(f"[ERROR] {label} inline retry failed: {exc2}")
                    issues = _on_quality_gate_fail(exc2)
                    if issues and all(_is_style_surface_issue(i) for i in issues):
                        break

        chapter_id = str(job.get("chapter_id") or "")
        if getattr(args, "auto_quality_repair", True) and chapter_id:
            try:
                from quality_remediation import request_chapter_repair

                rep = request_chapter_repair(chapter_id, issues)
                if rep.get("ok") and rep.get("action") == "soft_edit":
                    # Close polish job without pending reclaim — soft_edit owns the follow-up.
                    repo.complete_story_job(
                        job["id"],
                        result_payload={
                            "soft_edit_enqueued": True,
                            "quality_passed": False,
                            "pending_soft_edit": True,
                            # Compat: older monitors still look for pending_human_gate
                            "pending_human_gate": True,
                            "soft_edit_job_id": rep.get("job_id"),
                            "gate_error": str(exc),
                            "issues": issues[:20],
                            "repair": rep,
                        },
                    )
                    log(
                        f"[AUTO_REPAIR] ch{chapter_number}: enqueued soft_edit_chapter "
                        f"job={rep.get('job_id')} deduped={bool(rep.get('deduped'))} "
                        f"(auto_apply_on_gate; polish job closed — soft_edit follows)"
                    )
                    return
                repo.fail_story_job(job["id"], str(exc), retry_delay_seconds=0)
                if rep.get("ok") and not rep.get("skipped"):
                    log(
                        f"[AUTO_REPAIR] ch{chapter_number}: enqueued {rep.get('action', 'repolish')} "
                        f"(attempt {rep.get('attempts', '?')}/{rep.get('max_attempts', '?')})"
                    )
                    return
                log(f"[AUTO_REPAIR] ch{chapter_number}: {rep.get('error') or rep.get('message') or 'skipped'}")
            except Exception as repair_exc:  # noqa: BLE001
                log(f"[AUTO_REPAIR WARN] {repair_exc}")
        repo.fail_story_job(job["id"], str(exc), retry_delay_seconds=args.retry_delay)
    except Exception as exc:
        log(f"[ERROR] {label} | job={job.get('id')}: {exc}")
        repo.fail_story_job(job["id"], str(exc), retry_delay_seconds=args.retry_delay)


def main() -> None:
    # Tip tốc độ: đặt OLLAMA_FLASH_ATTENTION=1 trong môi trường chạy Ollama để giảm
    # 20-40% inference time nhờ Flash Attention 2. Không cần thay đổi code.
    # Ví dụ: OLLAMA_FLASH_ATTENTION=1 ollama serve
    parser = argparse.ArgumentParser(
        description="Worker polish/translate: claim chapters by flags (default) + soft_edit via story_jobs."
    )
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--batch-size", type=int, default=0, help="0 means use --workers.")
    parser.add_argument(
        "--source-code",
        action="append",
        default=[],
        help="Only claim jobs for this source_code. Repeat for multiple sources.",
    )
    parser.add_argument(
        "--story-id",
        action="append",
        default=[],
        help="Only claim jobs for this story id. Repeat for multiple stories.",
    )
    parser.add_argument(
        "--job-types",
        default="polish_chapter,soft_edit_chapter",
        help="Comma-separated job types to claim (default: polish_chapter,soft_edit_chapter).",
    )
    parser.add_argument(
        "--soft-edit-model",
        default=os.environ.get("SOFT_EDIT_MODEL", "qwen3.5:9b"),
        help="Model for soft_edit_chapter jobs.",
    )
    parser.add_argument(
        "--soft-edit-export-dir",
        default="",
        help="Optional base export dir for soft_edit_chapter jobs.",
    )
    parser.add_argument(
        "--claim-order",
        choices=("fifo", "newest-story", "non-vi-first", "non-vi-rank-tier"),
        default="non-vi-rank-tier",
        help=(
            "Job claim order: fifo=oldest job first; newest-story=newest stories first; "
            "non-vi-first=EN/ZH/KO sources before VI-only polish; "
            "non-vi-rank-tier=non-VI first, then rank tiers 1-3/4-6/… across sources (default)."
        ),
    )
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--idle-sleep", type=float, default=3.0)
    parser.add_argument("--idle-log-interval", type=float, default=30.0, help="Seconds between idle queue logs. Use 0 to disable.")
    parser.add_argument("--retry-delay", type=int, default=120)
    parser.add_argument("--worker-id", default=f"polish-{socket.gethostname()}")
    parser.add_argument("--ollama-url", default="http://127.0.0.1:11434")
    parser.add_argument("--vi-model", default=os.environ.get("POLISH_VI_MODEL", "qwen3:14b"))
    parser.add_argument("--translate-model", default=os.environ.get("POLISH_TRANSLATE_MODEL", "qwen3:14b"))
    parser.add_argument("--story-model", default="", help="Model riêng cho story title/author/description; mặc định dùng --translate-model.")
    parser.add_argument("--translated-output-root", default="story_data/translated")
    parser.add_argument("--temperature", type=float, default=0.25)
    parser.add_argument("--num-ctx", type=int, default=16384,
                        help="Ollama num_ctx per request (default 16384; also respects OLLAMA_CONTEXT_LENGTH env).")
    parser.add_argument("--timeout", type=int, default=300)
    parser.add_argument("--retries", type=int, default=3)
    parser.add_argument("--keep-alive", default="30m")
    parser.add_argument("--max-quality-retries", type=int, default=2,
                        help="Số lần retry khi chunk polish fail quality check (CJK/EN còn sót, sai đại từ...). Default: 2.")
    parser.add_argument(
        "--auto-quality-repair",
        action=argparse.BooleanOptionalAction,
        default=os.environ.get("POLISH_AUTO_QUALITY_REPAIR", "1").lower() not in {"0", "false", "no"},
        help="Khi quality gate fail: ghi catchup + auto enqueue repolish/retranslate (default: on).",
    )
    parser.add_argument(
        "--auto-quality-loop",
        action=argparse.BooleanOptionalAction,
        default=os.environ.get("POLISH_AUTO_QUALITY_LOOP", "1").lower() not in {"0", "false", "no"},
        help="Học glossary/char-map giữa các lần retry quality gate (default: on).",
    )
    parser.add_argument(
        "--quality-inline-retries",
        type=int,
        default=int(os.environ.get("POLISH_QUALITY_INLINE_RETRIES", "1")),
        help="Số lần retry toàn job trong run_one sau gate fail + học context (default: 1).",
    )
    parser.add_argument(
        "--auto-enqueue-pending",
        action=argparse.BooleanOptionalAction,
        default=os.environ.get("POLISH_AUTO_ENQUEUE", "0").lower() in {"1", "true", "yes"},
        help="Legacy: materialize polish_chapter vào story_jobs khi idle (default: off). "
        "Worker mặc định claim trực tiếp chapters (is_downloaded AND NOT is_polished).",
    )
    parser.add_argument(
        "--enqueue-from-chapter",
        type=int,
        default=int(os.environ.get("POLISH_ENQUEUE_FROM", "0") or "0"),
        help="Giới hạn auto-enqueue từ chapter (0 = dùng quality_pilot_from trong metadata nếu có).",
    )
    parser.add_argument(
        "--enqueue-to-chapter",
        type=int,
        default=int(os.environ.get("POLISH_ENQUEUE_TO", "0") or "0"),
        help="Giới hạn auto-enqueue đến chapter (0 = dùng quality_pilot_to trong metadata nếu có).",
    )
    parser.add_argument(
        "--auto-enqueue-limit",
        type=int,
        default=int(os.environ.get("POLISH_AUTO_ENQUEUE_LIMIT", "20") or "20"),
        help="Số chapter tối đa enqueue mỗi lần idle (default: 20).",
    )
    parser.add_argument(
        "--quality-gate",
        choices=("strict", "block", "warn", "off"),
        default=os.environ.get("POLISH_QUALITY_GATE", "strict"),
        help="strict: block+retry cả warnings (default). block: chỉ blocking. warn/off: legacy.",
    )
    parser.add_argument(
        "--chapter-quality-retries",
        type=int,
        default=int(os.environ.get("POLISH_CHAPTER_QUALITY_RETRIES", "2")),
        help="Số lần re-run TOÀN BỘ pass khi chapter fail quality gate. Default: 2.",
    )
    parser.add_argument("--llm-judge", choices=("off", "warn", "block"), default="warn",
                        help="LLM judge (sampled semantic QA) sau khi deterministic checks pass. "
                             "warn: log major issues, vẫn ghi DB (default — đang calibrate). "
                             "block: re-run pass với repair hints, chỉ có tác dụng khi --quality-gate block. off: tắt.")
    parser.add_argument(
        "--translation-engine",
        choices=("auto", "legacy", "novel"),
        default=os.environ.get("POLISH_TRANSLATION_ENGINE", "auto"),
        help="EN translate path: novel=7-pass pipeline; legacy=translate_file+polish_file; "
             "auto=novel for en, legacy for zh/ko/vi.",
    )
    parser.add_argument("--novel-chunk-size", type=int, default=1800)
    parser.add_argument("--novel-skip-final-qa", action="store_true", help="Debug: skip novel FinalQA")
    parser.add_argument("--novel-skip-polish", action="store_true", help="Debug: skip novel polish pass")
    parser.add_argument("--judge-model", default="",
                        help="Model cho LLM judge. Mặc định dùng --translate-model.")
    parser.add_argument(
        "--editor-pass",
        choices=("off", "sample", "failed", "polish", "strict", "always"),
        default=os.environ.get("POLISH_EDITOR_PASS", "off"),
        help="Sau quality gate: editor review + polish-only fix (ainovel editor loop). "
             "sample=1/5 ch, polish=1/3 ch, failed=chapters with warnings.",
    )
    parser.add_argument(
        "--editor-model",
        default=os.environ.get("QUALITY_EDITOR_MODEL", ""),
        help="Model cho editor review / editor polish pass (mặc định judge/translate model).",
    )
    parser.add_argument("--no-auto-glossary", action="store_true",
                        help="Tắt auto seed/update terminology glossary (story memory).")
    parser.add_argument(
        "--no-chunk-glossary",
        action="store_true",
        help="Tắt per-chunk glossary supplement trong translate (Phase 2 resolver).",
    )
    parser.add_argument(
        "--legacy-chapter-title-llm",
        action="store_true",
        help="Dùng LLM dịch chapter title từ source EN (legacy). Mặc định: lấy dòng đầu polished.",
    )
    parser.add_argument("--no-chapter-recap", action="store_true",
                        help="Tắt rolling recap (tóm tắt chương trước inject vào prompt chương sau).")
    parser.add_argument("--glossary-update-interval", type=int, default=20,
                        help="Incremental glossary update mỗi N chapters. Default: 20.")
    parser.add_argument("--prompt-profile", choices=("fast", "full"), default="full")
    parser.add_argument("--polish-mode", choices=("llm", "clean"), default="llm")
    parser.add_argument(
        "--post-translate",
        choices=("polish", "copy"),
        default="polish",
        help="Sau khi dịch raw khác tiếng Việt: polish bằng LLM, hoặc copy bản dịch sang polished output.",
    )
    parser.add_argument("--polish-max-chars-per-chunk", type=int, default=2800)
    parser.add_argument("--translate-max-chars-per-chunk", type=int, default=2000)
    parser.add_argument(
        "--story-memory-max-chars",
        type=int,
        default=2800,
        help="Cap story memory/glossary block injected per chunk (default 2800 — tránh tràn num_ctx).",
    )
    parser.add_argument(
        "--single-pass",
        action="store_true",
        default=False,
        help=(
            "Gộp translate+polish thành 1 Ollama call (EN source only). "
            "KO/ZH tự động fall through sang two-pass. "
            "Dùng --single-pass-num-ctx để override num_ctx cho single-pass."
        ),
    )
    parser.add_argument(
        "--single-pass-num-ctx",
        type=int,
        default=16384,
        help="num_ctx cho single-pass mode (default 16384; aligned with --num-ctx / OLLAMA_CONTEXT_LENGTH).",
    )
    parser.add_argument(
        "--single-pass-max-chars-per-chunk",
        type=int,
        default=2000,
        help="Chunk size cho single-pass (default 2000 chars EN; nhỏ hơn two-pass để fit num_ctx).",
    )
    parser.add_argument(
        "--min-output-ratio",
        type=float,
        default=0.70,
        help=(
            "Ngưỡng fallback: nếu output ngắn hơn X%% input (ký tự, bỏ whitespace), dùng lại chunk raw. "
            "0.70 = an toàn; 0 = tắt kiểm tra."
        ),
    )
    parser.add_argument(
        "--char-map-file",
        default="",
        help=(
            "File nhân vật (character map) inject vào system prompt. "
            "VD: story_data/char_maps/21180-vinh-thoai-hiep-si.txt"
        ),
    )
    parser.add_argument(
        "--story-memory-dir",
        default="",
        help=(
            "Root story memory hoặc thư mục memory cụ thể dùng chung cho worker. "
            "Nếu bỏ trống, mỗi job tự tìm theo story_data/story_memory/{story_id}-{slug}."
        ),
    )
    parser.add_argument(
        "--fail-on-story-memory-issues",
        action="store_true",
        help="Nếu story memory QA phát hiện lỗi tên/thuật ngữ/register, fail job thay vì chỉ cảnh báo.",
    )
    parser.add_argument(
        "--no-auto-char-map",
        action="store_true",
        help="Tắt tất cả auto char-map (cả batch lẫn incremental).",
    )
    parser.add_argument(
        "--no-batch-char-map",
        action="store_true",
        default=bool(int(os.environ.get("POLISH_NO_BATCH_CHAR_MAP", "1"))),
        help=(
            "Tắt batch char-map builder (build_char_map_from_story.py). "
            "Incremental per-chapter vẫn chạy sau mỗi chapter polish xong. Default: ON. "
            "Tắt bằng POLISH_NO_BATCH_CHAR_MAP=0 hoặc bỏ flag khi cần full rescan."
        ),
    )
    parser.add_argument(
        "--char-map-update-interval",
        type=int,
        default=0,
        help=(
            "Batch deep-scan char map sau mỗi N chapter (via build_char_map_from_story). "
            "0 (default) = tắt batch — chỉ dùng incremental per-chapter update. "
            "Dùng khi cần re-scan nhiều chapter cùng lúc."
        ),
    )
    parser.add_argument(
        "--no-incremental-char-map",
        action="store_true",
        help=(
            "Tắt incremental char-map update per-chapter. "
            "Char-map chỉ được tạo/cập nhật qua --char-map-update-interval (batch) "
            "hoặc manual CLI extract_char_map.py."
        ),
    )
    parser.add_argument(
        "--char-map-text-source",
        choices=("auto", "raw", "translated", "polished"),
        default="auto",
        help="Nguồn text để auto build char-map. auto=raw cho VI, translated cho raw khác tiếng Việt.",
    )
    parser.add_argument(
        "--char-map-min-frequency",
        type=int,
        default=1,
        help="Tần suất tối thiểu để candidate name được gửi vào LLM khi build char-map.",
    )
    parser.add_argument("--char-map-sample-chapters", type=int, default=30, help="Legacy no-op: giữ để tương thích CLI cũ.")
    parser.add_argument("--char-map-model", default="", help="Model dùng riêng để build char map; mặc định dùng --vi-model.")
    parser.add_argument(
        "--char-map-lookahead",
        type=int,
        default=10,
        help=(
            "Số chapter raw pre-extract trước chapter hiện tại (sliding window). "
            "VD: 10 → khi dịch ch11, char-map đã có raw data đến ch21. "
            "0 = tắt lookahead. Default: 10."
        ),
    )
    parser.add_argument(
        "--char-map-timeout",
        type=int,
        default=90,
        help="Timeout (giây) cho mỗi LLM call trong char-map update (incremental hoặc batch). Default: 90.",
    )
    parser.add_argument(
        "--char-map-create-cooldown",
        type=int,
        default=30,
        help=(
            "Sau khi char map build lần đầu thất bại, skip retry trong N chapter. "
            "Ngăn worker spam Ollama khi model bận. Mặc định 30."
        ),
    )
    parser.add_argument(
        "--min-vram-mb",
        type=int,
        default=0,
        help="VRAM tối thiểu (MB) trước khi gọi model. 0 = không check VRAM (dùng khi không có nvidia-smi hoặc GPU không đủ lớn để đặt ngưỡng cố định).",
    )
    parser.add_argument(
        "--max-cpu-pct",
        type=float,
        default=90.0,
        help="CPU%% tối đa cho phép trước khi gọi model. Nếu vượt ngưỡng, worker sẽ chờ.",
    )
    parser.add_argument(
        "--min-ram-mb",
        type=int,
        default=1500,
        help="RAM tự do tối thiểu (MB) trước khi gọi model.",
    )
    parser.add_argument(
        "--resource-wait",
        type=int,
        default=600,
        help="Số giây tối đa chờ tài nguyên trước khi báo lỗi (default: 600).",
    )
    parser.add_argument(
        "--resource-poll",
        type=int,
        default=20,
        help="Khoảng cách giữa các lần kiểm tra tài nguyên (giây, default: 20).",
    )
    parser.add_argument(
        "--no-resource-check",
        action="store_true",
        help="Bỏ qua toàn bộ kiểm tra tài nguyên GPU/CPU/RAM.",
    )
    parser.add_argument(
        "--term-fix-pass",
        choices=("auto", "on", "off"),
        default=os.environ.get("POLISH_TERM_FIX_PASS", "auto"),
        help="Post-polish LLM pass for glossary/pronoun only (auto=when story-memory QA fails).",
    )
    parser.add_argument(
        "--term-fix-max-chars",
        type=int,
        default=3200,
        help="Max chars per chunk in term-fix pass (default 3200).",
    )
    parser.add_argument(
        "--term-fix-story-memory-max-chars",
        type=int,
        default=1200,
        help="Glossary cap in term-fix pass (default 1200).",
    )
    parser.add_argument("--overwrite", action="store_true")
    parser.add_argument(
        "--log-level",
        default=os.environ.get("POLISH_LOG_LEVEL", "INFO"),
        choices=("DEBUG", "INFO", "WARNING"),
        help="Logging level for novel pipeline and subprocess modules. Default: INFO (env POLISH_LOG_LEVEL).",
    )
    parser.add_argument(
        "--no-save-files",
        action="store_true",
        default=bool(int(os.environ.get("POLISH_NO_SAVE_FILES", "1"))),
        help="DB-only mode: write translated/polished output to temp, save content to DB, discard files. Default: ON.",
    )
    args = parser.parse_args()

    args.num_ctx = resolve_num_ctx(args.num_ctx, default=16384)
    args.single_pass_num_ctx = resolve_num_ctx(args.single_pass_num_ctx, default=args.num_ctx)

    setup_pipeline_io(log_level=getattr(logging, str(args.log_level).upper(), logging.INFO))

    if args.workers < 1:
        raise SystemExit("--workers must be >= 1")

    job_types = [t.strip() for t in str(getattr(args, "job_types", "") or "").split(",") if t.strip()]
    if not job_types:
        job_types = ["polish_chapter", "soft_edit_chapter"]
    args.job_types = job_types

    for jt in job_types:
        if jt == "polish_chapter":
            continue
        stale_reset = repo.reset_stale_running_jobs(jt, stale_after_minutes=120)
        if stale_reset:
            log(f"[STARTUP] reset {stale_reset} stale running {jt} jobs back to pending")
    if "polish_chapter" in job_types:
        stale_chapters = repo.reset_stale_polish_claims(stale_after_minutes=120)
        if stale_chapters:
            log(f"[STARTUP] reset {stale_chapters} stale chapter polish claims")

    batch_size = args.batch_size or args.workers
    source_label = ",".join(args.source_code) if args.source_code else "all"
    story_label = ",".join(args.story_id) if args.story_id else "all"
    claim_order = {
        "fifo": "fifo",
        "newest-story": "newest_story",
        "non-vi-first": "non_vi_first",
        "non-vi-rank-tier": "non_vi_rank_tier",
    }[args.claim_order]
    log(
        f"worker={args.worker_id}, workers={args.workers}, batch_size={batch_size}, "
        f"source={source_label}, story={story_label}, claim_order={args.claim_order}, "
        f"job_types={','.join(job_types)}, "
        f"num_ctx={args.num_ctx}, term_fix={args.term_fix_pass}, "
        f"quality_loop={getattr(args, 'auto_quality_loop', True)}, "
        f"inline_retries={getattr(args, 'quality_inline_retries', 1)}, "
        f"auto_enqueue={getattr(args, 'auto_enqueue_pending', False)}, "
        f"polish_claim=chapters"
    )

    if getattr(args, "auto_enqueue_pending", False):
        _auto_enqueue_pending_polish_jobs(args)

    def _claim_batch(claim_limit: int) -> list[dict]:
        jobs: list[dict] = []
        remaining = claim_limit
        if remaining > 0 and "polish_chapter" in job_types:
            chapter_jobs = repo.claim_unpolished_chapters(
                args.worker_id,
                limit=remaining,
                source_codes=args.source_code,
                story_ids=args.story_id,
                claim_order=claim_order,
            )
            jobs.extend(chapter_jobs)
            remaining = claim_limit - len(jobs)
        queue_types = [t for t in job_types if t != "polish_chapter"]
        if remaining > 0 and queue_types:
            jobs.extend(
                repo.claim_story_jobs(
                    queue_types,
                    args.worker_id,
                    limit=remaining,
                    source_codes=args.source_code,
                    story_ids=args.story_id,
                    claim_order=claim_order,
                )
            )
        return jobs

    with ThreadPoolExecutor(max_workers=args.workers) as executor:
        in_flight: dict[Future[None], str] = {}
        claimed_once = False
        last_idle_log = 0.0

        while True:
            can_claim = not (args.once and claimed_once)
            available_slots = args.workers - len(in_flight)

            if can_claim and available_slots > 0:
                claim_limit = min(batch_size, available_slots)
                jobs = _claim_batch(claim_limit)
                if args.once:
                    claimed_once = True
                if jobs:
                    log(f"[CLAIM] count={len(jobs)} worker={args.worker_id}")
                    for job in jobs:
                        log(f"[CLAIM] next → {job_progress_label(job)}")
                for job in jobs:
                    future = executor.submit(run_one, job, args)
                    in_flight[future] = str(job.get("id"))

            if not in_flight:
                if args.once:
                    log("No pending polish chapters / soft_edit jobs.")
                    return
                if getattr(args, "auto_enqueue_pending", False):
                    _auto_enqueue_pending_polish_jobs(args)
                now = time.monotonic()
                if args.idle_log_interval > 0 and now - last_idle_log >= args.idle_log_interval:
                    log(
                        "[IDLE] no eligible work "
                        f"types={','.join(job_types)} source={source_label} story={story_label} "
                        "(polish: is_downloaded AND NOT is_polished; soft_edit: story_jobs pending)"
                    )
                    last_idle_log = now
                time.sleep(args.idle_sleep)
                continue

            done, _ = wait(in_flight, return_when=FIRST_COMPLETED)
            for future in done:
                in_flight.pop(future, None)
                future.result()


if __name__ == "__main__":
    main()
