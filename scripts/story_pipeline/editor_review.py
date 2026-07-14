#!/usr/bin/env python3
"""Structured editor-style review for translate/polish (ainovel-cli save_review port).

LLM returns dimension scores + issues with evidence; **code** derives verdicts
(accept / polish / retranslate) — LLM cannot override escalation.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Literal

import requests

EditorVerdict = Literal["accept", "polish", "retranslate"]

DIMENSIONS = (
    "faithfulness",
    "terminology",
    "pronoun_register",
    "naturalness",
    "completeness",
    "dialogue",
    "tts_readiness",
)

CRITICAL_DIMENSIONS = frozenset({"faithfulness", "completeness"})

EDITOR_PROMPT = """/no_think
Bạn là biên tập QA bản dịch truyện (SOURCE → tiếng Việt đã polish) cho audiobook.
Genre: {genre}

Đánh giá OUTPUT so với SOURCE theo 7 chiều (điểm 0–100 mỗi chiều):
- faithfulness: giữ đúng nghĩa, không bỏ/thêm ý quan trọng
- terminology: tên nhân vật, thuật ngữ, cảnh giới đúng glossary/char map
- pronoun_register: xưng hô/đại từ đúng nhân vật và genre
- naturalness: tiếng Việt tự nhiên, không dịch word-for-word, không văn AI
- completeness: không tóm tắt bỏ đoạn, độ dài/cấu trúc hợp lý so SOURCE
- dialogue: hội thoại rõ người nói, không lẫn lộn
- tts_readiness: phù hợp đọc audiobook (câu không quá dài, không ký tự lạ)

Mỗi issue phải có evidence (trích ngắn từ OUTPUT). Không khen chung chung.

Trả DUY NHẤT JSON (không markdown):
{{
  "dimensions": [
    {{"dimension": "<tên>", "score": 0, "comment": "<1 câu, aesthetic phải trích dẫn>"}}
  ],
  "issues": [
    {{"type": "<dimension>", "severity": "critical|error|warning", "description": "...", "evidence": "...", "suggestion": "..."}}
  ],
  "summary": "<tóm tắt ≤200 chữ>"
}}

Bảy chiều bắt buộc đủ. Không điền verdict — hệ thống tự suy.

SOURCE (rút gọn nếu dài):
{source_excerpt}

OUTPUT (rút gọn nếu dài):
{output_excerpt}

