"""Canonical ship-killer evaluation — SAVE and audit must share this.

Root prevention (not post-mop): bad modes that used to recur on every new
chapter (platform-notice VI paraphrase, contract forbidden narrator) are
blocking codes here so Final Quality cannot SAVE them.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

POLICY_VERSION = "ship_killers.v1"

_DIALOGUE_QUOTES = re.compile(
    r'[“"][^”"]*[”"]|'
    r"'[^']*'|"
    r"‘[^’]*’"
)


@dataclass(frozen=True)
class QualityContext:
    story_id: str = ""
    genre: str = ""
    char_map: str = ""
    forbidden_narrator: tuple[str, ...] = ()
    policy_version: str = POLICY_VERSION


@dataclass
class ShipIssue:
    code: str
    severity: str  # blocking | warning
    evidence: str = ""

    def as_code(self) -> str:
        if self.evidence:
            return f"{self.code}:{self.evidence}"
        return self.code


def narrative_spans_only(text: str) -> str:
    """Remove quoted dialogue so narrator bans don't hit speech (Codex #4)."""
    return _DIALOGUE_QUOTES.sub(" ", text or "")


def find_residual_platform_notices(text: str) -> list[str]:
    """Lines that still look like platform boilerplate after strip."""
    try:
        from scripts.story_pipeline.platform_notice_strip import is_platform_notice_line
    except ImportError:
        from platform_notice_strip import is_platform_notice_line  # type: ignore

    hits: list[str] = []
    for para in re.split(r"\n\s*\n", text or ""):
        block = (para or "").strip()
        if block and is_platform_notice_line(block):
            hits.append(block[:120])
            continue
        for line in (para or "").split("\n"):
            if is_platform_notice_line(line):
                hits.append(line.strip()[:120])
    return hits


def find_forbidden_narrator_hits(
    text: str, forbidden: tuple[str, ...] | list[str]
) -> list[str]:
    """Whole-word hits in narrative (non-dialogue) spans only.

    Single-letter ``y`` is never blocked here — too many FP (Y phục, …).
    Use pronoun mop for literary ``y`` instead of SAVE-block.

    ``lão`` skips age-noun compounds ``ông/bà/cụ/trưởng lão``, ``lão già``,
    veteran ``lão thành``, skill ``lão luyện`` (Soldier FP series) while still
    blocking narrator ``Lão nói`` / bare ``lão dẫn…``.
    """
    if not forbidden:
        return []
    narr = narrative_spans_only(text)
    hits: list[str] = []
    for term in forbidden:
        t = (term or "").strip()
        if not t:
            continue
        # Root: never block single-char tokens (Y phục / sentence-initial Y)
        if len(t) <= 1:
            continue
        if t.lower() == "lão":
            # Exclude age/role nouns and lexical compounds (match QA whitelist).
            pat = re.compile(
                rf"(?<![\wÀ-ỹ])(?<!ông )(?<!Ông )(?<!bà )(?<!Bà )(?<!cụ )(?<!Cụ )"
                rf"(?<!trưởng )(?<!Trưởng )"
                rf"{re.escape(t)}(?![\wÀ-ỹ])(?! thành)(?! Thành)"
                rf"(?! luyện)(?! Luyện)(?! già)(?! Già)",
                re.IGNORECASE,
            )
        else:
            pat = re.compile(rf"(?<![\wÀ-ỹ]){re.escape(t)}(?![\wÀ-ỹ])", re.IGNORECASE)
        if pat.search(narr):
            hits.append(t)
    return hits


def build_quality_context(
    *,
    story_id: str = "",
    genre: str = "",
    char_map: str = "",
    contract: Any | None = None,
) -> QualityContext:
    forbidden: list[str] = []
    if contract is not None:
        raw = getattr(contract, "forbidden_narrator", None) or []
        if isinstance(raw, (list, tuple)):
            forbidden = [str(x).strip() for x in raw if str(x).strip()]
    return QualityContext(
        story_id=story_id or "",
        genre=genre or "",
        char_map=char_map or "",
        forbidden_narrator=tuple(forbidden),
    )


# Only line_id is a hard ship-killer; bare `{`/`}` cleaned by strip, not blocked alone.
_SEGMENT_JSON_LINE_ID = re.compile(
    r'(?m)^\s*[\[\{,]?\s*"line_id"\s*:\s*"p\d+_[nd]\d+"?'
    r'|(?:"line_id"\s*:\s*"p\d+_[nd]\d+"?)'
)
_POLISH_NOTES_LEAK = re.compile(r'(?m)^\s*"polish_notes"\s*:|"polish_notes"\s*:\s*\[')
_CORNER_BRACKET_RE = re.compile(r"[『』]")


def find_segment_json_leaks(text: str) -> list[str]:
    """Pipeline segment / voice-rewrite JSON fragments leaked into polished text."""
    hits: list[str] = []
    for m in _SEGMENT_JSON_LINE_ID.finditer(text or ""):
        hits.append((m.group(0) or "").strip()[:80])
        if len(hits) >= 5:
            break
    for m in _POLISH_NOTES_LEAK.finditer(text or ""):
        hits.append((m.group(0) or "").strip()[:80])
        if len(hits) >= 5:
            break
    return hits


def find_corner_bracket_leaks(text: str) -> list[str]:
    """Fullwidth corner quotes used as dialogue wrappers (Soldier artifact)."""
    n = len(_CORNER_BRACKET_RE.findall(text or ""))
    return [f"corner×{n}"] if n else []


def evaluate_ship_killers(
    text: str,
    source: str,
    ctx: QualityContext,
    *,
    policy_version: str = POLICY_VERSION,
) -> list[ShipIssue]:
    """Pure evaluator — same codes for Final QA append and audit Tier0."""
    _ = source  # reserved for completeness parity later
    _ = policy_version
    issues: list[ShipIssue] = []

    for hit in find_residual_platform_notices(text):
        issues.append(
            ShipIssue(
                code="platform_notice_residual",
                severity="blocking",
                evidence=hit[:80],
            )
        )

    for hit in find_segment_json_leaks(text):
        issues.append(
            ShipIssue(
                code="pipeline_segment_json",
                severity="blocking",
                evidence=hit[:80],
            )
        )

    for hit in find_corner_bracket_leaks(text):
        issues.append(
            ShipIssue(
                code="pipeline_corner_brackets",
                severity="blocking",
                evidence=hit,
            )
        )

    for term in find_forbidden_narrator_hits(text, ctx.forbidden_narrator):
        issues.append(
            ShipIssue(
                code="forbidden_narrator",
                severity="blocking",
                evidence=term,
            )
        )

    return issues


def append_ship_killer_codes(
    text: str,
    *,
    source: str = "",
    story_id: str = "",
    genre: str = "",
    char_map: str = "",
    contract: Any | None = None,
    blocking: list[str] | None = None,
    warnings: list[str] | None = None,
) -> tuple[list[str], list[str]]:
    """Merge ship-killer codes into existing blocking/warning lists."""
    qctx = build_quality_context(
        story_id=story_id, genre=genre, char_map=char_map, contract=contract
    )
    found = evaluate_ship_killers(text, source, qctx)
    blocking_out = list(blocking or [])
    warnings_out = list(warnings or [])
    for issue in found:
        code = issue.as_code()
        if issue.severity == "blocking":
            if code not in blocking_out:
                blocking_out.append(code)
        elif code not in warnings_out and code not in blocking_out:
            warnings_out.append(code)
    try:
        from quality_gate_policy import partition_issues_for_gate_mode

        return partition_issues_for_gate_mode(blocking_out, warnings_out)
    except ImportError:
        return blocking_out, warnings_out
