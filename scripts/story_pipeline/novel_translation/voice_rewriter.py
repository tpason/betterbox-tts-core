"""Source-anchored voice rewrite — soft VI paraphrase after novel polish.

Env: NOVEL_VOICE_REWRITE=1 enables in translate_chapter() assembly path.
Also used by soft_edit edit_mode=voice_rewrite remediation.

MLVP v1 contract: rewrite per (source_en, vi_draft) pair — never inject the
whole EN chapter into every VI slice.
"""
from __future__ import annotations

import logging
import os
import re
from pathlib import Path
from typing import Any, Sequence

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
- Bám SOURCE (EN) làm meaning lock — DRAFT (VI) chỉ để viết lại cho êm tai

Giọng văn khi đọc:
- Viết lại calque EN → tiếng Việt đời/LN (Đang yên đang lành; ra nông nỗi này; giật mình…)
- Thoại thù địch/sỉ vả: mày/tao/thằng khi đúng vai (Jeon, côn đồ) — không ép cậu/anh trong cảnh chửi
- Bạn/hyung/mentor: cậu/anh/em/tôi
- Nội tâm/độc thoại: ‘…’ hoặc không ngoặc — không để nhầm thoại "…"
- Câu ngắn–dài xen kẽ; cắt phụ ngữ EN dài
- Tránh: Đúng vậy (dùng Ừ/Đúng/Phải), lái xe đúng cách, quan hệ nội bộ, không phải là điều/việc, một cách + tính từ, được thực hiện (võ/chiêu)