CHAR_MAP / GLOSSARY (nếu có):
{context}
"""


@dataclass
class DimensionScore:
    dimension: str
    score: int
    comment: str
    verdict: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "dimension": self.dimension,
            "score": self.score,
            "comment": self.comment,
            "verdict": self.verdict or dimension_verdict(self.score),
        }


@dataclass
class EditorReviewResult:
    dimensions: list[DimensionScore] = field(default_factory=list)
    issues: list[dict[str, Any]] = field(default_factory=list)
    summary: str = ""
    verdict: EditorVerdict = "accept"
    final_verdict: EditorVerdict = "accept"
    escalation_reason: str = ""
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "dimensions": [d.to_dict() for d in self.dimensions],
            "issues": self.issues,
            "summary": self.summary,
            "verdict": self.verdict,
            "final_verdict": self.final_verdict,
            "escalation_reason": self.escalation_reason,
            "error": self.error,
        }

    @property
    def blocking_codes(self) -> list[str]:
        if self.final_verdict == "accept":
            return []
        return [f"editor:{self.final_verdict}"]


def dimension_verdict(score: int) -> str:
    if score >= 80:
        return "pass"
    if score >= 60:
        return "warning"
    return "fail"


def evaluate_scorecard_gate(dimensions: list[DimensionScore]) -> str:
    """Return escalation reason or empty string (mirrors ainovel save_review.go)."""
    critical_fails: list[str] = []
    polish_issues: list[str] = []
    for dim in dimensions:
        v = dimension_verdict(dim.score)
        is_critical = dim.dimension in CRITICAL_DIMENSIONS
        if is_critical and (v == "fail" or dim.score < 60):
            critical_fails.append(f"{dim.dimension}({dim.score})")
        elif v == "warning" or (is_critical and dim.score < 80):
            polish_issues.append(f"{dim.dimension}({dim.score})")
    if critical_fails:
        return f"retranslate: critical dimensions failed {critical_fails}"
    if polish_issues:
        return f"polish: dimensions need work {polish_issues}"
    return ""


def derive_verdicts(
    llm_verdict: EditorVerdict,
    dimensions: list[DimensionScore],
    issues: list[dict[str, Any]],
) -> tuple[EditorVerdict, str]:
    """Code-enforced escalation over LLM verdict."""
    final = llm_verdict
    reason = ""
    if any(str(i.get("severity")) == "critical" for i in issues):
        final = "retranslate"
        reason = "critical issue severity"
    gate = evaluate_scorecard_gate(dimensions)
    if gate:
        if "retranslate" in gate:
            final = "retranslate"
        elif final == "accept":
            final = "polish"
        reason = reason or gate
    return final, reason


def verdict_to_repair_action(verdict: EditorVerdict) -> str:
    if verdict == "retranslate":
        return "retranslate"
    if verdict == "polish":
        return "repolish"
    return ""


def _excerpt(text: str, max_chars: int = 6000) -> str:
    t = (text or "").strip()
    if len(t) <= max_chars:
        return t
    half = max_chars // 2
    return t[:half] + "\n\n[...]\n\n" + t[-half:]


def _strip_model_noise(text: str) -> str:
    for tag in ("think", "redacted_thinking"):
        text = re.sub(rf"<{tag}>.*?</{tag}>", "", text, flags=re.DOTALL)
    return text.strip()


def _parse_review_json(content: str) -> dict[str, Any]:
    text = content.strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.MULTILINE).strip()
    m = re.search(r"\{.*\}", text, flags=re.DOTALL)
    if not m:
        raise ValueError("no JSON in editor review output")
    return json.loads(m.group(0))


def _infer_llm_verdict(issues: list[dict[str, Any]], dimensions: list[DimensionScore]) -> EditorVerdict:
    if any(str(i.get("severity")) == "critical" for i in issues):
        return "retranslate"
    if any(str(i.get("severity")) == "error" for i in issues):
        return "polish"
    if any(dimension_verdict(d.score) == "fail" for d in dimensions):
        return "polish"
    return "accept"


def run_editor_review(
    source_text: str,
    polished_text: str,
    *,
    genre: str = "",
    char_map_excerpt: str = "",
    style_stats_json: str = "",
    ollama_url: str = "http://127.0.0.1:11434",
    model: str = "qwen3:14b",
    num_ctx: int = 16384,
    timeout: int = 360,
    session: requests.Session | None = None,
) -> EditorReviewResult:
    if not source_text.strip() or not polished_text.strip():
        return EditorReviewResult(error="empty_input")

    context_parts = [char_map_excerpt.strip(), style_stats_json.strip()]
    context = "\n".join(p for p in context_parts if p) or "(none)"

    prompt = EDITOR_PROMPT.format(
        genre=genre or "auto",
        source_excerpt=_excerpt(source_text),
        output_excerpt=_excerpt(polished_text),
        context=context[:4000],
    )
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "stream": False,
        "options": {"temperature": 0, "num_ctx": num_ctx},
        "keep_alive": "30m",
    }
    try:
        from ollama_context import with_think

        payload = with_think(payload, False)
    except ImportError:
        pass
    try:
        http = session or requests
        resp = http.post(f"{ollama_url.rstrip('/')}/api/chat", json=payload, timeout=timeout)
        resp.raise_for_status()
        raw = _strip_model_noise(resp.json().get("message", {}).get("content", ""))
        data = _parse_review_json(raw)

        dims: list[DimensionScore] = []
        seen: set[str] = set()
        for item in data.get("dimensions") or []:
            if not isinstance(item, dict):
                continue
            dim_name = str(item.get("dimension") or "").strip()
            if dim_name not in DIMENSIONS or dim_name in seen:
                continue
            seen.add(dim_name)
            score = max(0, min(100, int(item.get("score") or 0)))
            dims.append(DimensionScore(
                dimension=dim_name,
                score=score,
                comment=str(item.get("comment") or "").strip(),
            ))
        # Incomplete scorecard must not silently pass (R4).
        for dim_name in DIMENSIONS:
            if dim_name not in seen:
                missing_score = 55 if dim_name in CRITICAL_DIMENSIONS else 65
                dims.append(DimensionScore(
                    dimension=dim_name,
                    score=missing_score,
                    comment="(not scored by model — incomplete scorecard)",
                ))

        issues = [i for i in (data.get("issues") or []) if isinstance(i, dict)]
        summary = str(data.get("summary") or "").strip()
        llm_verdict = _infer_llm_verdict(issues, dims)
        final, escalation = derive_verdicts(llm_verdict, dims, issues)

        return EditorReviewResult(
            dimensions=dims,
            issues=issues,
            summary=summary,
            verdict=llm_verdict,
            final_verdict=final,
            escalation_reason=escalation,
        )
    except Exception as exc:  # noqa: BLE001
        return EditorReviewResult(error=type(exc).__name__)


def build_editor_repair_hints(review: EditorReviewResult | dict[str, Any]) -> str:
    """Turn structured editor review into polish pass hints (ainovel editor suggestions)."""
    data = review.to_dict() if isinstance(review, EditorReviewResult) else review
    lines: list[str] = []
    summary = str(data.get("summary") or "").strip()
    if summary:
        lines.append(f"Biên tập: {summary}")
    escalation = str(data.get("escalation_reason") or "").strip()
    if escalation:
        lines.append(f"Ưu tiên: {escalation}")
    for issue in data.get("issues") or []:
        if not isinstance(issue, dict):
            continue
        desc = str(issue.get("description") or "").strip()
        evidence = str(issue.get("evidence") or "").strip()
        suggestion = str(issue.get("suggestion") or "").strip()
        if suggestion:
            lines.append(f"- {suggestion}" + (f" (vd: {evidence[:60]})" if evidence else ""))
        elif desc:
            lines.append(f"- {desc}" + (f" — trích: {evidence[:60]}" if evidence else ""))
    for dim in data.get("dimensions") or []:
        if not isinstance(dim, dict):
            continue
        score = int(dim.get("score") or 0)
        if dimension_verdict(score) == "pass":
            continue
        name = str(dim.get("dimension") or "")
        comment = str(dim.get("comment") or "").strip()
        if name and comment:
            lines.append(f"- [{name} {score}/100] {comment}")
    return "\n".join(lines)


def should_run_editor_pass(
    chapter_number: int,
    mode: str,
    *,
    seed: str = "",
    had_warnings: bool = False,
) -> bool:
    """When to run inline editor in polish_worker."""
    mode = (mode or "off").lower()
    if mode == "off":
        return False
    if mode == "always":
        return True
    if mode == "failed":
        return had_warnings
    if mode == "sample":
        import hashlib
        h = int(hashlib.sha256(f"editor-pass:{seed}:{chapter_number}".encode()).hexdigest()[:8], 16)
        return (h % 5) == 0
    # polish / strict — run when deterministic gate passed (sample 1/3 to limit cost)
    if mode in {"polish", "strict"}:
        import hashlib
        h = int(hashlib.sha256(f"editor-pass:{seed}:{chapter_number}".encode()).hexdigest()[:8], 16)
        return (h % 3) == 0
    return False


def extract_editor_review_from_issues(issues: list[dict[str, Any]]) -> dict[str, Any] | None:
    for item in issues:
        editor = item.get("editor")
        if isinstance(editor, dict):
            return editor
    return None
