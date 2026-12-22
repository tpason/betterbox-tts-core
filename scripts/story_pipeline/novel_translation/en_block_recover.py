"""Recover leftover English spans that trip large_en_block after polish.

ponytail: one targeted LLM translate of detected EN spans — not a full chapter rewrite.
Upgrade: smarter span boundary / glossary-aware if false positives rise.
"""
from __future__ import annotations

import logging
import os
import re
from typing import Any

log = logging.getLogger(__name__)

# Mirror check_translation_quality thresholds (keep local to avoid import cycles).
_EN_BLOCK_RE = re.compile(r"[A-Za-z][A-Za-z ,\.'\-]{79,}")
_EN_BLOCK_RE_LOOSE = re.compile(r"[A-Za-z][A-Za-z ,\.'\-]{199,}")

_MAX_BLOCKS = 6
_MIN_VI_RATIO = 0.35
_MAX_VI_RATIO = 2.8
_ROSTER_MAX_LATIN_RUN = 100  # break EN regex runs (loose gate = 200)
_ROSTER_MIN_PARTS = 5

# Korean LN romanized names: Nok-hyeon, Baegi-tae; optional "Pall-yuk anh em"
_HYPHENATED_ROMANIZED_NAME_RE = re.compile(r"^[A-Z][a-z]*(?:-[a-z]+)+$")
_ANH_EM_NAME_RE = re.compile(r"^[\w\-]+\s+anh em$", re.IGNORECASE)

# Common English list words that must not trigger roster rewrite
_ROSTER_STOPWORDS = frozenset({
    "strength", "agility", "intelligence", "wisdom", "dexterity", "vitality",
    "cooking", "farming", "mining", "smithing", "alchemy", "enchanting",
    "the", "and", "with", "from", "that", "this", "level", "skill", "skills",
})


def _looks_like_name_part(part: str) -> bool:
    p = (part or "").strip()
    if not p or p.lower() in _ROSTER_STOPWORDS:
        return False
    if _HYPHENATED_ROMANIZED_NAME_RE.match(p):
        return True
    return bool(_ANH_EM_NAME_RE.match(p))


def looks_like_name_roster(block: str) -> bool:
    """Comma-separated Korean romanized name list (disciple roll-call leak)."""
    parts = [p.strip() for p in (block or "").split(",") if p.strip()]
    if len(parts) < _ROSTER_MIN_PARTS:
        return False
    name_like = sum(1 for p in parts if _looks_like_name_part(p))
    # Require strong majority of hyphenated romanized names (not generic EN lists).
    return name_like >= max(_ROSTER_MIN_PARTS, int(0.85 * len(parts)))


def rewrite_name_roster_span(block: str, *, max_latin_run: int = _ROSTER_MAX_LATIN_RUN) -> str:
    """Insert VI framing + em-dash breaks so large_en_block regex no longer matches."""
    parts = [p.strip() for p in (block or "").split(",") if p.strip()]
    chunks: list[str] = []
    cur: list[str] = []
    clen = 0
    for part in parts:
        add = len(part) + (2 if cur else 0)
        if cur and clen + add > max_latin_run:
            chunks.append(", ".join(cur))
            cur = [part]
            clen = len(part)
        else:
            cur.append(part)
            clen += add
    if cur:
        chunks.append(", ".join(cur))
    body = " — ".join(chunks)
    return f"Trong số họ có: {body}."


def en_block_recover_enabled() -> bool:
    raw = os.environ.get("NOVEL_EN_BLOCK_RECOVER", "1").strip().lower()
    return raw not in ("0", "false", "no", "off")


def _block_re(source_language: str) -> re.Pattern[str]:
    src = (source_language or "").strip().lower()
    if src in {"en", "english"}:
        return _EN_BLOCK_RE_LOOSE
    return _EN_BLOCK_RE


def find_large_en_blocks(text: str, source_language: str = "en") -> list[str]:
    """Return distinct leftover English spans (same regex as quality gate).

    For EN→VI also includes quoted dialogue residue (``large_en_block:dialogue``),
    which is often <200 chars and missed by the loose paragraph regex — Soldier ch44.
    """
    if not (text or "").strip():
        return []
    found = list(_block_re(source_language).findall(text))
    src = (source_language or "").strip().lower()
    if src in {"en", "english"}:
        try:
            from check_translation_quality import find_en_dialogue_residue

            found.extend(find_en_dialogue_residue(text))
        except Exception:  # noqa: BLE001
            pass
    # Preserve order, drop exact dupes
    seen: set[str] = set()
    out: list[str] = []
    for block in found:
        key = block.strip()
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(block)
    return out


def _blocking_has_large_en(blocking: list[str] | None) -> bool:
    for item in blocking or []:
        if str(item or "").split(":", 1)[0].strip().lower() == "large_en_block":
            return True
    return False


