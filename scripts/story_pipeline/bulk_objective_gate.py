"""Persisted post-save objective gate for bulk translate/polish.

Codex 2026-09-25: bulk `saved_clean` must include Tier0 objective blockers that need
source text (esp. structure_drift:dialogue_lines). Ship-killers alone are not enough.

Always TTS-clean polished text the same way SAVE does, then merge:
  - ship-killer codes (filtered to objective in bulk mode)
  - check_polished_quality + split_blocking (completeness / corruption)

Fail closed: evaluator/cleaner errors become objective `pipeline_gate_error:*` codes
(never empty → saved_clean).
"""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from novel_translation.ship_killers import QualityContext


def _tts_clean(text: str) -> tuple[str, str | None]:
    """Return (cleaned, error_code_or_None)."""
    try:
        from polish_chapter_texts_ollama import clean_for_audiobook_tts

        return clean_for_audiobook_tts(text or "").strip(), None
    except Exception as exc:  # noqa: BLE001
        return (text or "").strip(), f"pipeline_gate_error:tts_clean:{type(exc).__name__}"


def evaluate_persisted_objective(
    polished: str,
    source: str = "",
    *,
    source_language: str = "en",
    qctx: "QualityContext | None" = None,
    genre: str = "",
) -> list[str]:
    """Return objective blocker codes for persisted polished text.

    Empty list ⇒ eligible for saved_clean / skip-already-clean.
    """
    text, clean_err = _tts_clean(polished)
    codes: list[str] = []
    if clean_err:
        codes.append(clean_err)
    if not text:
        return codes

    src = source or ""

    if qctx is not None:
        from novel_translation.ship_killers import evaluate_ship_killers

        codes.extend(i.as_code() for i in evaluate_ship_killers(text, src, qctx))

    try:
        from check_translation_quality import (
            check_polished_quality,
            split_blocking_warnings,
        )

        issues = check_polished_quality(
            text,
            genre=genre or getattr(qctx, "genre", "") or "",
            source_text=src,
            source_language=source_language or "en",
        )
        blocking, _warnings = split_blocking_warnings(
            issues, source_language=source_language or "en"
        )
        codes.extend(blocking)
    except Exception as exc:  # noqa: BLE001 — fail closed
        codes.append(f"pipeline_gate_error:quality:{type(exc).__name__}")

    # Dedupe preserve order
    seen: set[str] = set()
    uniq: list[str] = []
    for c in codes:
        s = str(c).strip()
        if not s or s in seen:
            continue
        seen.add(s)
        uniq.append(s)

    try:
        from quality_gate_policy import filter_objective_codes, is_bulk_gate

        if is_bulk_gate():
            # pipeline_gate_error must survive bulk filter
            obj = filter_objective_codes(uniq)
            for s in uniq:
                if s.startswith("pipeline_gate_error") and s not in obj:
                    obj.append(s)
            return obj
    except ImportError:
        pass
    return uniq


# Alias used by run_novel_bulk_gated
evaluate_bulk_objective = evaluate_persisted_objective
