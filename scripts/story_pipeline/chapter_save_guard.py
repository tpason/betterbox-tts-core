#!/usr/bin/env python3
"""Single gate before writing translate/polish text to PostgreSQL.

Nothing reaches `chapters.*_text_content` without passing this module when
workers/CLI use commit_guarded_chapter_outputs().
"""
from __future__ import annotations

import argparse
from typing import TYPE_CHECKING, Any

from llm_quality_judge import judge_chapter_quality
from pilot_soft_save import pilot_soft_save_enabled
from term_alignment_check import check_term_alignment

if TYPE_CHECKING:
    from novel_translation.pipeline import PipelineResult


class SaveGateError(Exception):
    """Raised when chapter text must not be persisted."""

    def __init__(self, blocking: list[str]):
        self.blocking = blocking
        super().__init__(", ".join(blocking))


def _effective_judge_mode(args: argparse.Namespace, *, novel_engine: bool) -> str:
    if pilot_soft_save_enabled(args):
        return "warn"
    mode = str(getattr(args, "llm_judge", "") or "").strip().lower()
    if mode in {"off", "0", "false", "no"}:
        return "off"
    if mode in {"warn", "warning"}:
        return "warn"
    if mode in {"block", "fail", "error"}:
        return "block"
    # Default: novel engine stricter when caller did not set llm_judge.
    return "block" if novel_engine else "warn"


def verify_chapter_save_allowed(
    polished_text: str,
    *,
    source_text: str = "",
    genre: str = "",
    story_id: str = "",
    slug: str = "",
    char_map: str = "",
    source_language: str = "",
    story_memory_dir: str = "",
    pipeline_result: PipelineResult | None = None,
    args: argparse.Namespace | None = None,
    novel_engine: bool = False,
    translated_text: str = "",
) -> tuple[list[str], list[str]]:
    """Return (blocking, warnings). Raises SaveGateError if blocking non-empty."""
    from check_translation_quality import is_probably_vietnamese, is_strict_quality_gate, run_full_quality_check

    args = args or argparse.Namespace()
    blocking: list[str] = []
    warnings: list[str] = []

    text = (polished_text or "").strip()
    if len(text) < 100:
        blocking.append("output_too_short")
    elif not is_probably_vietnamese(text):
        blocking.append("not_vietnamese")

    if pipeline_result is not None:
        if pipeline_result.is_partial:
            blocking.append("pipeline_partial")
        if pipeline_result.error:
            blocking.append(f"pipeline_error:{pipeline_result.error[:120]}")
        eligible = getattr(pipeline_result, "save_eligible", pipeline_result.success)
        if pilot_soft_save_enabled(args):
            if not eligible:
                blocking.append("pipeline_not_success")
        elif not pipeline_result.success:
            blocking.append("pipeline_not_success")
        if novel_engine:
            tr = (translated_text or getattr(pipeline_result, "translated_text", "") or "").strip()
            if len(tr) < 100:
                blocking.append("translated_text_too_short")

    if blocking:
        raise SaveGateError(blocking)

    # Phase B/C: residual placeholders + post-pass verifier (warn by default)
    try:
        from chapter_quality_verifier import apply_verifier_to_lists

        blocking, warnings = apply_verifier_to_lists(
            polished_text,
            source_text=source_text,
            genre=genre,
            story_id=story_id,
            memory_dir=story_memory_dir,
            blocking=blocking,
            warnings=warnings,
        )
    except ImportError:
        try:
            from entity_placeholders import save_blocking_placeholder_issues

            blocking.extend(save_blocking_placeholder_issues(polished_text))
        except ImportError:
            pass

    if blocking:
        raise SaveGateError(blocking)

    b0, w0 = run_full_quality_check(
        polished_text,
        genre=genre,
        char_map=char_map,
        story_id=story_id,
        slug=slug,
        story_memory_dir=story_memory_dir,
        source_text=source_text,
        source_language=source_language,
        strict=is_strict_quality_gate(args),
    )
    blocking.extend(b0)
    if is_strict_quality_gate(args):
        blocking.extend(w0)
    else:
        warnings.extend(w0)

    if source_text:
        blocking.extend(check_term_alignment(source_text, polished_text, genre=genre))

    if novel_engine or genre in ("korean_cultivation", "western_fantasy", "tien_hiep", "huyen_huyen"):
        from golden_term_checklist import run_golden_checklist
        from story_quality_common import resolve_golden_profile

        profile = resolve_golden_profile(
            {
                "id": story_id,
                "language": source_language,
                "title": slug,
            },
            genre=genre,
        )
        golden = run_golden_checklist(
            {"chapter": polished_text},
            profile=profile,
            check_encouraged=False,
        )
        for finding in golden:
            if finding.severity == "blocking":
                blocking.append(f"golden:{finding.kind}:{finding.matched!r}")

    judge_mode = _effective_judge_mode(args, novel_engine=novel_engine)
    if judge_mode != "off" and source_text:
        judge_model = (
            str(getattr(args, "judge_model", "") or "").strip()
            or str(getattr(args, "translate_model", "") or "").strip()
            or "qwen3:14b"
        )
        judge = judge_chapter_quality(
            source_text,
            polished_text,
            genre=genre,
            ollama_url=str(getattr(args, "ollama_url", "http://127.0.0.1:11434")),
            model=judge_model,
            seed=story_id or slug,
        )
        if judge.error:
            err_code = f"judge_error:{judge.error}"
            if judge_mode == "block":
                blocking.append(err_code)
            else:
                warnings.append(err_code)
        for issue in judge.issues:
            if judge_mode == "block":
                blocking.append(issue)
            else:
                warnings.append(issue)
        warnings.extend(judge.warnings)

    if is_strict_quality_gate(args):
        blocking.extend(warnings)
        warnings = []

    try:
        from quality_gate_policy import partition_issues_for_gate_mode

        blocking, warnings = partition_issues_for_gate_mode(blocking, warnings)
    except ImportError:
        pass

    if blocking:
        raise SaveGateError(blocking)
    return blocking, warnings