def _accept_vi(en_span: str, vi: str) -> tuple[bool, str]:
    a = (en_span or "").strip()
    b = (vi or "").strip()
    if not b:
        return False, "empty"
    if b == a:
        return False, "unchanged"
    # Still mostly Latin letters → failed translate
    letters = re.findall(r"[A-Za-z]", b)
    if len(letters) / max(len(b), 1) > 0.55 and len(b) > 80:
        return False, "still_english"
    ratio = len(b) / max(len(a), 1)
    if ratio < _MIN_VI_RATIO or ratio > _MAX_VI_RATIO:
        return False, f"length_ratio:{ratio:.3f}"
    return True, ""


def _call_translate_span(
    en_span: str,
    *,
    genre: str,
    ollama_url: str,
    model: str,
    timeout: int,
    num_ctx: int,
    keep_alive: str,
) -> str:
    import requests

    try:
        from ollama_context import with_think
    except ImportError:
        with_think = lambda p, _: p  # type: ignore

    genre_note = genre or "light novel"
    roster = looks_like_name_roster(en_span)
    if roster:
        system = (
            "Bạn là dịch giả EN→VI cho truyện tu tiên/LN Hàn Quốc. "
            "Đoạn sau là danh sách tên người (romanized). "
            "Viết lại thành câu tiếng Việt tự nhiên; GIỮ nguyên cách viết tên; "
            "thêm khung ngữ cảnh (ví dụ: các môn đồ gồm ...); "
            "dùng dấu — để ngắt nhóm tên; không để một dòng Latin dài liên tục. "
            "Chỉ trả về bản tiếng Việt — không giải thích."
        )
    else:
        system = (
            "Bạn là dịch giả EN→VI cho truyện tu tiên/LN. "
            "Dịch đoạn tiếng Anh sang tiếng Việt đầy đủ, tự nhiên, giữ nghĩa và thuật ngữ Hán Việt đã quen. "
            "Chỉ trả về bản dịch tiếng Việt — không giải thích, không markdown."
        )
    user = (
        f"GENRE: {genre_note}\n"
        "Dịch đoạn sau sang tiếng Việt:\n\n"
        f"{en_span}"
    )
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]
    # think=False: qwen may put output in message.thinking and leave content empty.
    payload = with_think(
        {
            "model": model,
            "messages": messages,
            "stream": False,
            "options": {
                "temperature": 0.2,
                "top_p": 0.9,
                "num_ctx": num_ctx,
            },
            "keep_alive": keep_alive,
        },
        False,
    )
    resp = requests.post(
        f"{ollama_url.rstrip('/')}/api/chat",
        json=payload,
        timeout=timeout,
    )
    resp.raise_for_status()
    out = str(resp.json().get("message", {}).get("content", "") or "").strip()
    if out.startswith("```"):
        out = re.sub(r"^```\w*\n?", "", out)
        out = re.sub(r"\n?```\s*$", "", out).strip()
    return out


def recover_large_en_blocks(
    text: str,
    *,
    source_language: str = "en",
    genre: str = "",
    ollama_url: str = "http://127.0.0.1:11434",
    model: str = "qwen3:14b",
    timeout: int = 300,
    num_ctx: int = 8192,
    keep_alive: str = "10m",
    max_blocks: int = _MAX_BLOCKS,
) -> tuple[str, list[str], int]:
    """Translate leftover EN spans in place. Returns (text, warnings, n_fixed)."""
    warnings: list[str] = []
    if not en_block_recover_enabled():
        return text, ["en_block_recover_disabled"], 0
    blocks = find_large_en_blocks(text, source_language)
    if not blocks:
        return text, warnings, 0

    work = text
    n_fixed = 0
    for idx, block in enumerate(blocks[: max(1, max_blocks)], start=1):
        if block not in work:
            continue
        if looks_like_name_roster(block):
            rewritten = rewrite_name_roster_span(block)
            if not find_large_en_blocks(rewritten, source_language):
                work = work.replace(block, rewritten, 1)
                n_fixed += 1
                log.info(
                    "[EN_RECOVER] block%d name_roster deterministic (%d→%d chars)",
                    idx,
                    len(block),
                    len(rewritten),
                )
                continue
        try:
            vi = _call_translate_span(
                block,
                genre=genre,
                ollama_url=ollama_url,
                model=model,
                timeout=timeout,
                num_ctx=num_ctx,
                keep_alive=keep_alive,
            )
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"en_block{idx}:failed:{exc}")
            log.warning("[EN_RECOVER] block%d failed: %s", idx, exc)
            continue
        ok, reason = _accept_vi(block, vi)
        if not ok:
            warnings.append(f"en_block{idx}:reject:{reason}")
            preview = block[:80].replace("\n", " ")
            log.warning("[EN_RECOVER] block%d reject=%s preview=%r", idx, reason, preview)
            continue
        work = work.replace(block, vi, 1)
        n_fixed += 1
        log.info("[EN_RECOVER] block%d replaced (%d→%d chars)", idx, len(block), len(vi))

    leftover = find_large_en_blocks(work, source_language)
    if leftover:
        warnings.append(f"en_block_leftover:{len(leftover)}")
    return work, warnings, n_fixed


def should_recover_en_blocks(blocking: list[str] | None) -> bool:
    return en_block_recover_enabled() and _blocking_has_large_en(blocking)
