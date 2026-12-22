"""Quality gate modes: bulk (throughput) vs strict/pre_audio (ship).

Codex 2026-09-24: do not measure models under FP-prone style blockers.
Bulk SAVE blocks only objective corruption/loss; style/register → warnings + mop.
Strict/pre_audio uses the full blocking set on reader/TTS-cleaned text before audio.

Env:
  QUALITY_GATE_MODE=strict|pre_audio|bulk
    strict / pre_audio — full ship gate (default)
    bulk / soft / throughput — objective blockers only
"""
from __future__ import annotations

import os
from typing import Iterable

# Canonical mode names
MODE_STRICT = "strict"
MODE_PRE_AUDIO = "pre_audio"
MODE_BULK = "bulk"

# Objective corruption / loss — block in every mode (including bulk).
# Style/register/calque/narrator compounds are mop+warn in bulk; block in strict.
OBJECTIVE_ISSUE_PREFIXES: tuple[str, ...] = (
    "not_vietnamese",
    "output_too_short",
    "cjk_not_translated",
    "repeated_content",
    "large_en_block",  # material EN after name-gloss dialogue FP policy
    "platform_notice",
    "pipeline_",
    "length_ratio_low",
    "truncated_output",
    "structure_drift:",
    "term/name drift",  # glossary fidelity
    "golden:",
    "placeholder",
    "residual_placeholder",
    "entity_placeholder",
    "verifier:empty",
)


def gate_mode() -> str:
    """Return normalized gate mode from QUALITY_GATE_MODE."""
    raw = (os.environ.get("QUALITY_GATE_MODE") or "strict").strip().lower()
    if raw in {"bulk", "soft", "throughput", "fast"}:
        return MODE_BULK
    if raw in {"pre_audio", "pre-audio", "audio", "preaudio"}:
        return MODE_PRE_AUDIO
    if raw in {"strict", "full", "default", ""}:
        return MODE_STRICT
    # Unknown → strict (safe)
    return MODE_STRICT


def is_bulk_gate() -> bool:
    return gate_mode() == MODE_BULK


def is_strict_text_gate() -> bool:
    """True when style/register issues still block SAVE (strict or pre_audio)."""
    return gate_mode() != MODE_BULK


def is_objective_issue(issue: str) -> bool:
    """True if issue is objective corruption/loss (blocks even in bulk)."""
    s = (issue or "").strip()
    if not s:
        return False
    sl = s.lower()
    if "__ent_" in sl:
        return True
    for prefix in OBJECTIVE_ISSUE_PREFIXES:
        if sl.startswith(prefix.lower()):
            return True
    return False


def partition_issues_for_gate_mode(
    blocking: Iterable[str] | None,
    warnings: Iterable[str] | None = None,
) -> tuple[list[str], list[str]]:
    """Apply gate mode to issue lists.

    bulk: keep only objective codes in blocking; demote the rest to warnings.
    strict/pre_audio: pass through unchanged.
    """
    blocking_in = [str(x) for x in (blocking or []) if str(x).strip()]
    warnings_in = [str(x) for x in (warnings or []) if str(x).strip()]
    if not is_bulk_gate():
        return list(blocking_in), list(warnings_in)

    keep: list[str] = []
    demoted: list[str] = []
    for item in blocking_in:
        if is_objective_issue(item):
            keep.append(item)
        else:
            demoted.append(item)
    # Preserve order; avoid dupes in warnings
    warn_out = list(warnings_in)
    seen = set(warn_out)
    for item in demoted:
        if item not in seen:
            warn_out.append(item)
            seen.add(item)
    return keep, warn_out


def filter_objective_codes(codes: Iterable[str] | None) -> list[str]:
    """Keep only objective codes (for bulk ship-killer / dirty classification)."""
    return [c for c in (codes or []) if is_objective_issue(str(c))]
