#!/usr/bin/env python3
"""Arc-level translate/polish review (ainovel scope=arc, adapted for dịch).

Checks cross-chapter consistency in a sliding window — deterministic + optional LLM.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

import requests

from style_stats import compute_style_stats

ARC_WINDOW_DEFAULT = 5

# Arc dimensions for translation QA (not pacing/foreshadow from ainovel fiction writing)
ARC_DIMENSIONS = (
    "terminology_consistency",
    "pronoun_consistency",
    "style_fatigue",
    "translation_continuity",
)

_FORBIDDEN_PRONOUN_RE = re.compile(
    r"\b(hắn|nàng|lão|y|ngươi|bổn tọa)\b",
    re.IGNORECASE,
)

ARC_LLM_PROMPT = """/no_think
Bạn là biên tập QA arc {n} chương liên tiếp (bản dịch SOURCE→VI đã polish).
Genre: {genre}

Đánh giá tính nhất quán XUYÊN CHƯƠNG (không đánh từng chương riêng lẻ):
- terminology_consistency: tên/thuật ngữ có đổi variant không hợp lý giữa các chương
- pronoun_consistency: xưng hô nhân vật ổn định qua arc
- style_fatigue: lặp cấu trúc/cụm từ AI xuyên arc
- translation_continuity: mạch dịch liền mạch, không đột ngột đổi register

Trả DUY NHẤT JSON:
{{
  "dimensions": [{{"dimension": "<tên>", "score": 0, "comment": "..."}}],
  "issues": [{{"type": "<dimension>", "severity": "critical|error|warning", "description": "...", "evidence": "...", "suggestion": "..."}}],
  "summary": "...",
  "affected_chapters": [1, 2]
}}

4 chiều bắt buộc. evidence phải trích từ OUTPUT.

{chapters_block}

