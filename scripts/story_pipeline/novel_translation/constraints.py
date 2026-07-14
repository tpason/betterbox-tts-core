"""Deterministic constraint scan for TAR (Translate-and-Revise).

Runs after polish — polisher can reintroduce forbidden terms or drop glossary targets.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Literal

from .context import StoryContext
from .qa import QAReport, Violation, run_deterministic_qa
from .segmenter import Chunk

ConstraintKind = Literal[
    "golden",
    "term_alignment",
    "glossary",
    "pronoun",
    "catchup",
    "cjk",
    "length_ratio",
]

# Not fixable by constraint-targeted revise — pipeline/chunk retry territory.
_NON_TAR_KINDS = frozenset({"length_ratio"})


@dataclass
class ConstraintFailure:
    kind: ConstraintKind
    current: str
    expected: str
    reason: str
    line_id: str = ""
    confidence: float = 1.0
    fix_mode: Literal["deterministic", "llm"] = "deterministic"

    def key(self) -> tuple[str, str, str, str]:
        return (self.kind, self.line_id, self.current, self.expected)


@dataclass
class ConstraintScanResult:
    failures: list[ConstraintFailure] = field(default_factory=list)
    qa_report: QAReport | None = None

    @property
    def tar_eligible(self) -> list[ConstraintFailure]:
        return [f for f in self.failures if f.kind not in _NON_TAR_KINDS]

    @property
    def has_blocking_length(self) -> bool:
        return any(f.kind == "length_ratio" for f in self.failures)


def _golden_profile(genre: str) -> str:
    g = (genre or "").strip().lower()
    if "regressor" in g or g == "korean_cultivation":
        return "korean_cultivation_regressor"
    if g in ("korean_cultivation", "tien_hiep", "huyen_huyen"):
        return "korean_cultivation"
    return "korean_cultivation_regressor"


_GOLDEN_CANONICAL: dict[str, str] = {
    "hồi phục": "hồi quy",
    "trọng sinh": "hồi quy",
    "thế kí": "ấn quyết",
    "thế kỷ": "ấn quyết",
    "thế kỉ": "ấn quyết",
}


def _expected_for_golden(matched: str) -> str:
    low = matched.lower()
    return _GOLDEN_CANONICAL.get(low, "")


def _expected_for_term_anchor(anchor_id: str) -> str:
    hints = {
        "hand_seal": "ấn quyết",
        "spiritual_power": "linh lực",
    }
    return hints.get(anchor_id, "")


def _parse_term_alignment(issue: str) -> tuple[str, str]:
    """term_alignment:hand_seal:'thế kí' → (anchor, wrong)."""
    parts = issue.split(":", 2)
    wrong = parts[2].strip().strip("'\"") if len(parts) >= 3 else ""
    anchor = parts[1] if len(parts) >= 2 else ""
    return anchor, wrong


def _dedupe_failures(failures: list[ConstraintFailure]) -> list[ConstraintFailure]:
    seen: set[tuple[str, str, str, str]] = set()
    out: list[ConstraintFailure] = []
    for f in failures:
        k = f.key()
        if k in seen:
            continue
        seen.add(k)
        out.append(f)
    return out


def scan_chunk_constraints(
    chunk: Chunk,
    lines: list[dict],
    *,
    ctx: StoryContext,
    resolution: dict[str, Any],
    genre: str = "",
) -> ConstraintScanResult:
    """Scan polished chunk lines for fixable constraint violations."""
    joined = " ".join(item.get("text_vi") or "" for item in lines)
    failures: list[ConstraintFailure] = []

    if not joined.strip():
        return ConstraintScanResult(failures=[], qa_report=None)

    # Golden forbidden surfaces (regressor/cultivation)
    try:
        from golden_term_checklist import run_golden_checklist

        profile = _golden_profile(genre or ctx.genre)
        for finding in run_golden_checklist(
            {"chunk": joined},
            profile=profile,
            check_encouraged=False,
        ):
            if finding.severity != "blocking":
                continue
            expected = _expected_for_golden(finding.matched)
            failures.append(
                ConstraintFailure(
                    kind="golden",
                    current=finding.matched,
                    expected=expected or finding.matched,
                    reason=finding.detail,
                    fix_mode="deterministic" if expected else "llm",
                )
            )
    except Exception:
        pass

    # EN↔VI term anchors
    try:
        from term_alignment_check import check_term_alignment

        for issue in check_term_alignment(chunk.source_text, joined, genre=genre or ctx.genre):
            anchor, wrong = _parse_term_alignment(issue)
            if not wrong:
                continue
            expected = _expected_for_term_anchor(anchor)
            failures.append(
                ConstraintFailure(
                    kind="term_alignment",
                    current=wrong,
                    expected=expected,
                    reason=issue,
                    fix_mode="deterministic" if expected else "llm",
                )
            )
    except Exception:
        pass

    # Catchup replacements merged into glossary (source=wrong, target_vi=correct)
    for entry in ctx.glossary:
        if entry.notes != "quality_catchup" or not entry.source or not entry.target_vi:
            continue
        if entry.source in joined:
            failures.append(
                ConstraintFailure(
                    kind="catchup",
                    current=entry.source,
                    expected=entry.target_vi,
                    reason=f"catchup: {entry.source!r} → {entry.target_vi!r}",
                    fix_mode="deterministic",
                )
            )

    translation = {"lines": lines}
    qa_report = run_deterministic_qa(chunk, translation, resolution, ctx)

    for v in qa_report.violations:
        failures.extend(_violations_to_failures(v))

    return ConstraintScanResult(
        failures=_dedupe_failures(failures),
        qa_report=qa_report,
    )


def _violations_to_failures(v: Violation) -> list[ConstraintFailure]:
    if v.type == "length_ratio":
        return [
            ConstraintFailure(
                kind="length_ratio",
                current=v.current,
                expected=v.expected,
                reason=v.reason,
                line_id=v.line_id,
                confidence=v.confidence,
                fix_mode="llm",
            )
        ]
    if v.type == "cjk_leakage":
        return [
            ConstraintFailure(
                kind="cjk",
                current=v.current[:80],
                expected="",
                reason=v.reason,
                line_id=v.line_id,
                fix_mode="deterministic",
            )
        ]
    if v.type == "glossary_error":
        missing = (v.expected or "").strip()
        return [
            ConstraintFailure(
                kind="glossary",
                current=v.current,
                expected=missing,
                reason=v.reason,
                line_id=v.line_id,
                fix_mode="llm" if missing else "deterministic",
            )
        ]
    if v.type == "pronoun_error":
        return [
            ConstraintFailure(
                kind="pronoun",
                current=v.current,
                expected=v.expected,
                reason=v.reason,
                line_id=v.line_id,
                confidence=v.confidence,
                fix_mode="deterministic" if v.current and v.expected else "llm",
            )
        ]
    return []