def commit_guarded_chapter_outputs(
    chapter_id: str,
    *,
    polished_text: str,
    translated_text: str | None = None,
    polished_text_path: str | None = None,
    translated_text_path: str | None = None,
    clear_audio: bool = False,
    verify_kwargs: dict[str, Any],
    require_polish_locked_by: str | None = None,
    require_polish_locked_at: str | None = None,
) -> None:
    """Verify quality then persist chapter text columns + pending_audit status."""
    from golden_term_checklist import apply_golden_auto_fixes
    from story_db.story_pipeline_db import repository as repo
    from story_quality_common import resolve_golden_profile

    genre = str(verify_kwargs.get("genre") or "")
    golden_profile = resolve_golden_profile(
        {
            "id": verify_kwargs.get("story_id") or "",
            "language": verify_kwargs.get("source_language") or "",
            "title": verify_kwargs.get("slug") or "",
        },
        genre=genre,
    )
    polished_text, n_golden = apply_golden_auto_fixes(polished_text, profile=golden_profile)
    if n_golden:
        import logging

        logging.getLogger(__name__).info("[SAVE_GATE] golden auto-fix %d surfaces", n_golden)

    # TP D1: deterministic de-dup on the guarded save path (flag-gated, OFF default).
    # The repolish save path does not otherwise run dedupe; when POLISH_SAFE_DEDUP is on
    # this strips chunk-boundary repeats (prefix echoes + verbatim sentence repeats).
    from check_translation_quality import dedupe_polished_repeats, safe_dedup_enabled

    if safe_dedup_enabled():
        polished_text, n_dedup = dedupe_polished_repeats(polished_text)
        if n_dedup:
            import logging

            logging.getLogger(__name__).info("[SAVE_GATE] safe-dedup removed %d repeats", n_dedup)

    # TP D2: first-person pronoun pin (flag-gated, OFF default). No-op for non-first-person
    # chapters (story gate) and for text with no minority drift.
    from check_translation_quality import pin_first_person_pronoun, safe_pronoun_pin_enabled

    if safe_pronoun_pin_enabled():
        polished_text, n_pin = pin_first_person_pronoun(polished_text)
        if n_pin:
            import logging

            logging.getLogger(__name__).info("[SAVE_GATE] pronoun-pin normalized %d forms", n_pin)

    verify_chapter_save_allowed(polished_text, **verify_kwargs)
    repo.update_chapter_text_outputs(
        chapter_id,
        polished_text_path=polished_text_path,
        translated_text_path=translated_text_path,
        polished_text_content=polished_text,
        translated_text_content=translated_text,
        clear_audio=clear_audio,
        quality_status="pending_audit",
        require_polish_locked_by=require_polish_locked_by,
        require_polish_locked_at=require_polish_locked_at,
    )