CHAR_MAP:
{char_map}
"""


@dataclass
class ArcReviewResult:
    from_chapter: int = 0
    to_chapter: int = 0
    dimensions: list[dict[str, Any]] = field(default_factory=list)
    issues: list[dict[str, Any]] = field(default_factory=list)
    summary: str = ""
    final_verdict: str = "accept"
    escalation_reason: str = ""
    deterministic_warnings: list[str] = field(default_factory=list)
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "from_chapter": self.from_chapter,
            "to_chapter": self.to_chapter,
            "dimensions": self.dimensions,
            "issues": self.issues,
            "summary": self.summary,
            "final_verdict": self.final_verdict,
            "escalation_reason": self.escalation_reason,
            "deterministic_warnings": self.deterministic_warnings,
            "error": self.error,
        }

    @property
    def blocking_codes(self) -> list[str]:
        if self.final_verdict == "accept":
            return []
        return [f"arc:{self.final_verdict}"]


def _arc_deterministic_checks(
    chapters: list[dict[str, Any]],
    *,
    genre: str = "",
) -> list[str]:
    """Fast cross-chapter checks without LLM."""
    warnings: list[str] = []
    polished_list = [str(c.get("polished") or "") for c in chapters if c.get("polished")]
    if len(polished_list) < 2:
        return warnings

    stats = compute_style_stats(polished_list)
    if stats:
        warnings.extend(stats.to_quality_warnings())

    if genre in {"western_fantasy", "do_thi", "lang_man"}:
        counts = [len(_FORBIDDEN_PRONOUN_RE.findall(t)) for t in polished_list]
        if any(n > 0 for n in counts) and not all(n > 0 for n in counts):
            warnings.append("arc:pronoun_register_drift:forbidden_pronoun_mixed_across_chapters")

    # Name variant heuristic: same Latin name with different casing/spacing across chapters
    name_pat = re.compile(r"\b([A-Z][a-z]+(?:\s+[A-Z][a-z]+)+)\b")
    variants: dict[str, set[str]] = {}
    for ch in chapters:
        text = str(ch.get("polished") or "")
        for m in name_pat.finditer(text):
            norm = re.sub(r"\s+", " ", m.group(1).lower())
            variants.setdefault(norm, set()).add(m.group(1))
    for norm, forms in variants.items():
        if len(forms) > 1:
            warnings.append(f"arc:terminology_drift:{norm}:{','.join(sorted(forms)[:3])}")

    return warnings


def _dimension_verdict(score: int) -> str:
    if score >= 80:
        return "pass"
    if score >= 60:
        return "warning"
    return "fail"


def _derive_arc_verdict(
    dimensions: list[dict[str, Any]],
    issues: list[dict[str, Any]],
) -> tuple[str, str]:
    if any(str(i.get("severity")) == "critical" for i in issues):
        return "retranslate", "critical arc issue"
    for dim in dimensions:
        name = str(dim.get("dimension") or "")
        score = int(dim.get("score") or 0)
        if name in {"terminology_consistency", "translation_continuity"} and score < 60:
            return "retranslate", f"arc critical dim fail: {name}({score})"
    weak = [d for d in dimensions if _dimension_verdict(int(d.get("score") or 0)) != "pass"]
    if weak or any(str(i.get("severity")) == "error" for i in issues):
        return "polish", "arc needs polish"
    return "accept", ""


def _build_arc_chapters_block(chapters: list[dict[str, Any]], max_chars: int = 2500) -> str:
    blocks: list[str] = []
    for ch in chapters:
        num = int(ch.get("chapter_number") or 0)
        pol = str(ch.get("polished") or "")[:max_chars]
        blocks.append(f"=== CHƯƠNG {num} (OUTPUT rút gọn) ===\n{pol}")
    return "\n\n".join(blocks)


def run_arc_review(
    chapters: list[dict[str, Any]],
    *,
    genre: str = "",
    char_map_excerpt: str = "",
    ollama_url: str = "http://127.0.0.1:11434",
    model: str = "qwen3:14b",
    num_ctx: int = 16384,
    timeout: int = 420,
    use_llm: bool = True,
) -> ArcReviewResult:
    if len(chapters) < 2:
        return ArcReviewResult(error="need_at_least_2_chapters")

    nums = [int(c.get("chapter_number") or 0) for c in chapters]
    result = ArcReviewResult(from_chapter=min(nums), to_chapter=max(nums))
    result.deterministic_warnings = _arc_deterministic_checks(chapters, genre=genre)

    if not use_llm:
        # ponytail: deterministic arc is observational until heuristics are calibrated (R1).
        # Warnings are stored on the result; quality_audit attaches them as tier-4 warnings only.
        return result

    prompt = ARC_LLM_PROMPT.format(
        n=len(chapters),
        genre=genre or "auto",
        chapters_block=_build_arc_chapters_block(chapters),
        char_map=(char_map_excerpt or "(none)")[:3000],
    )
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "stream": False,
        "options": {"temperature": 0, "num_ctx": num_ctx},
        "keep_alive": "30m",
    }
    try:
        resp = requests.post(f"{ollama_url.rstrip('/')}/api/chat", json=payload, timeout=timeout)
        resp.raise_for_status()
        raw = resp.json().get("message", {}).get("content", "")
        for tag in ("think", "redacted_thinking"):
            raw = re.sub(rf"<{tag}>.*?</{tag}>", "", raw, flags=re.DOTALL)
        raw = raw.strip()
        m = re.search(r"\{.*\}", raw, flags=re.DOTALL)
        if not m:
            raise ValueError("no JSON in arc review")
        data = json.loads(m.group(0))
        result.dimensions = [d for d in (data.get("dimensions") or []) if isinstance(d, dict)]
        result.issues = [i for i in (data.get("issues") or []) if isinstance(i, dict)]
        result.summary = str(data.get("summary") or "").strip()
        verdict, reason = _derive_arc_verdict(result.dimensions, result.issues)
        if result.deterministic_warnings and verdict == "accept":
            verdict, reason = "polish", "deterministic arc warnings"
        result.final_verdict = verdict
        result.escalation_reason = reason
        return result
    except Exception as exc:  # noqa: BLE001
        result.error = type(exc).__name__
        if result.deterministic_warnings:
            result.final_verdict = "polish"
            result.escalation_reason = result.error
        return result
