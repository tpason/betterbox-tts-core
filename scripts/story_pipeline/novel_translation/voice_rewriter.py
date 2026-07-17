"""Chapter-level voice rewrite — unconstrained prose paraphrase after novel polish.

Env: NOVEL_VOICE_REWRITE=1 enables in translate_chapter() assembly path.
Also used by soft_edit edit_mode=voice_rewrite remediation.
"""
from __future__ import annotations

import logging
import os
import re
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

_CALQUE_PATH = (
    Path(__file__).resolve().parents[3]
    / "story_data"
    / "seed_glossaries"
    / "en_vi_calque_corpus.json"
)

_SYSTEM_VOICE_REWRITE = """\
/no_think

Bạn là biên tập LN Việt — VIẾT LẠI giọng văn khi đọc (mềm, tự nhiên, không dịch máy).
Đây là pass paraphrase: được phép đổi cấu trúc câu, thành ngữ, nhịp — KHÔNG được đổi nghĩa/sự kiện.

Bắt buộc giữ nguyên:
- Tên riêng, thuật ngữ tu luyện Hán Việt (Luyện Khí/Tinh, Trúc Cơ, Kim Đan…)
- Các token dạng __ENT_...__ nếu có (không sửa)
- Thứ tự sự kiện lớn; không tóm tắt; không xóa đoạn

Giọng văn khi đọc:
- Viết lại calque EN → tiếng Việt đời/LN (Đang yên đang lành; ra nông nỗi này; giật mình…)
- Thoại thù địch/sỉ vả: mày/tao/thằng khi đúng vai (Jeon, côn đồ) — không ép cậu/anh trong cảnh chửi
- Bạn/hyung/mentor: cậu/anh/em/tôi
- Nội tâm/độc thoại: ‘…’ hoặc không ngoặc — không để nhầm thoại "…"
- Câu ngắn–dài xen kẽ; cắt phụ ngữ EN dài
- Tránh: Đúng vậy (dùng Ừ/Đúng/Phải), lái xe đúng cách, quan hệ nội bộ, không phải là điều/việc, một cách + tính từ

Chỉ trả về toàn bộ văn bản đã viết lại (cùng độ dài tương đương ±15%), không ghi chú.
Genre: {genre_note}
"""


def voice_rewrite_enabled() -> bool:
    raw = os.environ.get("NOVEL_VOICE_REWRITE", "").strip().lower()
    return raw in {"1", "true", "yes", "on"}


def translate_voice_draft_enabled() -> bool:
    raw = os.environ.get("NOVEL_TRANSLATE_MODE", "").strip().lower()
    return raw in {"voice_draft", "voice", "idiom_first"}


def _load_calque_hints() -> str:
    if not _CALQUE_PATH.is_file():
        return ""
    try:
        import json

        data = json.loads(_CALQUE_PATH.read_text(encoding="utf-8"))
        lines: list[str] = []
        for row in (data.get("patterns") or [])[:12]:
            bad = str(row.get("bad_vi") or "").strip()
            good = str(row.get("good_vi") or "").strip()
            if bad and good:
                lines.append(f"- Tránh «{bad}» → «{good}»")
        if not lines:
            return ""
        return "Calque (ưu tiên sửa):\n" + "\n".join(lines)
    except Exception:
        return ""


def _split_chunks(text: str, max_chars: int = 1600) -> list[str]:
    text = (text or "").strip()
    if not text:
        return []
    if len(text) <= max_chars:
        return [text]
    paras = re.split(r"\n{2,}", text)
    chunks: list[str] = []
    buf: list[str] = []
    size = 0
    for para in paras:
        p = para.strip()
        if not p:
            continue
        plen = len(p) + 2
        if size + plen > max_chars and buf:
            chunks.append("\n\n".join(buf))
            buf = [p]
            size = plen
        else:
            buf.append(p)
            size += plen
    if buf:
        chunks.append("\n\n".join(buf))
    return chunks


def _genre_note(genre: str) -> str:
    if "korean_cultivation" in (genre or ""):
        return (
            "Korean cultivation LN — Hán Việt thuật ngữ + văn kể hiện đại mềm; "
            "ART Luyện Khí hệ Tinh"
        )
    if genre == "western_fantasy":
        return "Western/Korean LN — không hắn/nàng/lão cổ phong"
    return genre or "giữ phong cách truyện"


