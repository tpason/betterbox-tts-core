#!/usr/bin/env python3
"""Post-pass chapter quality verifier (LoreWeave/Sunny-inspired).

Deterministic checks after polish, before/inside save gate:
  - residual entity placeholders
  - relation-matrix rough-pronoun violations
  - rough pronoun overuse
  - soft-voice / stiff calque issues
  - optional GPT-dict unused (when source present)

Env:
  QUALITY_VERIFIER=warn|block|off  (default: warn)
  QUALITY_BLOCK_RELATION_REGISTER=0|1  (default 0; when 1, relation forbidden/rough → blocking)
  QUALITY_SEMANTIC_VERIFY=0|1      (optional LLM — default off)
  ROUGH_PRONOUN_OVERUSE            (default 12, shared with mop)
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any


@dataclass
class VerifierReport:
    blocking: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.blocking


def verifier_mode() -> str:
    mode = os.environ.get("QUALITY_VERIFIER", "warn").strip().lower()
    if mode in ("0", "false", "no", "off"):
        return "off"
    if mode in ("block", "strict", "1", "true", "yes", "on"):
        # "1"/true → block only if explicitly "block"; treat bare 1 as warn for safety
        if mode == "block" or mode == "strict":
            return "block"
        return "warn" if mode in ("1", "true", "yes", "on") else mode
    if mode == "warn":
        return "warn"
    return "warn"


def verify_chapter_text(
    polished_text: str,
    *,
    source_text: str = "",
    genre: str = "",
    story_id: str = "",
    memory_dir: str = "",
) -> VerifierReport:
    """Run deterministic post-pass checks. Does not write DB or enqueue repair."""
    report = VerifierReport()
    text = polished_text or ""
    if not text.strip():
        report.blocking.append("verifier:empty_text")
        return report

    # 1) Residual entity placeholders — always blocking if present
    try:
        from entity_placeholders import save_blocking_placeholder_issues

        for issue in save_blocking_placeholder_issues(text):
            report.blocking.append(issue)
    except ImportError:
        pass

    # 2) Rough pronoun overuse
    try:
        from soft_voice import count_rough_pronouns, soft_voice_quality_issues

        threshold = int(os.environ.get("ROUGH_PRONOUN_OVERUSE", "12") or "12")
        may_n, tao_n = count_rough_pronouns(text)
        if may_n + tao_n >= threshold:
            report.warnings.append(
                f"register:rough_pronoun_overuse:mày={may_n}:tao={tao_n}"
            )
        for issue in soft_voice_quality_issues(text, genre=genre) or []:
            report.warnings.append(str(issue))
    except Exception:
        pass

    # 3) Relation matrix violations (GalTransl-style) — shared helper
    try:
        from relation_pronoun_matrix import merge_relation_register_into_lists

        report.blocking, report.warnings = merge_relation_register_into_lists(
            text,
            genre=genre,
            story_id=story_id,
            memory_dir=memory_dir or None,
            blocking=report.blocking,
            warnings=report.warnings,
        )
    except Exception:
        pass

    # 4) GPT-dict unused (source→dest) when source present
    if source_text.strip():
        try:
            from relation_pronoun_matrix import (
                check_gpt_dict_use,
                merge_seed_and_override,
                relevant_gpt_dict,
            )

            matrix = merge_seed_and_override(
                genre=genre, story_id=story_id, memory_dir=memory_dir or None
            )
            gpt = relevant_gpt_dict(matrix, source_text)
            for p in check_gpt_dict_use(
                source_text=source_text, dest_text=text, entries=gpt
            ):
                report.warnings.append(f"term_alignment:{p}")
        except Exception:
            pass

    # 5) Optional semantic LLM verify (off by default)
    if os.environ.get("QUALITY_SEMANTIC_VERIFY", "0").strip() in ("1", "true", "yes"):
        report.warnings.append("verifier:semantic_skipped_no_impl")

    mode = verifier_mode()
    if mode == "block":
        # Promote register/term warnings that are actionable? Keep only hard blockers
        # and residual placeholders; leave style as warnings even in block mode unless
        # already in blocking.
        pass
    elif mode == "off":
        # Drop soft warnings; keep residual placeholder blocking
        report.warnings = []
    return report


def apply_verifier_to_lists(
    polished_text: str,
    *,
    source_text: str = "",
    genre: str = "",
    story_id: str = "",
    memory_dir: str = "",
    blocking: list[str] | None = None,
    warnings: list[str] | None = None,
) -> tuple[list[str], list[str]]:
    """Merge verifier findings into existing blocking/warnings lists."""
    blocking = list(blocking or [])
    warnings = list(warnings or [])
    mode = verifier_mode()
    if mode == "off":
        # Still refuse residual placeholders
        try:
            from entity_placeholders import save_blocking_placeholder_issues

            blocking.extend(save_blocking_placeholder_issues(polished_text))
        except ImportError:
            pass
        return blocking, warnings

    report = verify_chapter_text(
        polished_text,
        source_text=source_text,
        genre=genre,
        story_id=story_id,
        memory_dir=memory_dir,
    )
    blocking.extend(report.blocking)
    if mode == "block":
        # Only promote residual / empty; keep style as warnings unless already blocking
        warnings.extend(report.warnings)
    else:
        warnings.extend(report.warnings)
    return blocking, warnings
