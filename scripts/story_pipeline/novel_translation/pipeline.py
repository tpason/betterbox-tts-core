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
    drop_stale_cjk_leakage,
    drop_violations_fixed_in_lines,
    length_ratio_too_short,
    merge_qa_reports,
    refresh_chunk_length_ratios,
    refresh_length_ratio,
    run_deterministic_qa,
    run_llm_qa,
)
from .resolver import apply_resolution_to_chunk, run_resolver
from .segmenter import Chunk, reconstruct_text, segment_text
from .translator import extract_translated_text, run_translator

log = logging.getLogger(__name__)


def _append_relation_register_gates(
    polished_text: str,
    *,
    genre: str,
    story_id: str,
    memory_dir: str,
    blocking: list[str],
    warnings: list[str],
) -> tuple[list[str], list[str]]:
    """Shared relation-register gate for pipeline final_quality (Codex dual-gate)."""
    try:
        from scripts.story_pipeline.relation_pronoun_matrix import (
            merge_relation_register_into_lists,
            relation_register_block_enabled,
        )

        blocking2, warnings2 = merge_relation_register_into_lists(
            polished_text,
            genre=genre,
            story_id=story_id,
            memory_dir=memory_dir or None,
            blocking=blocking,
            warnings=warnings,
        )
        if relation_register_block_enabled():
            log.info(
                "[FINAL_QUALITY] QUALITY_BLOCK_RELATION_REGISTER=1 "
                "(relation hits promote to blocking)"
            )
        try:
            from quality_gate_policy import partition_issues_for_gate_mode

            return partition_issues_for_gate_mode(blocking2, warnings2)
        except ImportError:
            return blocking2, warnings2
    except Exception as exc:  # noqa: BLE001
        log.warning("[FINAL_QUALITY] relation_register gate error: %s", exc)
        return list(blocking), list(warnings)


def _apply_relation_forbidden_mop_inplace(
    polished_text: str,
    *,
    genre: str,
    story_id: str,
    memory_dir: str,
) -> str:
    try:
        from scripts.story_pipeline.relation_pronoun_matrix import (
            apply_relation_forbidden_mop,
            relation_forbidden_mop_enabled,
        )

        if not relation_forbidden_mop_enabled():
            return polished_text
        out, rel_corr = apply_relation_forbidden_mop(
            polished_text,
            genre=genre,
            story_id=story_id,
            memory_dir=memory_dir or None,
        )
        if rel_corr:
            log.info("[FINAL_QUALITY] relation_forbidden_mop=%s", rel_corr)
        return out
    except Exception as exc:  # noqa: BLE001
        log.warning("[FINAL_QUALITY] relation_forbidden_mop error: %s", exc)
        return polished_text


def _blocking_is_stiff_only(blocking: list[str]) -> bool:
    """True when every blocker is stiff_prose/stiff_calque (safe for rewrite retry)."""
    if not blocking:
        return False
    for item in blocking:
        code = str(item or "").split(":", 1)[0].strip().lower()
        if code not in {"stiff_prose", "stiff_calque"}:
            return False
    return True


def _term_alignment_autofix(
    polished_text: str,
    *,
    source_text: str,
    genre: str,
) -> str:
    """Deterministic term fixes only (before quality check)."""
    try:
        from scripts.story_pipeline.term_alignment_check import apply_term_alignment_auto_fixes

        out, n_ta = apply_term_alignment_auto_fixes(
            source_text, polished_text, genre=genre
        )
        if n_ta:
            log.info("[FINAL_QUALITY] auto-fixed %d term-alignment surfaces", n_ta)
        return out
    except Exception as exc:  # noqa: BLE001
        log.warning("[FINAL_QUALITY] term_alignment auto-fix error: %s", exc)
        return polished_text


def _term_alignment_append_blockers(
    polished_text: str,
    *,
    source_text: str,
    genre: str,
    blocking: list[str],
) -> list[str]:
    """Append term_alignment blockers after quality check (no text mutation)."""
    blockers = list(blocking)
    try:
        from scripts.story_pipeline.term_alignment_check import check_term_alignment

        for issue in check_term_alignment(source_text, polished_text, genre=genre):
            if issue not in blockers:
                blockers.append(issue)
    except Exception as exc:  # noqa: BLE001
        log.warning("[FINAL_QUALITY] term_alignment error: %s", exc)
    return blockers


def _slices_for_stiff_retry(
    polished_text: str,
    chunks: list,
) -> list[tuple[str, str]]:
    """Build (source_en, vi) pairs from *current* polished_text, not stale lines.

    ``reconstruct_text`` joins every line with ``\\n\\n``, so paragraph count
    almost never equals chunk count. Pack paragraphs into N buckets by source
    weight so stiff_only retry stays per-chunk (avoids one overflowing
    chapter-level rewrite into 16k ctx).
    """
    n = len(chunks)
    if n == 0:
        return []
    text = polished_text or ""
    if n == 1:
        return [(chunks[0].source_text, text)]
    parts = text.split("\n\n")
    if len(parts) == n:
        return [(c.source_text, parts[i]) for i, c in enumerate(chunks)]

    weights = [max(1, len(getattr(c, "source_text", "") or "")) for c in chunks]
    total_w = float(sum(weights)) or float(n)
    # Target paragraph counts per chunk (at least 1 when parts remain).
    raw_targets = [len(parts) * (w / total_w) for w in weights]
    targets = [max(1, int(round(t))) for t in raw_targets]
    # Fix rounding so sum(targets) == len(parts).
    while sum(targets) > len(parts) and any(t > 1 for t in targets):
        for i in sorted(range(n), key=lambda j: targets[j], reverse=True):
            if targets[i] > 1 and sum(targets) > len(parts):
                targets[i] -= 1
            if sum(targets) <= len(parts):
                break
    while sum(targets) < len(parts):
        # Grow the largest source-weight bucket first.
        i = max(range(n), key=lambda j: (weights[j], targets[j]))
        targets[i] += 1

    pairs: list[tuple[str, str]] = []
    idx = 0
    for i, chunk in enumerate(chunks):
        take = targets[i]
        slice_parts = parts[idx : idx + take]
        idx += take
        pairs.append((chunk.source_text, "\n\n".join(slice_parts)))
    # Leftover paragraphs (should be none) append to last bucket.
    if idx < len(parts) and pairs:
        extra = "\n\n".join(parts[idx:])
        src, vi = pairs[-1]
        pairs[-1] = (src, f"{vi}\n\n{extra}" if vi else extra)
    return pairs