Chỉ trả về toàn bộ văn bản VI đã viết lại (cùng độ dài tương đương ±15%), không ghi chú.
Genre: {genre_note}
"""


_HOSTILE_VOICE_RE = re.compile(r"^- Thoại thù địch[^\n]*", re.MULTILINE)
_CONSERVATIVE_VOICE_LINE = (
    "- Xưng hô theo QUAN HỆ speaker–addressee đã thiết lập và theo nguồn, KHÔNG theo cảm "
    "xúc cảnh: mày/tao chỉ khi địch thật/sỉ vả thật; giữ cậu/anh/bạn với người quen, đồng "
    "đội, thân thiện ngay cả trong cảnh căng; giữ nguyên ngôi kể — narration ngôi 1 \"tôi\" "
    "không thành \"tao\"; không ép, không cấm/thay đại từ hàng loạt"
)


def _apply_conservative_register(system_prompt: str) -> str:
    """TP P1-Alpha: when POLISH_CONSERVATIVE_REGISTER is on, replace the scene-emotion
    hostile line with the relationship/source-anchored rule. No-op otherwise."""
    try:
        from genre_prompts import conservative_register_enabled
    except Exception:  # noqa: BLE001
        return system_prompt
    if not conservative_register_enabled():
        return system_prompt
    return _HOSTILE_VOICE_RE.sub(_CONSERVATIVE_VOICE_LINE, system_prompt)


def voice_rewrite_enabled() -> bool:
    # Opt-in via env / spine|rlp|bulk profiles (do not default-on for all callers).
    # NOVEL_VOICE_REWRITE_MODE=off also disables.
    if voice_rewrite_mode() == "off":
        return False
    raw = os.environ.get("NOVEL_VOICE_REWRITE", "").strip().lower()
    return raw in {"1", "true", "yes", "on"}


def voice_rewrite_mode() -> str:
    """always (default when rewrite enabled) | stiff_only | off."""
    raw = os.environ.get("NOVEL_VOICE_REWRITE_MODE", "always").strip().lower()
    if raw in {"stiff_only", "stiff-only", "stiff"}:
        return "stiff_only"
    if raw in {"off", "0", "false", "no"}:
        return "off"
    return "always"


def translate_voice_draft_enabled() -> bool:
    # Opt-in: spine/rlp/bulk set NOVEL_TRANSLATE_MODE=voice_draft explicitly.
    raw = os.environ.get("NOVEL_TRANSLATE_MODE", "").strip().lower()
    return raw in {"voice_draft", "voice", "idiom_first"}


def build_rewrite_user_content(
    vi_draft: str,
    *,
    source_en: str = "",
    voice_block: str = "",
    soft_rules: str = "",
    calque_hints: str | None = None,
) -> str:
    """Build rewrite user prompt. Exposed for unit tests (source slice pairing)."""
    user_parts: list[str] = []
    if voice_block:
        user_parts.append(voice_block.strip())
    if soft_rules:
        user_parts.append(soft_rules.strip())
    calque = _load_calque_hints() if calque_hints is None else calque_hints
    if calque:
        user_parts.append(calque)
    src = (source_en or "").strip()
    vi = (vi_draft or "").strip()
    if src:
        user_parts.append(
            "SOURCE (EN, meaning lock):\n"
            + src
            + "\n---\nDRAFT (VI, rewrite for reading voice):\n"
            + vi
        )
    else:
        user_parts.append("---\n" + vi + "\n---")
    return "\n\n".join(user_parts)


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


def _ent_count(text: str) -> int:
    return len(re.findall(r"__ENT_[a-z0-9_]+__", text or "", flags=re.I))


def _accept_rewrite(vi_in: str, vi_out: str) -> tuple[bool, str]:
    """Reject rewrite that shrinks/grows too much or drifts __ENT_ count."""
    a = (vi_in or "").strip()
    b = (vi_out or "").strip()
    if not b:
        return False, "empty"
    ratio = len(b) / max(len(a), 1)
    if ratio < 0.70 or ratio > 1.25:
        return False, f"length_ratio:{ratio:.3f}"
    if _ent_count(a) != _ent_count(b):
        return False, "ent_count_drift"
    return True, ""


def _call_rewrite(
    text: str,
    *,
    source_en: str = "",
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

    system = _apply_conservative_register(
        _SYSTEM_VOICE_REWRITE.format(genre_note=_genre_note(genre))
    )
    user_content = build_rewrite_user_content(
        text,
        source_en=source_en,
        voice_block=voice_block,
        soft_rules=soft_rules,
    )
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": user_content},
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
    try:
        from ollama_context import ollama_chat_with_retry

        resp = ollama_chat_with_retry(
            f"{ollama_url.rstrip('/')}/api/chat",
            payload,
            timeout=timeout,
            label="novel-voice-rewrite",
        )
    except ImportError:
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


def rewrite_chunk_text(
    vi_draft: str,
    *,
    source_en: str = "",
    genre: str = "",
    entities: list[Any] | None = None,
    ollama_url: str = "http://127.0.0.1:11434",
    model: str = "qwen3:14b",
    timeout: int = 600,
    num_ctx: int = 16384,
    temperature: float = 0.28,
    keep_alive: str = "10m",
    author_voice_block: str = "",
    max_edit_ratio: float | None = None,
) -> tuple[str, list[str]]:
    """Rewrite one chunk VI with matching EN source_slice. Returns (text, warnings)."""
    warnings: list[str] = []
    src_vi = (vi_draft or "").strip()
    if not src_vi:
        return vi_draft, warnings

    if max_edit_ratio is None:
        try:
            max_edit_ratio = float(os.environ.get("VOICE_REWRITE_MAX_EDIT_RATIO", "0.42") or "0.42")
        except ValueError:
            max_edit_ratio = 0.42
    max_edit_ratio = max(0.15, min(0.75, float(max_edit_ratio)))

    work = src_vi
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
        work, session = apply_placeholders(src_vi, entities, mode="polish")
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

    try:
        rewritten = _call_rewrite(
            work,
            source_en=source_en,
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
        warnings.append(f"voice_rewrite_failed:{exc}")
        log.warning("[VOICE_REWRITE] chunk failed: %s", exc)
        return src_vi, warnings

    ok, reason = _accept_rewrite(work, rewritten)
    if not ok:
        warnings.append(f"voice_rewrite_reject:{reason}")
        return src_vi, warnings

    from difflib import SequenceMatcher

    ratio = 1.0 - SequenceMatcher(None, work, rewritten).ratio()
    soft_ceiling = max_edit_ratio + 0.08
    if ratio > soft_ceiling:
        warnings.append(f"voice_rewrite_over_ratio:{ratio:.3f}")
        return src_vi, warnings
    if ratio > max_edit_ratio:
        warnings.append(f"voice_rewrite_soft_accept:{ratio:.3f}")

    out = rewritten
    if session is not None and session.active:
        rep = restore_placeholders(out, session)
        if not rep.ok:
            warnings.extend(rep.issues)
            log.warning("[VOICE_REWRITE] entity restore failed: %s", rep.issues)
            return src_vi, warnings
        out = rep.text
        for issue in save_blocking_placeholder_issues(out):
            if issue not in warnings:
                warnings.append(issue)
        if any("entity_placeholder_residual" in w for w in warnings):
            return src_vi, warnings

    return out, warnings


def rewrite_paired_slices(
    pairs: Sequence[tuple[str, str]],
    *,
    genre: str = "",
    entities: list[Any] | None = None,
    ollama_url: str = "http://127.0.0.1:11434",
    model: str = "qwen3:14b",
    timeout: int = 600,
    num_ctx: int = 16384,
    temperature: float = 0.28,
    keep_alive: str = "10m",
    author_voice_block: str = "",
    max_edit_ratio: float | None = None,
) -> tuple[list[str], list[str]]:
    """Rewrite list of (source_en, vi_draft) pairs. Returns (vi_list, warnings)."""
    outs: list[str] = []
    warnings: list[str] = []
    for idx, (source_en, vi_draft) in enumerate(pairs, start=1):
        text, w = rewrite_chunk_text(
            vi_draft,
            source_en=source_en,
            genre=genre,
            entities=entities,
            ollama_url=ollama_url,
            model=model,
            timeout=timeout,
            num_ctx=num_ctx,
            temperature=temperature,
            keep_alive=keep_alive,
            author_voice_block=author_voice_block,
            max_edit_ratio=max_edit_ratio,
        )
        outs.append(text)
        for item in w:
            warnings.append(f"slice{idx}:{item}")
    return outs, warnings


def rewrite_chapter_text(
    text: str,
    *,
    source_en: str = "",
    genre: str = "",
    story_id: str = "",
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
    """Legacy chapter helper.

    When ``source_en`` is empty, splits VI only (soft_edit fallback).
    When ``source_en`` is set, treats the whole chapter as one pair (prefer
    ``rewrite_paired_slices`` from the novel pipeline).
    """
    warnings: list[str] = []
    src = (text or "").strip()
    if not src:
        return text, warnings

    if (source_en or "").strip():
        out, w = rewrite_chunk_text(
            src,
            source_en=source_en,
            genre=genre,
            entities=entities,
            ollama_url=ollama_url,
            model=model,
            timeout=timeout,
            num_ctx=num_ctx,
            temperature=temperature,
            keep_alive=keep_alive,
            author_voice_block=author_voice_block,
            max_edit_ratio=max_edit_ratio,
        )
        try:
            from soft_voice import apply_post_polish_deterministic_fixes

            out, _corr = apply_post_polish_deterministic_fixes(
                out, genre=genre, story_id=story_id
            )
        except Exception:
            pass
        return out, w

    # VI-only legacy path (no source pairing — soft_edit / callers without EN)
    parts_out: list[str] = []
    for idx, chunk in enumerate(_split_chunks(src, max_chars_per_chunk), start=1):
        rewritten, w = rewrite_chunk_text(
            chunk,
            source_en="",
            genre=genre,
            entities=entities,
            ollama_url=ollama_url,
            model=model,
            timeout=timeout,
            num_ctx=num_ctx,
            temperature=temperature,
            keep_alive=keep_alive,
            author_voice_block=author_voice_block,
            max_edit_ratio=max_edit_ratio,
        )
        parts_out.append(rewritten)
        for item in w:
            warnings.append(f"chunk{idx}:{item}")

    out = "\n\n".join(parts_out)
    try:
        from soft_voice import apply_post_polish_deterministic_fixes

        out, _corr = apply_post_polish_deterministic_fixes(
            out, genre=genre, story_id=story_id
        )
    except Exception:
        pass
    log.info(
        "[VOICE_REWRITE] legacy_chunks=%d warnings=%d chars %d→%d",
        len(parts_out), len(warnings), len(src), len(out),
    )
    return out, warnings