def _call_rewrite(
    text: str,
    *,
    genre: str,
    voice_block: str,
    soft_rules: str,
    ollama_url: str,
    model: str,
    timeout: int,
    num_ctx: int,
    temperature: float,
    keep_alive: str,
) -> str:
    import requests

    try:
        from ollama_context import with_think
    except ImportError:
        with_think = lambda p, _: p  # type: ignore

    system = _SYSTEM_VOICE_REWRITE.format(genre_note=_genre_note(genre))
    user_parts = []
    if voice_block:
        user_parts.append(voice_block)
    if soft_rules:
        user_parts.append(soft_rules)
    calque = _load_calque_hints()
    if calque:
        user_parts.append(calque)
    user_parts.append("---\n" + text + "\n---")
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": "\n\n".join(user_parts)},
    ]
    payload = with_think(
        {
            "model": model,
            "messages": messages,
            "stream": False,
            "options": {
                "temperature": temperature,
                "top_p": 0.9,
                "repeat_penalty": 1.05,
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
    # Strip accidental markdown fences
    if out.startswith("```"):
        out = re.sub(r"^```\w*\n?", "", out)
        out = re.sub(r"\n?```\s*$", "", out).strip()
    return out


def rewrite_chapter_text(
    text: str,
    *,
    genre: str = "",
    entities: list[Any] | None = None,
    ollama_url: str = "http://127.0.0.1:11434",
    model: str = "qwen3:14b",
    timeout: int = 600,
    num_ctx: int = 16384,
    temperature: float = 0.28,
    keep_alive: str = "10m",
    max_chars_per_chunk: int = 1600,
    author_voice_block: str = "",
    max_edit_ratio: float | None = None,
) -> tuple[str, list[str]]:
    """Rewrite full chapter for reading voice. Returns (text, warnings)."""
    warnings: list[str] = []
    src = (text or "").strip()
    if not src:
        return text, warnings

    if max_edit_ratio is None:
        try:
            max_edit_ratio = float(os.environ.get("VOICE_REWRITE_MAX_EDIT_RATIO", "0.42") or "0.42")
        except ValueError:
            max_edit_ratio = 0.42
    max_edit_ratio = max(0.15, min(0.75, float(max_edit_ratio)))

    work = src
    session = None
    if entities:
        try:
            from scripts.story_pipeline.entity_placeholders import (
                apply_placeholders,
                restore_placeholders,
                save_blocking_placeholder_issues,
            )
        except ImportError:
            from entity_placeholders import (  # type: ignore
                apply_placeholders,
                restore_placeholders,
                save_blocking_placeholder_issues,
            )
        work, session = apply_placeholders(src, entities, mode="polish")
        if session.active:
            log.info("[VOICE_REWRITE] entity mask ids=%s", sorted(session.counts_in))

    try:
        from soft_voice import soft_prompt_rules_block

        soft_rules = soft_prompt_rules_block(genre)
    except Exception:
        soft_rules = ""

    voice_block = (author_voice_block or "").strip()
    if not voice_block:
        try:
            from author_voice import author_voice_prompt_block

            voice_block = author_voice_prompt_block("") or ""
        except Exception:
            voice_block = ""

    parts_out: list[str] = []
    for idx, chunk in enumerate(_split_chunks(work, max_chars_per_chunk), start=1):
        try:
            rewritten = _call_rewrite(
                chunk,
                genre=genre,
                voice_block=voice_block,
                soft_rules=soft_rules,
                ollama_url=ollama_url,
                model=model,
                timeout=timeout,
                num_ctx=num_ctx,
                temperature=temperature,
                keep_alive=keep_alive,
            )
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"voice_rewrite_chunk_{idx}_failed:{exc}")
            log.warning("[VOICE_REWRITE] chunk %d failed: %s", idx, exc)
            parts_out.append(chunk)
            continue
        if not rewritten or len(rewritten) < len(chunk) * 0.55:
            warnings.append(f"voice_rewrite_chunk_{idx}_short")
            parts_out.append(chunk)
            continue
        from difflib import SequenceMatcher

        ratio = 1.0 - SequenceMatcher(None, chunk, rewritten).ratio()
        # Soft ceiling: accept up to +0.08 over max (pilot ch1 skipped calque-heavy chunks at 0.25).
        soft_ceiling = max_edit_ratio + 0.08
        if ratio > soft_ceiling:
            warnings.append(f"voice_rewrite_chunk_{idx}_over_ratio:{ratio:.3f}")
            parts_out.append(chunk)
            continue
        if ratio > max_edit_ratio:
            warnings.append(f"voice_rewrite_chunk_{idx}_soft_accept:{ratio:.3f}")
        parts_out.append(rewritten)

    out = "\n\n".join(parts_out)

    if session is not None and session.active:
        rep = restore_placeholders(out, session)
        if not rep.ok:
            warnings.extend(rep.issues)
            log.warning("[VOICE_REWRITE] entity restore failed: %s", rep.issues)
            return src, warnings
        out = rep.text
        for issue in save_blocking_placeholder_issues(out):
            if issue not in warnings:
                warnings.append(issue)
        if any("entity_placeholder_residual" in w for w in warnings):
            return src, warnings

    try:
        from soft_voice import apply_post_polish_deterministic_fixes

        out, _corr = apply_post_polish_deterministic_fixes(out, genre=genre)
    except Exception:
        pass
    log.info(
        "[VOICE_REWRITE] chunks=%d warnings=%d chars %d→%d",
        len(parts_out), len(warnings), len(src), len(out),
    )
    return out, warnings