# ---------------------------------------------------------------------------
# Model swap (translate draft vs polish/QA — different Ollama tags)
# ---------------------------------------------------------------------------


def _maybe_unload_model(ollama_url: str, model: str) -> None:
    if not model:
        return
    try:
        from ollama_context import unload_ollama_model

        unload_ollama_model(ollama_url, model, timeout=30)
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
    timeout_translator: int = 600
    timeout_qa: int = 180
    timeout_polisher: int = 600
    timeout_final_qa: int = 300
    # Unify ctx across passes to avoid Ollama runner reloads when num_ctx flaps.
    num_ctx_resolver: int = 16384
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
    skip_voice_rewrite: bool = False
    tar_max_iterations: int = 2
    timeout_tar_revise: int = 180
    max_chunks: int = 0
    source_language: str = ""
    repair_hints: str = ""
    # Phase B: NovelTrans-style entity lock (filled by translate_chapter when env on)
    entities: list[Any] = field(default_factory=list)
    use_entity_placeholders: bool | None = None  # None → read ENTITY_PLACEHOLDERS env
    # Benchmark / dry-run: do not write recaps or learned glossary back to disk.
    skip_memory_settlement: bool = False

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

def _entity_ph_wanted(cfg: PipelineConfig) -> bool:
    if cfg.use_entity_placeholders is not None:
        return bool(cfg.use_entity_placeholders) and bool(cfg.entities)
    try:
        from scripts.story_pipeline.entity_placeholders import entity_placeholders_enabled
    except ImportError:
        from entity_placeholders import entity_placeholders_enabled  # type: ignore
    return entity_placeholders_enabled() and bool(cfg.entities)


def _translation_failed(translation: dict[str, Any]) -> bool:
    if "_translator_error" in translation:
        return True
    lines = translation.get("lines") or []
    return not any((item.get("text_vi") or "").strip() for item in lines)


