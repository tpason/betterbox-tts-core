"""Translate-and-Revise (TAR) chunk pass — after polish.

1. Scan constraints (deterministic)
2. Apply safe deterministic fixes
3. LLM revise only remaining fixable constraints (max N iterations)

Reference: Huang et al. 2024 Translate-and-Revise for constrained translation.
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any

from .constraints import ConstraintFailure, ConstraintScanResult, scan_chunk_constraints
from .context import StoryContext
from .llm_json import extract_json_object
from .segmenter import Chunk, segments_to_source_block

log = logging.getLogger(__name__)

_CJK_RE = re.compile(r"[一-鿿぀-ヿ가-힯]")

_CJK_PAREN_RE = re.compile(
    r"\s*[\(（][^\n()（）]{0,80}[\u3400-\u9fff\u3040-\u30ff\uac00-\ud7af][^\n()（）]{0,80}[\)）]"
)


@dataclass
class TarReviseResult:
    lines: list[dict]
    deterministic_fixes: int = 0
    llm_iterations: int = 0
    remaining_failures: list[ConstraintFailure] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _case_aware_replace(text: str, wrong: str, right: str) -> tuple[str, bool]:
    if not wrong or not right or wrong not in text:
        # case-insensitive fallback
        pat = re.compile(re.escape(wrong), re.IGNORECASE)
        m = pat.search(text)
        if not m:
            return text, False
        w = m.group(0)
        if w.isupper():
            rep = right.upper()
        elif w[0].isupper():
            rep = right[0].upper() + right[1:] if len(right) > 1 else right.upper()
        else:
            rep = right.lower()
        return pat.sub(rep, text, count=1), True
    return text.replace(wrong, right, 1), True


def _strip_cjk_in_line(text: str) -> tuple[str, int]:
    """Remove all CJK/Hangul from one line (TAR targeted fix only — not chapter pre-gate)."""
    if not text:
        return text, 0
    n = len(_CJK_RE.findall(text))
    if not n:
        return text, 0
    return _CJK_RE.sub(" ", text).replace("  ", " ").strip(), n


def strip_cjk_parentheticals(text: str) -> tuple[str, int]:
    """Remove source-script parentheticals like `Đoạn Sơn Kiếm Pháp (斷岳劍法)`."""
    if not text:
        return text, 0
    return _CJK_PAREN_RE.subn("", text)


def apply_deterministic_fixes(
    lines: list[dict],
    failures: list[ConstraintFailure],
) -> tuple[list[dict], int]:
    """Apply wrong→right fixes on lines. Returns (lines, fix_count)."""
    fixes = 0

    for fail in failures:
        if fail.kind != "cjk":
            continue
        for item in lines:
            lid = item.get("line_id") or ""
            if fail.line_id and lid != fail.line_id:
                continue
            text = item.get("text_vi") or ""
            new_text, n = _strip_cjk_in_line(text)
            if n:
                item["text_vi"] = new_text
                fixes += n

    # Longest wrong first — avoid partial replacement collisions
    ordered = sorted(
        [f for f in failures if f.fix_mode == "deterministic" and f.expected],
        key=lambda f: len(f.current or ""),
        reverse=True,
    )

    for fail in ordered:
        if fail.kind == "cjk":
            continue
        wrong = (fail.current or "").strip()
        right = (fail.expected or "").strip()
        if not wrong or not right:
            continue

        if fail.line_id:
            for item in lines:
                if item.get("line_id") != fail.line_id:
                    continue
                text = item.get("text_vi") or ""
                new_text, ok = _case_aware_replace(text, wrong, right)
                if ok:
                    item["text_vi"] = new_text
                    fixes += 1
                    break
        else:
            for item in lines:
                text = item.get("text_vi") or ""
                if wrong.lower() not in text.lower():
                    continue
                new_text, ok = _case_aware_replace(text, wrong, right)
                if ok:
                    item["text_vi"] = new_text
                    fixes += 1
                    break

    # Golden: per-line first (multi-word fixes must not depend on word-count redistribute).
    try:
        from golden_term_checklist import apply_golden_auto_fixes

        for item in lines:
            text = item.get("text_vi") or ""
            if not text.strip():
                continue
            fixed, n_golden = apply_golden_auto_fixes(text)
            if n_golden and fixed != text:
                item["text_vi"] = fixed
                fixes += n_golden
    except Exception:
        pass

    return lines, fixes


def _redistribute_text_to_lines(lines: list[dict], before: str, after: str) -> None:
    """Best-effort legacy helper (unused by golden path; kept for callers/tests)."""
    if before == after or not lines:
        return
    # Find first differing word span
    b_words = before.split()
    a_words = after.split()
    if len(b_words) != len(a_words):
        return
    for item in lines:
        text = item.get("text_vi") or ""
        for i, (bw, aw) in enumerate(zip(b_words, a_words)):
            if bw != aw and bw in text:
                item["text_vi"] = text.replace(bw, aw, 1)
                return


_SYSTEM_TAR = """\
/no_think

You are a Vietnamese fiction translation reviser. Fix ONLY the listed CONSTRAINT_VIOLATIONS.

Rules:
1. Change only text needed to satisfy each constraint — do not rewrite unaffected lines.
2. Preserve line_id → text_vi structure exactly.
3. Do not change meaning, events, or speaker relationships beyond the constraint fix.
4. Keep protected glossary and pronoun decisions from CONSTRAINT_VIOLATIONS.

