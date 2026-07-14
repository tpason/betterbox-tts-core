"""Novel Translation Pipeline — Orchestrator.

Chains all 7 passes for one chapter:
  1. Segmenter       → Chunk list with stable IDs + risk scores
  2. Resolver        → pronoun/speaker JSON (high/medium risk only)
  3. Translator      → [{line_id, text_vi}]
  4. QA (det + LLM)  → violations + patches
  5. Patcher         → apply low-risk patches
  6. Polisher        → constrained style polish
  7. FinalQA         → holistic chapter-level review

Per-story context (genre, char-map v2, glossary v2, recaps) is loaded once
per chapter run from StoryContext — no global config.

Usage:
    from scripts.story_pipeline.novel_translation.pipeline import translate_chapter
    result = translate_chapter(
        source_text=raw_text,
        story_id="21180",
        slug="21180-vinh-thoai-hiep-si",
        genre="western_fantasy",
        chapter_number=543,
        memory_dir="story_data/story_memory/21180-vinh-thoai-hiep-si",
        ollama_url="http://127.0.0.1:11434",
        model="qwen3:14b",
    )
    print(result.polished_text)
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from scripts.story_pipeline.pilot_soft_save import chapter_passes_pilot_save, pilot_soft_save_enabled

from .context import StoryContext, load_story_context
from .final_qa import FinalQAReport, run_final_qa
from .patcher import apply_patches, render_patch_report
from .polisher import run_polisher
from .qa import (
    QAReport,
    drop_violations_fixed_in_lines,
    merge_qa_reports,
    run_deterministic_qa,
    run_llm_qa,
)
from .resolver import apply_resolution_to_chunk, run_resolver
from .segmenter import Chunk, reconstruct_text, segment_text
from .translator import extract_translated_text, run_translator

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Model swap (translate draft vs polish/QA — different Ollama tags)
# ---------------------------------------------------------------------------


def _maybe_unload_model(ollama_url: str, model: str) -> None:
    if not model:
        return
    try:
        import requests

        requests.post(
            ollama_url.rstrip("/") + "/api/generate",
            json={"model": model, "keep_alive": 0},
            timeout=30,
        )
        log.debug("[GPU] unload requested: %s", model)
    except Exception as exc:  # noqa: BLE001
        log.debug("[GPU] unload skip %s: %s", model, exc)


def _model_for_translate(cfg: PipelineConfig) -> str:
    return cfg.translate_model.strip() or cfg.model


def _model_for_polish(cfg: PipelineConfig) -> str:
    return cfg.polish_model.strip() or cfg.model

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

_DEFAULT_CHUNK_SIZE = 1800        # chars per chunk
_DEFAULT_RESOLVER_RISKS = {"medium", "high"}   # risks that trigger resolver
_DEFAULT_LLM_QA_RISKS = {"high"}               # risks that trigger LLM QA


@dataclass
class PipelineConfig:
    ollama_url: str = "http://127.0.0.1:11434"
    model: str = "qwen3:14b"  # legacy default; prefer translate_model + polish_model
    translate_model: str = ""
    polish_model: str = ""
    timeout_resolver: int = 120
    timeout_translator: int = 300
    timeout_qa: int = 180
    timeout_polisher: int = 300
    timeout_final_qa: int = 300
    num_ctx_resolver: int = 8192
    num_ctx_translator: int = 16384
    num_ctx_qa: int = 16384
    num_ctx_polisher: int = 16384
    num_ctx_final_qa: int = 16384
    num_ctx_base: int = 16384
    ctx_tracker: Any | None = None
    keep_alive: str = "10m"
    chunk_size: int = _DEFAULT_CHUNK_SIZE
    resolver_risks: set[str] = field(default_factory=lambda: set(_DEFAULT_RESOLVER_RISKS))
    llm_qa_risks: set[str] = field(default_factory=lambda: set(_DEFAULT_LLM_QA_RISKS))
    skip_final_qa: bool = False
    skip_polish: bool = False
    skip_tar_revise: bool = False
    tar_max_iterations: int = 2
    timeout_tar_revise: int = 180
    max_chunks: int = 0
    source_language: str = ""
    repair_hints: str = ""

    def __post_init__(self) -> None:
        base = (self.model or "qwen3:14b").strip()
        if not self.translate_model:
            object.__setattr__(self, "translate_model", base)
        if not self.polish_model:
            object.__setattr__(self, "polish_model", base)

    @property
    def uses_split_models(self) -> bool:
        return self.translate_model.strip() != self.polish_model.strip()


# ---------------------------------------------------------------------------
# Result
# ---------------------------------------------------------------------------

@dataclass
class ChunkResult:
    chunk_id: str
    translation: dict[str, Any]
    resolution: dict[str, Any]
    qa_report: QAReport
    polished_lines: list[dict]
    polish_warnings: list[str]
    elapsed_s: float = 0.0


@dataclass
class PipelineResult:
    story_id: str
    chapter_id: str
    polished_text: str
    chunk_results: list[ChunkResult] = field(default_factory=list)
    final_qa: FinalQAReport | None = None
    final_quality_blocking: list[str] = field(default_factory=list)
    final_quality_warnings: list[str] = field(default_factory=list)
    total_elapsed_s: float = 0.0
    error: str = ""
    translated_text: str = ""
    is_partial: bool = False
    source_text_for_quality: str = ""
    source_language: str = ""

    @property
    def save_eligible(self) -> bool:
        """Pilot: persist when FINAL_QA + chapter-level checks pass (skip per-chunk length_ratio)."""
        if self.error or self.is_partial or not (self.polished_text or "").strip():
            return False
        verdict = self.final_qa.verdict if self.final_qa else None
        if not pilot_soft_save_enabled():
            return self.success
        return chapter_passes_pilot_save(
            self.polished_text,
            source_text=self.source_text_for_quality,
            source_language=self.source_language,
            final_quality_blocking=self.final_quality_blocking,
            final_qa_verdict=verdict,
        )

    @property
    def success(self) -> bool:
        if self.error:
            return False
        if self.is_partial:
            return False
        if self.final_quality_blocking:
            return False
        if any(cr.qa_report.has_blocking_issues for cr in self.chunk_results):
            return False
        if self.final_qa and self.final_qa.verdict == "fail":
            return False
        return bool(self.polished_text)

    @property
    def needs_review(self) -> bool:
        if self.final_quality_blocking:
            return True
        if any(cr.qa_report.has_blocking_issues for cr in self.chunk_results):
            return True
        if self.final_qa and self.final_qa.has_major:
            return True
        return any(cr.qa_report.needs_human_review for cr in self.chunk_results)


def collect_pipeline_blocking_issues(result: PipelineResult) -> list[str]:
    """Structured issue codes for quality loop — never return empty on pipeline fail."""
    issues: list[str] = list(result.final_quality_blocking or [])
    if result.error:
        code = f"pipeline_error:{result.error[:120]}"
        if code not in issues:
            issues.append(code)
    for cr in result.chunk_results:
        for v in cr.qa_report.violations:
            is_blocking = v.confidence >= 0.85 and v.patch_risk == "high"
            # ponytail: pronoun_error only blocks at high confidence (was always-on → LLM false positives)
            if not is_blocking and v.type not in ("glossary_error",):
                continue
            code = f"chunk_qa:{v.type}"
            if v.reason and code not in issues:
                issues.append(f"{code}:{v.reason[:80]}")
            elif code not in issues:
                issues.append(code)
    if result.final_qa and result.final_qa.verdict == "fail":
        for v in result.final_qa.violations:
            if v.severity in ("critical", "major"):
                code = f"final_qa:{v.type}:{v.description[:80]}"
                if code not in issues:
                    issues.append(code)
    if not (result.polished_text or "").strip() and "no_polished_text" not in issues:
        issues.append("no_polished_text")
    if not issues and not result.success:
        issues.append("pipeline_not_success")
    seen: set[str] = set()
    out: list[str] = []
    for item in issues:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


# ---------------------------------------------------------------------------
# Per-chunk processing
# ---------------------------------------------------------------------------

def _process_chunk(
    chunk: Chunk,
    ctx: StoryContext,
    cfg: PipelineConfig,
    chapter_number: int,
) -> ChunkResult:
    t0 = time.monotonic()
    resolution: dict[str, Any] = {
        "chunk_id": chunk.chunk_id,
        "scene_pov": "unknown",
        "active_characters": chunk.active_characters,
        "dialogue_turns": [],
        "third_person_refs": [],
        "ambiguous_refs": [],
    }

    # Step 2: Resolver (only for medium/high-risk chunks)
    if chunk.risk in cfg.resolver_risks:
        log.info("[RESOLVER] chunk=%s risk=%s", chunk.chunk_id, chunk.risk)
        resolution = run_resolver(
            chunk=chunk,
            ctx=ctx,
            ollama_url=cfg.ollama_url,
            model=_model_for_polish(cfg),
            current_chapter=chapter_number,
            timeout=cfg.timeout_resolver,
            num_ctx=cfg.num_ctx_resolver,
            keep_alive=cfg.keep_alive,
            ctx_tracker=cfg.ctx_tracker,
        )
        chunk = apply_resolution_to_chunk(chunk, resolution)
    else:
        log.debug("[RESOLVER] chunk=%s risk=%s → skipped (low-risk)", chunk.chunk_id, chunk.risk)

    # Step 3: Translator
    src_len = sum(len(s.text) for s in chunk.segments)
    log.info("[TRANSLATOR] chunk=%s (%d chars, risk=%s)", chunk.chunk_id, src_len, chunk.risk)
    if cfg.uses_split_models:
        _maybe_unload_model(cfg.ollama_url, _model_for_polish(cfg))
    translation = run_translator(
        chunk=chunk,
        ctx=ctx,
        resolution=resolution,
        ollama_url=cfg.ollama_url,
        model=_model_for_translate(cfg),
        current_chapter=chapter_number,
        timeout=cfg.timeout_translator,
        num_ctx=cfg.num_ctx_translator,
        keep_alive=cfg.keep_alive,
        repair_hints=cfg.repair_hints,
        ctx_tracker=cfg.ctx_tracker,
    )
    if cfg.uses_split_models:
        _maybe_unload_model(cfg.ollama_url, _model_for_translate(cfg))

    lines = translation.get("lines") or []

    # Step 4: QA — deterministic always, LLM for high-risk
    det_report = run_deterministic_qa(chunk, translation, resolution, ctx)
    if chunk.risk in cfg.llm_qa_risks:
        log.info("[QA_LLM] chunk=%s", chunk.chunk_id)
        llm_report = run_llm_qa(
            chunk=chunk,
            translation=translation,
            resolution=resolution,
            ctx=ctx,
            ollama_url=cfg.ollama_url,
            model=_model_for_polish(cfg),
            timeout=cfg.timeout_qa,
            num_ctx=cfg.num_ctx_qa,
            keep_alive=cfg.keep_alive,
            ctx_tracker=cfg.ctx_tracker,
        )
        qa_report = merge_qa_reports(det_report, llm_report)
    else:
        qa_report = det_report

    # Step 5: Patcher
    auto_patches = [p for p in qa_report.patches if p.auto_apply]
    lines, unapplied = apply_patches(lines, auto_patches, auto_only=True)
    if auto_patches:
        drop_violations_fixed_in_lines(qa_report, lines)
    if unapplied:
        log.debug(
            "[PATCHER] chunk=%s: %d patches unapplied → human review",
            chunk.chunk_id, len(unapplied),
        )

    # Step 6: Polisher
    polish_warnings: list[str] = []
    if not cfg.skip_polish:
        log.info("[POLISH] chunk=%s", chunk.chunk_id)
        lines, polish_warnings = run_polisher(
            chunk=chunk,
            translation_lines=lines,
            ctx=ctx,
            ollama_url=cfg.ollama_url,
            model=_model_for_polish(cfg),
            timeout=cfg.timeout_polisher,
            num_ctx=cfg.num_ctx_polisher,
            keep_alive=cfg.keep_alive,
            ctx_tracker=cfg.ctx_tracker,
        )
        if polish_warnings:
            log.warning("[POLISH WARN] chunk=%s: %s", chunk.chunk_id, polish_warnings)

    # Step 6.5: TAR — constraint scan + deterministic fix + targeted LLM revise
    if not cfg.skip_tar_revise and lines:
        from .tar_revise import run_tar_revise_chunk

        tar = run_tar_revise_chunk(
            chunk,
            lines,
            ctx=ctx,
            resolution=resolution,
            genre=ctx.genre,
            ollama_url=cfg.ollama_url,
            model=_model_for_polish(cfg),
            timeout=cfg.timeout_tar_revise,
            num_ctx=cfg.num_ctx_qa,
            keep_alive=cfg.keep_alive,
            max_iterations=cfg.tar_max_iterations,
            enable_llm=True,
        )
        lines = tar.lines
        if tar.warnings:
            polish_warnings = list(polish_warnings) + tar.warnings

    return ChunkResult(
        chunk_id=chunk.chunk_id,
        translation=translation,
        resolution=resolution,
        qa_report=qa_report,
        polished_lines=lines,
        polish_warnings=polish_warnings,
        elapsed_s=time.monotonic() - t0,
    )


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------

def translate_chapter(
    source_text: str,
    story_id: str,
    slug: str,
    genre: str,
    chapter_number: int,
    *,
    memory_dir: str | Path | None = None,
    char_map_raw: str = "",
    cfg: PipelineConfig | None = None,
    context_tail: str = "",
) -> PipelineResult:
    """Translate one chapter through the full multi-pass pipeline.

    Args:
        source_text:    raw source chapter text (Chinese/Korean/English)
        story_id:       DB story ID
        slug:           story slug
        genre:          detected genre
        chapter_number: chapter number (for recaps + chapter ID)
        memory_dir:     path to story_memory/<story> directory
        char_map_raw:   raw char_map text (legacy fallback)
        cfg:            pipeline config (uses defaults if None)
        context_tail:   last ~600 chars from previous chapter for pronoun continuity

    Returns:
        PipelineResult with polished_text and diagnostics
    """
    if cfg is None:
        cfg = PipelineConfig()

    t_start = time.monotonic()
    chapter_id = f"chapter_{chapter_number:04d}"

    # Load per-story context
    ctx = load_story_context(
        story_id=story_id,
        slug=slug,
        genre=genre,
        memory_dir=memory_dir,
        char_map_raw=char_map_raw,
    )

    # Build surface→key map so Chunk.active_characters stores keys (not display names).
    # StoryContext.relevant_relationships() matches on keys — without this, relationship
    # rules never reach the resolver prompt.
    surface_to_key: dict[str, str] = {}
    for c in ctx.characters:
        for surface in c.all_surfaces:
            if surface:
                surface_to_key[surface] = c.key

    # Step 1: Segment
    chunks: list[Chunk] = segment_text(
        text=source_text,
        chapter_id=chapter_id,
        character_surface_to_key=surface_to_key,
        context_tail=context_tail,
        max_chars=cfg.chunk_size,
    )
    log.info(
        "[PIPELINE] story=%s ch=%d → %d chunks (risks: %s) translate=%s polish=%s",
        slug, chapter_number, len(chunks),
        {c.risk for c in chunks},
        _model_for_translate(cfg),
        _model_for_polish(cfg),
    )
    chunks_to_process = chunks
    is_partial = False
    if cfg.max_chunks > 0 and cfg.max_chunks < len(chunks):
        chunks_to_process = chunks[:cfg.max_chunks]
        is_partial = True
        log.warning(
            "[PIPELINE] partial run: processing first %d/%d chunks",
            len(chunks_to_process), len(chunks),
        )

    # Process each chunk
    chunk_results: list[ChunkResult] = []
    segment_kinds: dict[str, str] = {}
    for chunk in chunks_to_process:
        for seg in chunk.segments:
            segment_kinds[seg.line_id] = seg.kind
    pipeline_error = ""
    try:
        for chunk in chunks_to_process:
            cr = _process_chunk(chunk, ctx, cfg, chapter_number)
            chunk_results.append(cr)

            # Detect translator failure (empty output)
            has_translator_error = "_translator_error" in cr.translation
            all_empty = all(
                not (item.get("text_vi") or "").strip()
                for item in (cr.translation.get("lines") or [])
            )
            if has_translator_error or all_empty:
                pipeline_error = (
                    cr.translation.get("_translator_error")
                    or f"chunk {chunk.chunk_id} produced no translated text"
                )
                log.error("[PIPELINE] blocking failure: %s", pipeline_error)
                return PipelineResult(
                    story_id=story_id,
                    chapter_id=chapter_id,
                    polished_text="",
                    chunk_results=chunk_results,
                    total_elapsed_s=time.monotonic() - t_start,
                    error=pipeline_error,
                    is_partial=is_partial,
                )

            log.info(
                "[CHUNK] %s risk=%s qa_violations=%d elapsed=%.1fs",
                chunk.chunk_id, chunk.risk,
                len(cr.qa_report.violations), cr.elapsed_s,
            )
    except Exception as exc:
        return PipelineResult(
            story_id=story_id,
            chapter_id=chapter_id,
            polished_text="",
            chunk_results=chunk_results,
            total_elapsed_s=time.monotonic() - t_start,
            error=str(exc),
            is_partial=is_partial,
        )

    # Assemble translated (pre-polish) and polished chapter text
    all_translated_lines: list[dict] = []
    for cr in chunk_results:
        all_translated_lines.extend(cr.translation.get("lines") or [])
    translated_text = reconstruct_text(all_translated_lines, segment_kinds=segment_kinds) if all_translated_lines else ""

    all_lines: list[dict] = []
    for cr in chunk_results:
        all_lines.extend(cr.polished_lines)
    polished_text = reconstruct_text(all_lines, segment_kinds=segment_kinds)

    final_quality_blocking: list[str] = []
    final_quality_warnings: list[str] = []
    if polished_text:
        from scripts.story_pipeline.check_translation_quality import (
            _WRONG_PRONOUN_GENRES,
            _fix_pronouns_in_text,
            fix_western_register_in_text,
            run_full_quality_check,
        )

        if ctx.genre in _WRONG_PRONOUN_GENRES:
            polished_text, n_pr = _fix_pronouns_in_text(polished_text)
            if n_pr:
                log.info("[FINAL_QUALITY] auto-fixed %d pronouns before check", n_pr)
            polished_text, n_reg = fix_western_register_in_text(polished_text)
            if n_reg:
                log.info("[FINAL_QUALITY] auto-fixed %d register words before check", n_reg)

        if ctx.genre in ("korean_cultivation", "korean_cultivation_regressor"):
            from scripts.story_pipeline.golden_term_checklist import apply_golden_auto_fixes

            polished_text, n_golden = apply_golden_auto_fixes(
                polished_text, profile="korean_cultivation_regressor"
            )
            if n_golden:
                log.info("[FINAL_QUALITY] auto-fixed %d golden forbidden surfaces", n_golden)

        # Soft-voice titles/calques before gate so deterministic fixes don't fail then rewrite.
        try:
            from scripts.story_pipeline.soft_voice import apply_post_polish_deterministic_fixes

            polished_text, soft_corr = apply_post_polish_deterministic_fixes(
                polished_text, genre=ctx.genre
            )
            if soft_corr:
                log.info("[FINAL_QUALITY] soft_voice corrections=%s", soft_corr)
        except Exception as exc:  # noqa: BLE001
            log.warning("[FINAL_QUALITY] soft_voice auto-fix error: %s", exc)

        source_for_quality = "\n\n".join(chunk.source_text for chunk in chunks_to_process)
        try:
            from scripts.story_pipeline.term_alignment_check import apply_term_alignment_auto_fixes

            polished_text, n_ta = apply_term_alignment_auto_fixes(
                source_for_quality, polished_text, genre=ctx.genre,
            )
            if n_ta:
                log.info("[FINAL_QUALITY] auto-fixed %d term-alignment surfaces", n_ta)
        except Exception as exc:  # noqa: BLE001
            log.warning("[FINAL_QUALITY] term_alignment auto-fix error: %s", exc)

        final_quality_blocking, final_quality_warnings = run_full_quality_check(
            polished_text,
            genre=ctx.genre,
            story_id=story_id,
            slug=slug,
            story_memory_dir=str(memory_dir or ""),
            source_text=source_for_quality,
            source_language=cfg.source_language,
            log=log.warning,
        )
        if final_quality_blocking:
            log.error("[FINAL_QUALITY] blocking=%s", final_quality_blocking)
        if final_quality_warnings:
            log.warning("[FINAL_QUALITY] warnings=%s", final_quality_warnings)
        try:
            from scripts.story_pipeline.term_alignment_check import check_term_alignment
            for issue in check_term_alignment(source_for_quality, polished_text, genre=ctx.genre):
                if issue not in final_quality_blocking:
                    final_quality_blocking.append(issue)
        except Exception as exc:  # noqa: BLE001
            log.warning("[FINAL_QUALITY] term_alignment error: %s", exc)

    # Step 7: Final holistic QA
    final_qa: FinalQAReport | None = None
    if is_partial:
        log.warning("[FINAL_QA] skipped for partial run")
    elif not cfg.skip_final_qa and polished_text:
        log.info("[FINAL_QA] ch=%d running holistic review…", chapter_number)
        final_qa = run_final_qa(
            chapter_text=polished_text,
            ctx=ctx,
            chapter_number=chapter_number,
            ollama_url=cfg.ollama_url,
            model=_model_for_polish(cfg),
            timeout=cfg.timeout_final_qa,
            num_ctx=cfg.num_ctx_final_qa,
            keep_alive=cfg.keep_alive,
            ctx_tracker=cfg.ctx_tracker,
        )
        log.info(
            "[FINAL_QA] verdict=%s violations=%d",
            final_qa.verdict, len(final_qa.violations),
        )

    total = time.monotonic() - t_start
    log.info("[PIPELINE] ch=%d done in %.1fs", chapter_number, total)

    result = PipelineResult(
        story_id=story_id,
        chapter_id=chapter_id,
        polished_text=polished_text,
        translated_text=translated_text,
        chunk_results=chunk_results,
        final_qa=final_qa,
        final_quality_blocking=final_quality_blocking,
        final_quality_warnings=final_quality_warnings,
        total_elapsed_s=total,
        is_partial=is_partial,
        source_text_for_quality=source_for_quality if polished_text else "",
        source_language=cfg.source_language,
    )
    if pilot_soft_save_enabled() and polished_text:
        if result.save_eligible:
            log.info(
                "[PIPELINE] pilot soft-save eligible (FINAL_QA=%s)",
                final_qa.verdict if final_qa else "n/a",
            )
        else:
            log.warning(
                "[PIPELINE] pilot soft-save NOT eligible blocking=%s verdict=%s",
                final_quality_blocking,
                final_qa.verdict if final_qa else "n/a",
            )
    return result