def _split_chunk_half(chunk: Chunk) -> tuple[Chunk, Chunk]:
    mid = max(1, len(chunk.segments) // 2)
    tail = chunk.segments[mid - 1].text[-600:] if chunk.segments else chunk.context_tail
    left = Chunk(
        chunk_id=f"{chunk.chunk_id}_a",
        chapter_id=chunk.chapter_id,
        segments=list(chunk.segments[:mid]),
        risk=chunk.risk,
        active_characters=list(chunk.active_characters),
        context_tail=chunk.context_tail,
    )
    right = Chunk(
        chunk_id=f"{chunk.chunk_id}_b",
        chapter_id=chunk.chapter_id,
        segments=list(chunk.segments[mid:]),
        risk=chunk.risk,
        active_characters=list(chunk.active_characters),
        context_tail=tail,
    )
    return left, right


def _merge_split_chunk_results(
    left: ChunkResult,
    right: ChunkResult,
    *,
    chunk_id: str,
) -> ChunkResult:
    from .qa import merge_qa_reports

    merged_lines = list(left.translation.get("lines") or []) + list(
        right.translation.get("lines") or []
    )
    merged_translation = dict(left.translation)
    merged_translation["lines"] = merged_lines
    merged_translation.pop("_translator_error", None)
    flags = list(merged_translation.get("translator_flags") or [])
    flags.append({"issue": "chunk_split_merge"})
    merged_translation["translator_flags"] = flags
    return ChunkResult(
        chunk_id=chunk_id,
        translation=merged_translation,
        resolution=left.resolution,
        qa_report=merge_qa_reports(left.qa_report, right.qa_report),
        polished_lines=list(left.polished_lines) + list(right.polished_lines),
        polish_warnings=list(left.polish_warnings)
        + list(right.polish_warnings)
        + ["translator_chunk_split"],
        elapsed_s=left.elapsed_s + right.elapsed_s,
    )


def _process_chunk(
    chunk: Chunk,
    ctx: StoryContext,
    cfg: PipelineConfig,
    chapter_number: int,
) -> ChunkResult:
    """Process one chunk; retry once without entity placeholders if restore fails."""
    want_ph = _entity_ph_wanted(cfg)
    snap = [s.text for s in chunk.segments]
    cr = _process_chunk_body(
        chunk, ctx, cfg, chapter_number, use_placeholders=want_ph,
    )
    # Only hard-retry when residual placeholders remain after scrub — not count/target mismatches.
    hard = [
        w for w in cr.polish_warnings
        if "entity_placeholder_residual" in str(w)
    ]
    if want_ph and hard:
        log.warning(
            "[ENTITY] chunk=%s hard placeholder issues → retry without placeholders: %s",
            chunk.chunk_id, hard[:4],
        )
        for seg, text in zip(chunk.segments, snap):
            seg.text = text
        cr = _process_chunk_body(
            chunk, ctx, cfg, chapter_number, use_placeholders=False,
        )
        cr.polish_warnings = list(cr.polish_warnings) + ["entity_placeholder_retry_without"]
    if _translation_failed(cr.translation) and len(chunk.segments) >= 16:
        log.warning(
            "[TRANSLATOR] chunk=%s failed (%d segs) → split half retry",
            chunk.chunk_id, len(chunk.segments),
        )
        for seg, text in zip(chunk.segments, snap):
            seg.text = text
        left, right = _split_chunk_half(chunk)
        cr_l = _process_chunk_body(left, ctx, cfg, chapter_number, use_placeholders=want_ph)
        cr_r = _process_chunk_body(right, ctx, cfg, chapter_number, use_placeholders=want_ph)
        if not _translation_failed(cr_l.translation) and not _translation_failed(cr_r.translation):
            cr = _merge_split_chunk_results(cr_l, cr_r, chunk_id=chunk.chunk_id)
    return cr


def _process_chunk_body(
    chunk: Chunk,
    ctx: StoryContext,
    cfg: PipelineConfig,
    chapter_number: int,
    *,
    use_placeholders: bool,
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

    # Step 2: Resolver (only for medium/high-risk chunks) — before masking names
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

    # Compose-lite intent from original source — must run before entity masking.
    from .chapter_intent import build_chapter_intent_block

    chapter_intent = build_chapter_intent_block(chunk, ctx, cfg.entities)

    session_tr = None
    if use_placeholders and cfg.entities:
        try:
            from scripts.story_pipeline.entity_placeholders import (
                apply_placeholders_to_chunk_segments,
            )
        except ImportError:
            from entity_placeholders import apply_placeholders_to_chunk_segments  # type: ignore
        session_tr = apply_placeholders_to_chunk_segments(
            chunk.segments, cfg.entities, mode="translate",
        )
        if session_tr.active:
            log.info(
                "[ENTITY] chunk=%s masked translate ids=%s",
                chunk.chunk_id, sorted(session_tr.counts_in),
            )

    # Step 3: Translator (+ one completeness retry if draft is severely short)
    src_len = sum(len(s.text) for s in chunk.segments)
    log.info("[TRANSLATOR] chunk=%s (%d chars, risk=%s)", chunk.chunk_id, src_len, chunk.risk)
    polish_warnings: list[str] = []

    def _run_translate(hints: str) -> dict[str, Any]:
        if cfg.uses_split_models:
            _maybe_unload_model(cfg.ollama_url, _model_for_polish(cfg))
        tr = run_translator(
            chunk=chunk,
            ctx=ctx,
            resolution=resolution,
            ollama_url=cfg.ollama_url,
            model=_model_for_translate(cfg),
            current_chapter=chapter_number,
            timeout=cfg.timeout_translator,
            num_ctx=cfg.num_ctx_translator,
            keep_alive=cfg.keep_alive,
            repair_hints=hints,
            ctx_tracker=cfg.ctx_tracker,
            chapter_intent=chapter_intent,
        )
        if cfg.uses_split_models:
            _maybe_unload_model(cfg.ollama_url, _model_for_translate(cfg))
        tr_lines = tr.get("lines") or []
        if session_tr is not None and session_tr.active:
            try:
                from scripts.story_pipeline.entity_placeholders import (
                    apply_wrong_translation_fixes_to_vi_lines,
                    restore_vi_lines,
                )
            except ImportError:
                from entity_placeholders import (  # type: ignore
                    apply_wrong_translation_fixes_to_vi_lines,
                    restore_vi_lines,
                )
            tr_lines, _ = apply_wrong_translation_fixes_to_vi_lines(tr_lines, cfg.entities)
            tr_lines, rep = restore_vi_lines(tr_lines, session_tr)
            tr["lines"] = tr_lines
            if not rep.ok:
                polish_warnings.extend(rep.issues)
                log.warning("[ENTITY] translate restore issues: %s", rep.issues)
        return tr

    translation = _run_translate(cfg.repair_hints)
    lines = translation.get("lines") or []

    # Step 4: QA — deterministic always, LLM for high-risk
    det_report = run_deterministic_qa(chunk, translation, resolution, ctx)
    if length_ratio_too_short(det_report):
        log.info(
            "[TRANSLATOR] chunk=%s length_ratio too short → one completeness retry",
            chunk.chunk_id,
        )
        completeness = (
            "Bản dịch trước bị CẮT NGẮN / thiếu đoạn. "
            "Dịch ĐẦY ĐỦ mọi câu trong SOURCE_CHUNK — không tóm tắt, không bỏ đoạn tiếng Anh."
        )
        hints = (cfg.repair_hints or "").strip()
        combined = f"{hints}\n{completeness}".strip() if hints else completeness
        translation = _run_translate(combined)
        lines = translation.get("lines") or []
        det_report = run_deterministic_qa(chunk, translation, resolution, ctx)
        polish_warnings.append("translator_completeness_retry")
        if length_ratio_too_short(det_report):
            n_src = len(chunk.segments)
            n_out = sum(1 for item in lines if (item.get("text_vi") or "").strip())
            if n_out < max(2, n_src // 2):
                log.info(
                    "[TRANSLATOR] chunk=%s still short (%d/%d lines) → second completeness retry",
                    chunk.chunk_id, n_out, n_src,
                )
                line_hint = (
                    f"Bản trước chỉ dịch {n_out}/{n_src} dòng. "
                    f"SOURCE_CHUNK có đúng {n_src} line_id — JSON phải có đủ {n_src} lines, "
                    "không gộp, không tóm tắt, không bỏ đoạn."
                )
                translation = _run_translate(f"{combined}\n{line_hint}".strip())
                lines = translation.get("lines") or []
                det_report = run_deterministic_qa(chunk, translation, resolution, ctx)
                polish_warnings.append("translator_completeness_retry2")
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

    # Step 6: Polisher (optional VI-side entity mask)
    session_pl = None
    if use_placeholders and cfg.entities and lines:
        try:
            from scripts.story_pipeline.entity_placeholders import apply_placeholders_to_vi_lines
        except ImportError:
            from entity_placeholders import apply_placeholders_to_vi_lines  # type: ignore
        session_pl = apply_placeholders_to_vi_lines(lines, cfg.entities, mode="polish")
        if session_pl.active:
            log.info(
                "[ENTITY] chunk=%s masked polish ids=%s",
                chunk.chunk_id, sorted(session_pl.counts_in),
            )

    if not cfg.skip_polish:
        log.info("[POLISH] chunk=%s", chunk.chunk_id)
        lines, pw = run_polisher(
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
        polish_warnings = list(polish_warnings) + list(pw)
        if pw:
            log.warning("[POLISH WARN] chunk=%s: %s", chunk.chunk_id, pw)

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

    if session_pl is not None and session_pl.active:
        try:
            from scripts.story_pipeline.entity_placeholders import (
                apply_wrong_translation_fixes_to_vi_lines,
                merge_sessions,
                restore_vi_lines,
            )
        except ImportError:
            from entity_placeholders import (  # type: ignore
                apply_wrong_translation_fixes_to_vi_lines,
                merge_sessions,
                restore_vi_lines,
            )
        # Include translate session targets so any leftover translate tokens still restore.
        restore_sess = merge_sessions(session_tr, session_pl)
        lines, _ = apply_wrong_translation_fixes_to_vi_lines(lines, cfg.entities)
        lines, rep = restore_vi_lines(lines, restore_sess)
        if not rep.ok:
            polish_warnings.extend(rep.issues)
            log.warning("[ENTITY] polish restore issues: %s", rep.issues)

    # Force-scrub any leftover __ENT_* using full entity map (avoids false retry)
    try:
        from scripts.story_pipeline.entity_placeholders import (
            residual_placeholders,
            save_blocking_placeholder_issues,
            scrub_lines_entity_residuals,
        )
    except ImportError:
        from entity_placeholders import (  # type: ignore
            residual_placeholders,
            save_blocking_placeholder_issues,
            scrub_lines_entity_residuals,
        )
    id_map: dict[str, str] = {}
    for sess in (session_tr, session_pl):
        if sess is not None:
            id_map.update(sess.id_to_target)
    lines, unresolved = scrub_lines_entity_residuals(
        lines, cfg.entities if use_placeholders else None, id_to_target=id_map
    )
    if unresolved:
        msg = f"entity_placeholder_residual:unmapped:{','.join(unresolved[:8])}"
        polish_warnings.append(msg)
        log.warning("[ENTITY] unmapped residual ids=%s chunk=%s", unresolved, chunk.chunk_id)

    joined = "\n".join(str(x.get("text_vi") or x.get("text") or "") for x in lines)
    for issue in save_blocking_placeholder_issues(joined):
        if issue not in polish_warnings:
            polish_warnings.append(issue)
    if residual_placeholders(joined):
        log.warning("[ENTITY] residual placeholders remain in chunk=%s", chunk.chunk_id)
    else:
        # Scrub cleared residuals — drop residual warnings so we don't needless retry
        polish_warnings = [
            w for w in polish_warnings
            if "entity_placeholder_residual" not in str(w)
            or "unmapped" in str(w)
        ]
        # Drop stale missing_target when canonical VI is present after scrub/fixes
        joined_check = "\n".join(
            str(x.get("text_vi") or x.get("text") or "") for x in lines
        )
        polish_warnings = [
            w for w in polish_warnings
            if not (
                "entity_placeholder_missing_target" in str(w)
                and ":" in str(w)
                and str(w).rsplit(":", 1)[-1] in joined_check
            )
        ]

    # TAR/polish may have fixed CJK/glossary after Step-4 QA — refresh blocking flags.
    drop_violations_fixed_in_lines(qa_report, lines)
    n_cjk = drop_stale_cjk_leakage(qa_report, lines)
    if n_cjk:
        log.info("[QA] cleared %d stale cjk_leakage after TAR/polish chunk=%s", n_cjk, chunk.chunk_id)
    refresh_length_ratio(qa_report, chunk, lines)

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

    # Drop RR/Amazon anti-scrape watermarks before segment/translate (bulk-safe).
    try:
        from scripts.story_pipeline.platform_notice_strip import strip_platform_notices

        source_text, n_notice = strip_platform_notices(source_text)
        if n_notice:
            log.info(
                "[PIPELINE] stripped %d platform notice line(s) from source ch=%d",
                n_notice,
                chapter_number,
            )
    except Exception as exc:  # noqa: BLE001
        log.warning("[PIPELINE] platform notice strip skipped: %s", exc)

    # Load per-story context
    ctx = load_story_context(
        story_id=story_id,
        slug=slug,
        genre=genre,
        memory_dir=memory_dir,
        char_map_raw=char_map_raw,
    )

    # Phase B: load lockable entities when ENTITY_PLACEHOLDERS=1
    try:
        from scripts.story_pipeline.entity_placeholders import (
            entity_placeholders_enabled,
            load_entities,
        )

        want = (
            cfg.use_entity_placeholders
            if cfg.use_entity_placeholders is not None
            else entity_placeholders_enabled()
        )
        if want:
            gloss_items = [
                {
                    "id": (g.source or g.target_vi or ""),
                    "target_vi": g.target_vi,
                    "source_surfaces": list(g.all_sources),
                    "aliases_vi": list(g.aliases),
                    "priority": True if (g.priority or g.do_not_translate) else False,
                    "notes": g.notes,
                }
                for g in ctx.glossary
                if g.target_vi and (g.priority or g.do_not_translate)
            ]
            cfg.entities = load_entities(
                genre=genre,
                story_id=story_id,
                glossary_items=gloss_items,
            )
            log.info(
                "[ENTITY] story=%s entities=%d placeholders_enabled=%s",
                slug, len(cfg.entities), want,
            )
    except Exception as exc:  # noqa: BLE001
        log.warning("[ENTITY] load failed (continuing without): %s", exc)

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
    try:
        from .spine_profile import log_active_profile

        log_active_profile(cfg)
    except Exception:  # noqa: BLE001
        pass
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

    # TP P1-Beta.1: binding-aware register normalization (stable-ID semantic sidecar).
    # OFF by default (POLISH_BINDING_AWARE_REGISTER). When ON, the resolver's per-segment
    # binding decides register per line (ALLOW hostile-bound dialogue / UNKNOWN preserve /
    # REJECT log) and the legacy whole-chapter register mop then runs in preserve mode
    # (safe_register_mop_enabled() couples to this flag), so 2nd-person coarsening has exactly
    # one responsible site. When OFF this block is a no-op → baseline is byte-identical.
    try:
        from .binding_aware_register import (
            apply_binding_aware_register,
            binding_aware_register_enabled,
            build_line_binding_map,
        )

        if binding_aware_register_enabled() and all_lines:
            _bmap = build_line_binding_map(chunks_to_process)
            all_lines, _breg_stats = apply_binding_aware_register(all_lines, _bmap)
            polished_text = reconstruct_text(all_lines, segment_kinds=segment_kinds)
            log.info(
                "[BINDING_REGISTER] ch=%d allow=%d unknown=%d reject=%d coarsened=%d",
                chapter_number, _breg_stats.allow, _breg_stats.unknown,
                _breg_stats.reject, _breg_stats.coarsened_lines,
            )
    except Exception as exc:  # noqa: BLE001
        log.warning("[BINDING_REGISTER] skipped: %s", exc)

    # Strip notices that slipped through translation (VI watermarks).
    try:
        from scripts.story_pipeline.platform_notice_strip import strip_platform_notices

        polished_text, n_vi = strip_platform_notices(polished_text)
        translated_text, n_tr = strip_platform_notices(translated_text)
        if n_vi or n_tr:
            log.info(
                "[PIPELINE] stripped platform notices polished=%d translated=%d ch=%d",
                n_vi,
                n_tr,
                chapter_number,
            )
    except Exception as exc:  # noqa: BLE001
        log.warning("[PIPELINE] post-assemble notice strip skipped: %s", exc)

    # Step 6b: per-chunk source-anchored voice rewrite (MLVP v1)
    voice_rewrite_warnings: list[str] = []
    source_for_quality = "\n\n".join(chunk.source_text for chunk in chunks_to_process)
    if polished_text and not cfg.skip_voice_rewrite:
        try:
            from .voice_rewriter import (
                rewrite_paired_slices,
                voice_rewrite_enabled,
                voice_rewrite_mode,
            )

            run_upfront = voice_rewrite_enabled() and voice_rewrite_mode() != "stiff_only"
            if run_upfront:
                log.info(
                    "[VOICE_REWRITE] ch=%d running per-chunk source-anchored voice pass (%d slices)…",
                    chapter_number, len(chunk_results),
                )
                pairs: list[tuple[str, str]] = []
                for chunk, cr in zip(chunks_to_process, chunk_results):
                    vi_slice = reconstruct_text(
                        cr.polished_lines, segment_kinds=segment_kinds
                    )
                    pairs.append((chunk.source_text, vi_slice))
                rewritten_slices, voice_rewrite_warnings = rewrite_paired_slices(
                    pairs,
                    genre=ctx.genre,
                    entities=cfg.entities or None,
                    ollama_url=cfg.ollama_url,
                    model=_model_for_polish(cfg),
                    timeout=max(cfg.timeout_polisher, 600),
                    num_ctx=cfg.num_ctx_polisher,
                    keep_alive=cfg.keep_alive,
                    author_voice_block=(ctx.author_voice_block or ""),
                )
                # Keep ChunkResult.polished_lines aligned with assembled output.
                for cr, new_vi in zip(chunk_results, rewritten_slices):
                    if not cr.polished_lines:
                        cr.polished_lines = [
                            {"line_id": f"{cr.chunk_id}_voice", "text_vi": new_vi}
                        ]
                    else:
                        first_id = str(
                            cr.polished_lines[0].get("line_id") or f"{cr.chunk_id}_voice"
                        )
                        cr.polished_lines = [{"line_id": first_id, "text_vi": new_vi}]
                polished_text = "\n\n".join(rewritten_slices)
                refresh_chunk_length_ratios(chunks_to_process, chunk_results)
                if voice_rewrite_warnings:
                    log.warning("[VOICE_REWRITE] warnings=%s", voice_rewrite_warnings)
            elif voice_rewrite_enabled() and voice_rewrite_mode() == "stiff_only":
                log.info(
                    "[VOICE_REWRITE] ch=%d mode=stiff_only — skip upfront rewrite",
                    chapter_number,
                )
        except Exception as exc:  # noqa: BLE001
            log.warning("[VOICE_REWRITE] skipped: %s", exc)

    # Notices / pipeline leaks can reappear after rewrite — strip before QA/save.
    try:
        from scripts.story_pipeline.platform_notice_strip import strip_platform_notices

        polished_text, n_pre_qa = strip_platform_notices(polished_text)
        translated_text, n_pre_qa_tr = strip_platform_notices(translated_text)
        if n_pre_qa or n_pre_qa_tr:
            log.info(
                "[PIPELINE] pre-QA notice strip polished=%d translated=%d",
                n_pre_qa,
                n_pre_qa_tr,
            )
    except Exception as exc:  # noqa: BLE001
        log.warning("[PIPELINE] pre-QA notice strip skipped: %s", exc)

    try:
        from scripts.story_pipeline.strip_pipeline_artifacts import (
            strip_pipeline_artifacts,
        )

        polished_text, art_tags = strip_pipeline_artifacts(polished_text)
        if art_tags:
            log.info("[PIPELINE] pre-QA artifact strip %s", art_tags)
    except Exception as exc:  # noqa: BLE001
        log.warning("[PIPELINE] pre-QA artifact strip skipped: %s", exc)

    # Soldier: EN-gated rank mop before FINAL_QA so soft-save is not blocked by
    # glossary_drift on Thiếu tá/Trung tá (ch146 stuck — mop only ran after save).
    try:
        from scripts.story_pipeline.mop_soldier_glossary import (
            STORY_ID as _SOLDIER_MOP_SID,
            mop_text as _soldier_mop_text,
        )

        if str(story_id) == str(_SOLDIER_MOP_SID):
            polished_text, mop_tags = _soldier_mop_text(
                source_text or "", polished_text
            )
            if mop_tags:
                log.info("[PIPELINE] pre-QA soldier glossary mop %s", mop_tags)
    except Exception as exc:  # noqa: BLE001
        log.warning("[PIPELINE] pre-QA soldier glossary mop skipped: %s", exc)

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
            from scripts.story_pipeline.strip_pipeline_artifacts import (
                fix_narrator_pronouns_outside_quotes,
            )

            polished_text, n_pr = _fix_pronouns_in_text(polished_text)
            # Same-line trailing narration after a leading quote ("…" nàng hỏi).
            polished_text, n_out = fix_narrator_pronouns_outside_quotes(polished_text)
            if n_pr or n_out:
                log.info(
                    "[FINAL_QUALITY] auto-fixed pronouns before check "
                    "line=%d outside_quotes=%d",
                    n_pr,
                    n_out,
                )
            polished_text, n_reg = fix_western_register_in_text(polished_text)
            if n_reg:
                log.info("[FINAL_QUALITY] auto-fixed %d register words before check", n_reg)
        else:
            # Story-contract narrator bans (e.g. Soldier): mop hắn/nàng in narration
            # before ship_killers so new chapters can SAVE instead of sticking.
            try:
                from .story_contract import build_story_contract_from_context
                from scripts.story_pipeline.strip_pipeline_artifacts import (
                    fix_narrator_pronouns_outside_quotes,
                )

                _c = build_story_contract_from_context(ctx)
                narr_ban = {t.lower() for t in (_c.forbidden_narrator or [])}
                if narr_ban & {"hắn", "nàng", "lão", "y", "ngươi", "mi"}:
                    # Line-based mop first, then dialogue-aware (same-line "…" hắn/nàng).
                    polished_text, n_pr = _fix_pronouns_in_text(polished_text)
                    polished_text, n_out = fix_narrator_pronouns_outside_quotes(
                        polished_text
                    )
                    n_reg = 0
                    # ngươi/mi not in _fix_pronouns — western register mop when banned.
                    if narr_ban & {"ngươi", "mi"}:
                        polished_text, n_reg = fix_western_register_in_text(
                            polished_text
                        )
                    if n_pr or n_out or n_reg:
                        log.info(
                            "[FINAL_QUALITY] contract narrator auto-fixed "
                            "line=%d outside_quotes=%d register=%d",
                            n_pr,
                            n_out,
                            n_reg,
                        )
            except Exception as exc:  # noqa: BLE001
                log.warning("[FINAL_QUALITY] contract narrator mop skipped: %s", exc)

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
                polished_text, genre=ctx.genre, story_id=story_id
            )
            if soft_corr:
                log.info("[FINAL_QUALITY] soft_voice corrections=%s", soft_corr)
        except Exception as exc:  # noqa: BLE001
            log.warning("[FINAL_QUALITY] soft_voice auto-fix error: %s", exc)

        # Slice 2: GalTransl-style conditional post-dict (signal-gated only)
        try:
            from .conditional_post_dict import apply_conditional_post_dict

            polished_text, post_corr = apply_conditional_post_dict(
                polished_text,
                source_text=source_text,
                story_id=story_id,
            )
            if post_corr:
                log.info("[FINAL_QUALITY] conditional_post_dict=%s", post_corr)
        except Exception as exc:  # noqa: BLE001
            log.warning("[FINAL_QUALITY] conditional_post_dict error: %s", exc)

        # RLP P0.1: scrub matrix forbidden_you before relation gate
        polished_text = _apply_relation_forbidden_mop_inplace(
            polished_text,
            genre=ctx.genre,
            story_id=story_id,
            memory_dir=str(memory_dir or ""),
        )

        try:
            from scripts.story_pipeline.check_translation_quality import (
                dedupe_polished_repeats,
            )

            polished_text, n_dedupe = dedupe_polished_repeats(polished_text)
            if n_dedupe:
                log.info("[FINAL_QUALITY] deduped %d repeated paragraph(s)", n_dedupe)
        except Exception as exc:  # noqa: BLE001
            log.warning("[FINAL_QUALITY] dedupe error: %s", exc)

        # Safe only: strip source-script parentheticals like `Đoạn Sơn (斷岳劍法)`.
        # Do NOT blank all CJK — that would hide genuinely untranslated blocks
        # before cjk_not_translated can block save.
        try:
            from scripts.story_pipeline.novel_translation.tar_revise import (
                strip_cjk_parentheticals,
            )

            polished_text, n_cjk_paren = strip_cjk_parentheticals(polished_text)
            if n_cjk_paren:
                log.info(
                    "[FINAL_QUALITY] stripped %d source-script parenthetical(s)",
                    n_cjk_paren,
                )
        except Exception as exc:  # noqa: BLE001
            log.warning("[FINAL_QUALITY] CJK parenthetical strip error: %s", exc)

        polished_text = _term_alignment_autofix(
            polished_text,
            source_text=source_for_quality,
            genre=ctx.genre,
        )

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
        # Root prevention: residual platform notice + contract forbidden narrator
        try:
            from .ship_killers import append_ship_killer_codes
            from .story_contract import build_story_contract_from_context

            contract = build_story_contract_from_context(ctx)
            final_quality_blocking, final_quality_warnings = append_ship_killer_codes(
                polished_text,
                source=source_for_quality,
                story_id=story_id,
                genre=ctx.genre,
                char_map=str(getattr(ctx, "char_map_raw", "") or char_map_raw or ""),
                contract=contract,
                blocking=final_quality_blocking,
                warnings=final_quality_warnings,
            )
        except Exception as exc:  # noqa: BLE001
            log.warning("[FINAL_QUALITY] ship_killers error: %s", exc)
        final_quality_blocking = _term_alignment_append_blockers(
            polished_text,
            source_text=source_for_quality,
            genre=ctx.genre,
            blocking=final_quality_blocking,
        )
        final_quality_blocking, final_quality_warnings = _append_relation_register_gates(
            polished_text,
            genre=ctx.genre,
            story_id=story_id,
            memory_dir=str(memory_dir or ""),
            blocking=final_quality_blocking,
            warnings=final_quality_warnings,
        )
        if final_quality_blocking:
            log.error("[FINAL_QUALITY] blocking=%s", final_quality_blocking)
        if final_quality_warnings:
            log.warning("[FINAL_QUALITY] warnings=%s", final_quality_warnings)

        # Completeness: translate leftover EN spans that trip large_en_block (one pass).
        try:
            from .en_block_recover import (
                find_large_en_blocks,
                recover_large_en_blocks,
                should_recover_en_blocks,
            )

            if should_recover_en_blocks(final_quality_blocking):
                previews = find_large_en_blocks(
                    polished_text, cfg.source_language or "en"
                )
                for i, blk in enumerate(previews[:3], start=1):
                    log.warning(
                        "[EN_RECOVER] pending block%d preview=%r",
                        i,
                        blk[:120].replace("\n", " "),
                    )
                recovered, en_warn, n_en = recover_large_en_blocks(
                    polished_text,
                    source_language=cfg.source_language or "en",
                    genre=ctx.genre,
                    ollama_url=cfg.ollama_url,
                    model=_model_for_polish(cfg),
                    timeout=max(cfg.timeout_polisher, 300),
                    num_ctx=min(cfg.num_ctx_polisher, 8192),
                    keep_alive=cfg.keep_alive,
                )
                if en_warn:
                    log.warning("[EN_RECOVER] warnings=%s", en_warn)
                if n_en:
                    log.info("[EN_RECOVER] replaced %d EN span(s)", n_en)
                    polished_text = recovered
                    try:
                        from scripts.story_pipeline.soft_voice import (
                            apply_post_polish_deterministic_fixes,
                        )

                        polished_text, soft_en = apply_post_polish_deterministic_fixes(
                            polished_text, genre=ctx.genre, story_id=story_id
                        )
                        if soft_en:
                            log.info("[FINAL_QUALITY] post-EN soft_voice=%s", soft_en)
                    except Exception as exc:  # noqa: BLE001
                        log.warning("[EN_RECOVER] soft_voice error: %s", exc)
                    polished_text = _apply_relation_forbidden_mop_inplace(
                        polished_text,
                        genre=ctx.genre,
                        story_id=story_id,
                        memory_dir=str(memory_dir or ""),
                    )
                    polished_text = _term_alignment_autofix(
                        polished_text,
                        source_text=source_for_quality,
                        genre=ctx.genre,
                    )
                    final_quality_blocking, final_quality_warnings = (
                        run_full_quality_check(
                            polished_text,
                            genre=ctx.genre,
                            story_id=story_id,
                            slug=slug,
                            story_memory_dir=str(memory_dir or ""),
                            source_text=source_for_quality,
                            source_language=cfg.source_language,
                            log=log.warning,
                        )
                    )
                    final_quality_blocking = _term_alignment_append_blockers(
                        polished_text,
                        source_text=source_for_quality,
                        genre=ctx.genre,
                        blocking=final_quality_blocking,
                    )
                    final_quality_blocking, final_quality_warnings = (
                        _append_relation_register_gates(
                            polished_text,
                            genre=ctx.genre,
                            story_id=story_id,
                            memory_dir=str(memory_dir or ""),
                            blocking=final_quality_blocking,
                            warnings=final_quality_warnings,
                        )
                    )
                    if final_quality_blocking:
                        log.error(
                            "[FINAL_QUALITY] after EN recover blocking=%s",
                            final_quality_blocking,
                        )
                    else:
                        log.info("[FINAL_QUALITY] EN recover cleared blockers")
        except Exception as exc:  # noqa: BLE001
            log.warning("[EN_RECOVER] skipped: %s", exc)

        # MLVP: one stiff-only rewrite+mop retry (no wipe / no full retranslate).
        if final_quality_blocking and _blocking_is_stiff_only(final_quality_blocking):
            if not cfg.skip_voice_rewrite:
                try:
                    from .voice_rewriter import rewrite_paired_slices, voice_rewrite_enabled
                    from scripts.story_pipeline.soft_voice import (
                        apply_post_polish_deterministic_fixes,
                    )

                    if voice_rewrite_enabled():
                        log.info(
                            "[VOICE_REWRITE] stiff-only retry ch=%d blockers=%s",
                            chapter_number, final_quality_blocking,
                        )
                        # Use current polished_text (post mop/term), not stale polished_lines.
                        pairs = _slices_for_stiff_retry(
                            polished_text, chunks_to_process
                        )
                        retry_slices, retry_warn = rewrite_paired_slices(
                            pairs,
                            genre=ctx.genre,
                            entities=cfg.entities or None,
                            ollama_url=cfg.ollama_url,
                            model=_model_for_polish(cfg),
                            timeout=max(cfg.timeout_polisher, 600),
                            num_ctx=cfg.num_ctx_polisher,
                            keep_alive=cfg.keep_alive,
                            author_voice_block=(ctx.author_voice_block or ""),
                        )
                        voice_rewrite_warnings.extend(retry_warn)
                        polished_text = "\n\n".join(retry_slices)
                        if len(retry_slices) == len(chunk_results):
                            for cr, new_vi in zip(chunk_results, retry_slices):
                                first_id = (
                                    str(cr.polished_lines[0].get("line_id"))
                                    if cr.polished_lines
                                    else f"{cr.chunk_id}_voice"
                                )
                                cr.polished_lines = [
                                    {"line_id": first_id, "text_vi": new_vi}
                                ]
                        refresh_chunk_length_ratios(chunks_to_process, chunk_results)
                        polished_text, soft_corr2 = apply_post_polish_deterministic_fixes(
                            polished_text, genre=ctx.genre, story_id=story_id
                        )
                        if soft_corr2:
                            log.info(
                                "[FINAL_QUALITY] stiff-retry soft_voice=%s", soft_corr2
                            )
                        polished_text = _apply_relation_forbidden_mop_inplace(
                            polished_text,
                            genre=ctx.genre,
                            story_id=story_id,
                            memory_dir=str(memory_dir or ""),
                        )
                        # Same guard sequence as first pass: autofix → QA → term blockers.
                        polished_text = _term_alignment_autofix(
                            polished_text,
                            source_text=source_for_quality,
                            genre=ctx.genre,
                        )
                        final_quality_blocking, final_quality_warnings = (
                            run_full_quality_check(
                                polished_text,
                                genre=ctx.genre,
                                story_id=story_id,
                                slug=slug,
                                story_memory_dir=str(memory_dir or ""),
                                source_text=source_for_quality,
                                source_language=cfg.source_language,
                                log=log.warning,
                            )
                        )
                        final_quality_blocking = _term_alignment_append_blockers(
                            polished_text,
                            source_text=source_for_quality,
                            genre=ctx.genre,
                            blocking=final_quality_blocking,
                        )
                        final_quality_blocking, final_quality_warnings = (
                            _append_relation_register_gates(
                                polished_text,
                                genre=ctx.genre,
                                story_id=story_id,
                                memory_dir=str(memory_dir or ""),
                                blocking=final_quality_blocking,
                                warnings=final_quality_warnings,
                            )
                        )
                        if final_quality_blocking:
                            log.error(
                                "[FINAL_QUALITY] after stiff-retry blocking=%s",
                                final_quality_blocking,
                            )
                        else:
                            log.info("[FINAL_QUALITY] stiff-retry cleared blockers")
                except Exception as exc:  # noqa: BLE001
                    log.warning("[VOICE_REWRITE] stiff-only retry failed: %s", exc)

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

    # TP P1-Alpha: conservative semantic delta guard (feature-gated, OFF by default).
    # Runs AFTER every mutating stage; compares the final polish against the translated
    # baseline and repairs only high-confidence narrative-person corruptions (never a
    # whole-chapter rollback, never discards resolver/patcher/term-alignment fixes).
    try:
        from polish_delta_guard import (
            apply_semantic_delta_guard,
            semantic_delta_guard_enabled,
        )

        if semantic_delta_guard_enabled() and polished_text and translated_text:
            polished_text, _guard_rep = apply_semantic_delta_guard(translated_text, polished_text)
            if _guard_rep.changed or _guard_rep.shadow_unknown:
                log.info(
                    "[DELTA_GUARD] ch=%d repaired_self=%d restored_flip=%d unknown=%d fallback_rate=%.3f",
                    chapter_number, _guard_rep.repaired_self_pronoun,
                    _guard_rep.restored_person_flip, _guard_rep.shadow_unknown,
                    _guard_rep.fallback_rate,
                )
    except Exception as exc:  # noqa: BLE001
        log.warning("[DELTA_GUARD] skipped: %s", exc)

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

    # Step 8: Post-chapter settlement — only after full success gates (chunk QA + final quality + FINAL_QA)
    if memory_dir and result.success and not cfg.skip_memory_settlement:
        try:
            from .chapter_settlement import settle_chapter_memory

            settle_stats = settle_chapter_memory(
                memory_dir, chapter_number, polished_text,
            )
            if settle_stats.get("recap_saved") or settle_stats.get("wrong_translations_added"):
                log.info(
                    "[SETTLEMENT] ch=%d recap=%s glossary+=%s",
                    chapter_number,
                    settle_stats.get("recap_saved"),
                    settle_stats.get("wrong_translations_added"),
                )
        except Exception as exc:  # noqa: BLE001
            log.warning("[SETTLEMENT] skipped: %s", exc)
    elif cfg.skip_memory_settlement and memory_dir:
        log.info("[SETTLEMENT] skipped (skip_memory_settlement=1)")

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