Return strict JSON:
{
  "lines": [{"line_id": "...", "text_vi": "..."}],
  "notes": []
}
"""


def _build_tar_prompt(
    chunk: Chunk,
    lines: list[dict],
    failures: list[ConstraintFailure],
    ctx: StoryContext,
) -> list[dict[str, str]]:
    constraint_lines = [
        f"- [{f.kind}] line={f.line_id or '*'}: "
        f"found {f.current!r} → need {f.expected!r} — {f.reason}"
        for f in failures
        if f.fix_mode == "llm" or (f.expected and f.kind in ("glossary", "term_alignment"))
    ]
    if not constraint_lines:
        constraint_lines = [
            f"- [{f.kind}] line={f.line_id or '*'}: {f.reason}"
            for f in failures
        ]

    user = "\n".join([
        f"GENRE: {ctx.genre}",
        f"SOURCE_CHUNK:\n{segments_to_source_block(chunk.segments)}",
        f"CONSTRAINT_VIOLATIONS:\n" + "\n".join(constraint_lines),
        f"TRANSLATION_LINES:\n{json.dumps(lines, ensure_ascii=False, indent=2)}",
    ])
    return [
        {"role": "system", "content": _SYSTEM_TAR},
        {"role": "user", "content": user},
    ]


def run_tar_llm_revise(
    chunk: Chunk,
    lines: list[dict],
    failures: list[ConstraintFailure],
    ctx: StoryContext,
    *,
    ollama_url: str,
    model: str,
    timeout: int = 180,
    num_ctx: int = 16384,
    keep_alive: str = "10m",
) -> tuple[list[dict], list[str]]:
    import requests

    warnings: list[str] = []
    messages = _build_tar_prompt(chunk, lines, failures, ctx)
    payload = {
        "model": model,
        "messages": messages,
        "stream": False,
        "options": {"temperature": 0.1, "top_p": 0.85, "num_ctx": num_ctx},
        "keep_alive": keep_alive,
    }
    try:
        from ollama_context import with_think

        payload = with_think(payload, False)
    except ImportError:
        pass
    try:
        resp = requests.post(
            f"{ollama_url.rstrip('/')}/api/chat",
            json=payload,
            timeout=timeout,
        )
        resp.raise_for_status()
        raw = resp.json().get("message", {}).get("content", "")
        data = extract_json_object(raw)
        revised = data.get("lines") or []
        if not revised:
            warnings.append("tar_llm: empty lines in response")
            return lines, warnings
        # Preserve line_ids — merge by id
        before_map = {item["line_id"]: item for item in lines if item.get("line_id")}
        out: list[dict] = []
        for item in revised:
            lid = item.get("line_id") or ""
            if not lid:
                continue
            out.append({
                "line_id": lid,
                "text_vi": item.get("text_vi") or before_map.get(lid, {}).get("text_vi", ""),
            })
        if len(out) < len(lines):
            seen = {x["line_id"] for x in out}
            for item in lines:
                if item.get("line_id") not in seen:
                    out.append(dict(item))
        return out, warnings
    except Exception as exc:
        warnings.append(f"tar_llm error: {exc}")
        return lines, warnings


def run_tar_revise_chunk(
    chunk: Chunk,
    lines: list[dict],
    *,
    ctx: StoryContext,
    resolution: dict[str, Any],
    genre: str = "",
    ollama_url: str = "",
    model: str = "qwen3:14b",
    timeout: int = 180,
    num_ctx: int = 16384,
    keep_alive: str = "10m",
    max_iterations: int = 2,
    enable_llm: bool = True,
) -> TarReviseResult:
    """Full TAR pass on one chunk's polished lines."""
    result = TarReviseResult(lines=[dict(x) for x in lines])
    warnings: list[str] = []

    if not result.lines:
        return result

    for iteration in range(max(1, max_iterations)):
        scan = scan_chunk_constraints(
            chunk,
            result.lines,
            ctx=ctx,
            resolution=resolution,
            genre=genre,
        )
        eligible = scan.tar_eligible
        if not eligible:
            result.remaining_failures = []
            break

        det_fixable = [f for f in eligible if f.fix_mode == "deterministic"]
        result.lines, n_det = apply_deterministic_fixes(result.lines, det_fixable)
        result.deterministic_fixes += n_det

        scan = scan_chunk_constraints(
            chunk,
            result.lines,
            ctx=ctx,
            resolution=resolution,
            genre=genre,
        )
        remaining = scan.tar_eligible
        if not remaining:
            result.remaining_failures = []
            break

        llm_needed = [f for f in remaining if f.fix_mode == "llm" or f.kind in ("glossary", "term_alignment")]
        if not llm_needed or not enable_llm or not ollama_url:
            result.remaining_failures = remaining
            break

        result.lines, llm_warn = run_tar_llm_revise(
            chunk,
            result.lines,
            llm_needed,
            ctx,
            ollama_url=ollama_url,
            model=model,
            timeout=timeout,
            num_ctx=num_ctx,
            keep_alive=keep_alive,
        )
        warnings.extend(llm_warn)
        result.llm_iterations += 1

        if iteration + 1 >= max_iterations:
            scan = scan_chunk_constraints(
                chunk,
                result.lines,
                ctx=ctx,
                resolution=resolution,
                genre=genre,
            )
            result.remaining_failures = scan.tar_eligible

    result.warnings = warnings
    if result.deterministic_fixes or result.llm_iterations:
        log.info(
            "[TAR] chunk=%s det_fix=%d llm_iter=%d remaining=%d",
            chunk.chunk_id,
            result.deterministic_fixes,
            result.llm_iterations,
            len(result.remaining_failures),
        )
    return result
