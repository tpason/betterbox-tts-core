#!/usr/bin/env python3
"""Diff-capped soft-edit pass — soften stiff VI without full re-polish.

Default is dry-run (no DB write). Require --story-id, chapter range, and
--overwrite to persist. Rejects edits over --max-edit-ratio (default 0.10).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

import requests

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = Path(__file__).resolve().parent
for path in (ROOT, SCRIPT_DIR, ROOT / "story_db"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from ollama_context import with_think  # noqa: E402
from soft_voice import (  # noqa: E402
    apply_post_polish_deterministic_fixes,
    load_soft_voice_pack,
    soft_prompt_rules_block,
)
from author_voice import (  # noqa: E402
    author_voice_as_brief,
    author_voice_prompt_block,
    author_voice_sha,
    load_or_build_author_voice,
    persist_author_voice,
    voice_match_score,
)
from voice_brief import (  # noqa: E402
    voice_brief_sha,
    voice_brief_text,
)

_TOKEN_RE = re.compile(r"\w+", re.UNICODE)

SOFT_EDIT_SYSTEM = """Bạn là biên tập viên tiếng Việt — làm mềm giọng văn khi đọc (câu cứng / calque / nhịp máy).
Mục tiêu: đọc lên phải mềm, tự nhiên; KHÔNG khô cứng. KHÔNG viết lại toàn chương thành bản khác nghĩa.
KHÔNG đổi tên riêng đã đúng.
KHÔNG đổi thuật ngữ tu luyện Hán Việt đã đúng (Luyện Khí/Tinh, Trúc Cơ, Kết Đan/Kim Đan, Nguyên Anh…).
KHÔNG đổi Triệu Hồi/triệu hồi (summon) thành hồi quy (regress) — hai khái niệm khác nhau.
KHÔNG dùng hắn/nàng/lão/y trong văn kể; giữ anh ta/cô ta/tôi như bản gốc (trừ thoại thô đúng vai).
KHÔNG lặp đoạn. KHÔNG xóa đoạn. KHÔNG gộp làm mất đoạn trống giữa các đoạn.
KHÔNG thêm tiêu đề chương. KHÔNG tóm tắt. Giữ cấu trúc đoạn.

Ưu tiên giọng văn khi đọc:
- Viết lại câu EN sát từ thành tiếng Việt đời/thành ngữ ngắn (Đang yên đang lành; ra nông nỗi này; giật mình…).
- Câu ngắn–dài xen kẽ; cắt phụ ngữ EN who/which dài; tránh tường thuật dày khô.
- Nội tâm/độc thoại nội tâm dùng ‘…’ hoặc không ngoặc — đừng để nhầm thành thoại \"…\". Giữ dấu ngập ngừng (…) khi thoại có.
- Thoại thô đúng vai: cho phép mày/tao; bạn/hyung/mentor vẫn cậu/anh/em.
- Cho phép tượng thanh ngắn khớp cảnh (Bốp!, Xoẹt!) — một nhịp.
- ART: Luyện Khí dùng hệ Tinh (không Tầng N); giữ Hán Việt cảnh giới.
Chỉ trả về toàn bộ văn bản đã sửa (độ dài tương đương), không ghi chú."""

SOFT_EDIT_USER = """Giọng văn truyện (bám tone raw của CHÍNH truyện này — không đổi thành giọng truyện khác):
{voice_brief}

{soft_rules}

Sửa để giọng văn khi đọc mềm, mượt — đổi vừa đủ để hết khô cứng/máy, không paraphrase lung tung. Giữ nhịp/tỉ lệ thoại.

---
{text}
---
"""

SOFT_EDIT_USER_FORCE = """Giọng văn truyện (bám tone raw của CHÍNH truyện này — không đổi thành giọng truyện khác):
{voice_brief}

{soft_rules}

FORCE READING VOICE: bản hiện tại vẫn khô/cứng khi đọc. Phải viết lại rõ cảm giác đọc (không chỉ sửa 1–2 câu).
- Đổi ~8–18% từ khóa/cụm (calque → thành ngữ Việt, câu gãy EN → câu đời).
- Nội tâm dùng ‘…’; thoại giữ \"…\"; giữ ellipsis ngập ngừng khi hợp.
- Giữ 100% sự kiện/tên/thuật ngữ/xưng hô đúng.
- KHÔNG tóm tắt, KHÔNG lặp đoạn, KHÔNG thêm cảnh.

---
{text}
---
"""

SOFT_EDIT_USER_PROSE = """Giọng văn truyện (bám tone raw của CHÍNH truyện này — không đổi thành giọng truyện khác):
{voice_brief}

{soft_rules}

PROSE_SOFTEN (giọng văn khi đọc — tiểu thuyết quân sự/isekai Việt, không bản dịch máy):
- Đọc lên phải như người kể chuyện, không như bản dịch EN→VI từng câu.
- Phá calque kiểu: \"X có thể là Y tốt hơn…\", \"Điều này có nghĩa là…\", \"ánh mắt mang theo…\", \"một cách + adj\".
- Ưu tiên thành ngữ/ngữ điệu đời: giật mình, chẳng ổn, ra nông nỗi, đành vậy, hết cách…
- Tách câu dài EN; xen câu ngắn–dài; thoại sống, nội tâm ‘…’.
- Đổi khoảng 12–22% bề mặt cho hết khô — giữ 100% sự kiện/tên/cấp bậc/thuật ngữ.
- KHÔNG giả giọng web khác; KHÔNG tóm tắt; KHÔNG xóa đoạn.

---
{text}
---
"""


def _soft_edit_user_prompt(*, voice_brief: str, genre: str, text: str) -> str:
    soft_rules = soft_prompt_rules_block(genre) or "(no soft rules)"
    force = (os.environ.get("SOFT_EDIT_FORCE_CHAPTER") or "").strip().lower() in (
        "1",
        "true",
        "yes",
    )
    prose = (os.environ.get("SOFT_EDIT_PROSE_SOFTEN") or "").strip().lower() in (
        "1",
        "true",
        "yes",
    )
    if prose:
        tmpl = SOFT_EDIT_USER_PROSE
    elif force:
        tmpl = SOFT_EDIT_USER_FORCE
    else:
        tmpl = SOFT_EDIT_USER
    return tmpl.format(
        voice_brief=voice_brief or "(none)",
        soft_rules=soft_rules,
        text=text,
    )


def parse_chapter_spec(spec: str) -> list[int]:
    """Parse ``2,3,5,7-13,15-20`` into sorted unique chapter numbers."""
    out: set[int] = set()
    for part in (spec or "").split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            lo, hi = int(a.strip()), int(b.strip())
            if hi < lo:
                lo, hi = hi, lo
            out.update(range(lo, hi + 1))
        else:
            out.add(int(part))
    return sorted(out)


def normalize_tokens(text: str) -> list[str]:
    return _TOKEN_RE.findall((text or "").lower())


def token_edit_ratio(before: str, after: str) -> float:
    """Fraction of tokens changed (insert/delete/replace) vs max(len(a), len(b))."""
    a = normalize_tokens(before)
    b = normalize_tokens(after)
    if not a and not b:
        return 0.0
    if not a or not b:
        return 1.0
    sm = SequenceMatcher(None, a, b)
    changed = 0
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            continue
        changed += max(i2 - i1, j2 - j1)
    return changed / max(len(a), len(b), 1)


def length_ratio(before: str, after: str) -> float:
    b = len(re.sub(r"\s+", "", before or ""))
    a = len(re.sub(r"\s+", "", after or ""))
    if b <= 0:
        return 0.0 if a <= 0 else 999.0
    return a / b


def soft_pack_version() -> str:
    pack = load_soft_voice_pack()
    return str(pack.get("version") or "1")


def soft_edit_fingerprint(
    *,
    chapter_id: str,
    polished: str,
    model: str,
    max_edit_ratio: float,
    voice_sha: str,
    mode: str = "mop",
    detector_set: str = "reading_voice_v1",
) -> str:
    raw = "|".join(
        [
            chapter_id,
            hashlib.sha256(polished.encode("utf-8")).hexdigest(),
            soft_pack_version(),
            model,
            f"{max_edit_ratio:.4f}",
            voice_sha or "-",
            (mode or "mop").strip() or "mop",
            detector_set or "reading_voice_v1",
        ]
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def sha256_text(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def export_chapter_preview(
    export_dir: Path,
    *,
    chapter_number: int,
    before: str,
    after: str,
    stats: dict[str, Any],
) -> Path:
    """Write before/after + stats for human gate. Always, including rejects."""
    export_dir.mkdir(parents=True, exist_ok=True)
    ch_dir = export_dir / f"ch{chapter_number:04d}"
    ch_dir.mkdir(parents=True, exist_ok=True)
    (ch_dir / "before.txt").write_text(before or "", encoding="utf-8")
    (ch_dir / "after.txt").write_text(after or "", encoding="utf-8")
    (ch_dir / "diff_stats.json").write_text(
        json.dumps(stats, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return ch_dir


def resolve_export_dir(cli_value: str, story_id: str) -> Path:
    if cli_value.strip():
        return Path(cli_value).expanduser().resolve()
    ts = time.strftime("%Y%m%d_%H%M%S")
    short = story_id[:8] if story_id else "story"
    return Path(f"/tmp/soft_edit_{short}_{ts}").resolve()


def call_soft_edit_ollama(
    *,
    base_url: str,
    model: str,
    text: str,
    voice_brief: str,
    num_ctx: int,
    timeout: int,
    temperature: float,
    keep_alive: str,
    genre: str = "",
) -> str:
    messages = [
        {"role": "system", "content": SOFT_EDIT_SYSTEM},
        {
            "role": "user",
            "content": _soft_edit_user_prompt(voice_brief=voice_brief, genre=genre, text=text),
        },
    ]
    payload: dict[str, Any] = {
        "model": model,
        "stream": False,
        "messages": messages,
        "options": {
            "temperature": temperature,
            "num_ctx": num_ctx,
            "repeat_penalty": 1.05,
        },
        "keep_alive": keep_alive,
    }
    payload = with_think(payload, False)
    resp = requests.post(f"{base_url.rstrip('/')}/api/chat", json=payload, timeout=timeout)
    resp.raise_for_status()
    data = resp.json()
    content = (data.get("message") or {}).get("content") or ""
    content = re.sub(r"<think>.*?</think>\s*", "", content, flags=re.DOTALL | re.IGNORECASE).strip()
    if not content:
        raise RuntimeError("soft-edit Ollama returned empty content")
    return content


def call_soft_edit_gemini_free(
    *,
    text: str,
    voice_brief: str,
    timeout: int,
    temperature: float,
    genre: str = "",
    model: str = "",
    api_key: str = "",
) -> str:
    """Gemini Flash via AI Studio free key (GEMINI_API_KEY). Style pass only."""
    key = (api_key or os.environ.get("GEMINI_API_KEY") or "").strip()
    if not key:
        raise RuntimeError("GEMINI_API_KEY missing (free AI Studio key required)")
    # 2026 VI book-MT benchmarks favor Gemini Flash family for fluency/style.
    model = (
        model
        or os.environ.get("SOFT_EDIT_GEMINI_MODEL")
        or "gemini-3.1-flash-lite"
    ).strip()
    prompt = SOFT_EDIT_SYSTEM + "\n\n" + _soft_edit_user_prompt(
        voice_brief=voice_brief, genre=genre, text=text
    )
    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{model}:generateContent?key={key}"
    )
    # Chapter rewrite needs large output; thinking models can burn budget on thoughts.
    max_out = int(os.environ.get("SOFT_EDIT_GEMINI_MAX_OUT", "16384") or 16384)
    gen_cfg: dict[str, Any] = {
        "temperature": float(temperature),
        "maxOutputTokens": max(2048, max_out),
    }
    # Prefer no/minimal thinking for style rewrite (speed + free-tier quota).
    think_budget = os.environ.get("SOFT_EDIT_GEMINI_THINKING_BUDGET", "0").strip()
    if think_budget != "":
        try:
            gen_cfg["thinkingConfig"] = {"thinkingBudget": int(think_budget)}
        except ValueError:
            pass
    body = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": gen_cfg,
    }
    retries = max(1, int(os.environ.get("SOFT_EDIT_GEMINI_RETRIES", "4") or 4))
    data: dict[str, Any] = {}
    last_err: Exception | None = None
    for attempt in range(retries):
        try:
            resp = requests.post(url, json=body, timeout=timeout)
            if resp.status_code in (429, 503):
                wait = min(90, 8 * (2**attempt))
                print(
                    f"[GEMINI] http={resp.status_code} model={model} "
                    f"retry={attempt + 1}/{retries} sleep={wait}s",
                    flush=True,
                )
                time.sleep(wait)
                continue
            resp.raise_for_status()
            data = resp.json()
            last_err = None
            break
        except requests.HTTPError as exc:
            # Never leak API key embedded in request URL.
            last_err = RuntimeError(
                f"Gemini soft-edit HTTP {exc.response.status_code if exc.response is not None else '?'} "
                f"model={model}"
            )
            break
        except requests.RequestException as exc:
            last_err = RuntimeError(f"Gemini soft-edit network error: {type(exc).__name__}")
            wait = min(90, 8 * (2**attempt))
            print(f"[GEMINI] network retry={attempt + 1}/{retries} sleep={wait}s", flush=True)
            time.sleep(wait)
    if last_err is not None and not data:
        raise last_err
    if not data:
        raise RuntimeError(f"Gemini soft-edit unavailable after {retries} tries model={model}")
    try:
        parts = data["candidates"][0]["content"].get("parts") or []
        content = ""
        for part in parts:
            if isinstance(part, dict) and part.get("text"):
                content += str(part["text"])
    except (KeyError, IndexError, TypeError) as exc:
        raise RuntimeError(f"Gemini soft-edit empty/malformed: {str(data)[:240]}") from exc
    content = re.sub(r"<think>.*?</think>\s*", "", (content or "").strip(), flags=re.DOTALL | re.IGNORECASE)
    if not content:
        raise RuntimeError(
            "Gemini soft-edit returned empty content "
            f"(finish={(data.get('candidates') or [{}])[0].get('finishReason')})"
        )
    return content.strip()


def style_debt_issues(text: str, *, genre: str) -> list[str]:
    """Issues that justify soft-edit escalate (calque / reading-voice / monologue)."""
    from soft_voice import soft_voice_quality_issues

    return [
        i
        for i in soft_voice_quality_issues(text or "", genre=genre)
        if i.startswith("stiff_calque:")
        or i.startswith("stiff_prose:")
        or i.startswith("dry_rhythm:")
        or i.startswith("monologue_misquote:")
    ]


def has_gemini_free() -> bool:
    return bool((os.environ.get("GEMINI_API_KEY") or "").strip())


def call_soft_edit_llm(
    *,
    backend: str,
    text: str,
    voice_brief: str,
    genre: str,
    model: str,
    ollama_url: str,
    num_ctx: int,
    timeout: int,
    temperature: float,
    keep_alive: str,
) -> str:
    """backend: ollama | gemini."""
    be = (backend or "ollama").strip().lower()
    if be == "gemini":
        return call_soft_edit_gemini_free(
            text=text,
            voice_brief=voice_brief,
            timeout=timeout,
            temperature=temperature,
            genre=genre,
        )
    return call_soft_edit_ollama(
        base_url=ollama_url,
        model=model,
        text=text,
        voice_brief=voice_brief,
        num_ctx=num_ctx,
        timeout=timeout,
        temperature=temperature,
        keep_alive=keep_alive,
        genre=genre,
    )


def _clear_reader_formatted(chapter_id: str) -> None:
    from story_pipeline_db.db import connect

    with connect() as conn:
        conn.execute(
            """
            UPDATE chapters
            SET reader_formatted_text_content = NULL,
                reader_formatted_content_version = NULL,
                reader_formatted_source = NULL,
                reader_formatted_source_hash = NULL,
                reader_formatted_at = NULL,
                updated_at = now()
            WHERE id = %s
            """,
            (chapter_id,),
        )


def _load_story_chapters(story_id: str, from_ch: int, to_ch: int) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    from story_pipeline_db.repository import get_story_by_id
    from story_pipeline_db.db import connect

    story = get_story_by_id(story_id)
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT id AS chapter_id, chapter_number,
                   coalesce(raw_text_content, '') AS raw_text,
                   coalesce(polished_text_content, '') AS polished_text
            FROM chapters
            WHERE story_id = %s
              AND chapter_number BETWEEN %s AND %s
            ORDER BY chapter_number
            """,
            (story_id, from_ch, to_ch),
        ).fetchall()
    return story, [dict(r) for r in rows]


def restore_protected_surfaces(before: str, after: str) -> tuple[str, int]:
    """Undo unsafe soft-edit swaps that change meaning (summon ≠ regress)."""
    if not before or not after or before == after:
        return after, 0
    fixes = 0
    out = after

    # Phrase-level restores (line counts often diverge after soft-edit).
    phrase_fixes = [
        # "landed/summoned into this world" ≠ regression
        (
            re.compile(r"(?i)(chúng ta\s+)hồi quy(\s+xuống\s+thế giới)"),
            r"\1Triệu Hồi\2",
        ),
        (
            re.compile(r"(?i)(ngày đầu tiên chúng ta\s+)hồi quy(\b)"),
            r"\1Triệu Hồi\2",
        ),
    ]
    for pat, repl in phrase_fixes:
        out, n = pat.subn(repl, out)
        fixes += n

    # Line-aligned restore when structures still match.
    blines = before.splitlines(True)
    alines = out.splitlines(True)
    if len(blines) == len(alines):
        merged: list[str] = []
        summon_re = re.compile(r"(?i)\btriệu\s+hồi\b")
        for bl, al in zip(blines, alines):
            if summon_re.search(bl) and not summon_re.search(al):
                merged.append(bl)
                fixes += 1
            else:
                merged.append(al)
        out = "".join(merged)
    return out, fixes


def resolve_soft_edit_db_overwrite(
    payload: dict[str, Any] | None,
    *,
    env_auto: str | None = None,
    env_auto_apply: str | None = None,
) -> bool:
    """Whether soft-edit may attempt a DB write.

    Paths:
    - Manual/fleet: payload.overwrite + (SOFT_EDIT_AUTO_OVERWRITE | human_approved_overwrite)
    - Auto from polish quality-gate: payload.auto_apply_on_gate + SOFT_EDIT_AUTO_APPLY_ON_GATE
      (default on). Actual write still requires soft-edit status=ok + auto_gate.
    """
    payload = payload or {}
    env = env_auto if env_auto is not None else os.environ.get("SOFT_EDIT_AUTO_OVERWRITE", "")
    allow_fleet = str(env or "").strip().lower() in ("1", "true", "yes")
    human_approved = bool(payload.get("human_approved_overwrite"))
    if bool(payload.get("overwrite")) and (allow_fleet or human_approved):
        return True

    if bool(payload.get("auto_apply_on_gate")):
        aa = (
            env_auto_apply
            if env_auto_apply is not None
            else os.environ.get("SOFT_EDIT_AUTO_APPLY_ON_GATE", "1")
        )
        if str(aa or "").strip().lower() in ("1", "true", "yes"):
            return True
    return False


def apply_voice_match_gate(
    result: dict[str, Any],
    *,
    before: str,
    after: str,
    pack: dict[str, Any] | None,
    genre: str = "",
    mode: str = "warn",
) -> dict[str, Any]:
    """Attach voice_match; optionally demote ok→reject when mode=block + high confidence."""
    out = dict(result)
    match = voice_match_score(
        before,
        after,
        pack,
        genre=genre,
        mode=mode or "warn",
    )
    out["voice_match"] = match
    if match.get("warnings"):
        out["voice_match_warnings"] = list(match["warnings"])
    if out.get("status") == "ok" and match.get("should_block"):
        out["status"] = "reject"
        out["reason"] = "voice_match_regress:" + ",".join(match.get("warnings") or [])[:120]
        out["text"] = after  # keep candidate for export
    return out


def soft_edit_chapter_text(
    polished: str,
    *,
    genre: str,
    voice_brief: str,
    model: str,
    ollama_url: str,
    max_edit_ratio: float,
    num_ctx: int,
    timeout: int,
    temperature: float,
    keep_alive: str,
    max_chunk_chars: int = 3500,
    author_voice_pack: dict[str, Any] | None = None,
    voice_match_mode: str = "warn",
    backend: str = "ollama",
    story_id: str = "",
) -> dict[str, Any]:
    """Run one soft-edit. Returns result dict; status ok|reject|skip."""
    if not (polished or "").strip():
        return {"status": "skip", "reason": "empty_polished"}

    # ponytail: split long chapters; never CTX_COMPACT→full rewrite.
    chunks: list[str]
    if len(polished) <= max_chunk_chars:
        chunks = [polished]
    else:
        parts = re.split(r"\n{2,}", polished)
        chunks = []
        buf = ""
        for part in parts:
            candidate = f"{buf}\n\n{part}".strip() if buf else part
            if buf and len(candidate) > max_chunk_chars:
                chunks.append(buf)
                buf = part
            else:
                buf = candidate
        if buf:
            chunks.append(buf)

    edited_parts: list[str] = []
    for chunk in chunks:
        edited_parts.append(
            call_soft_edit_llm(
                backend=backend,
                text=chunk,
                voice_brief=voice_brief,
                genre=genre,
                model=model,
                ollama_url=ollama_url,
                num_ctx=num_ctx,
                timeout=timeout,
                temperature=temperature,
                keep_alive=keep_alive,
            )
        )
    edited = "\n\n".join(edited_parts).strip()
    edited, soft_corr = apply_post_polish_deterministic_fixes(
        edited, genre=genre, story_id=story_id
    )
    edited, n_protect = restore_protected_surfaces(polished, edited)
    if n_protect:
        soft_corr = dict(soft_corr or {})
        soft_corr["protected_restored"] = str(n_protect)
    ratio = token_edit_ratio(polished, edited)
    lr = length_ratio(polished, edited)
    if ratio > max_edit_ratio:
        result = {
            "status": "reject",
            "reason": "edit_ratio_exceeded",
            "edit_ratio": round(ratio, 4),
            "max_edit_ratio": max_edit_ratio,
            "length_ratio": round(lr, 3),
            "soft_corr": soft_corr,
            "chunks": len(chunks),
            "text": edited,  # candidate for export / diagnosis — never write to DB on reject
        }
        return apply_voice_match_gate(
            result,
            before=polished,
            after=edited,
            pack=author_voice_pack,
            genre=genre,
            mode=voice_match_mode,
        )
    if lr < 0.70 or lr > 1.35:
        result = {
            "status": "reject",
            "reason": "length_ratio_out_of_range",
            "edit_ratio": round(ratio, 4),
            "length_ratio": round(lr, 3),
            "soft_corr": soft_corr,
            "chunks": len(chunks),
            "text": edited,
        }
        return apply_voice_match_gate(
            result,
            before=polished,
            after=edited,
            pack=author_voice_pack,
            genre=genre,
            mode=voice_match_mode,
        )
    regress = soft_edit_quality_regressions(polished, edited, genre=genre)
    if regress:
        result = {
            "status": "reject",
            "reason": "quality_regression:" + ",".join(regress[:4]),
            "edit_ratio": round(ratio, 4),
            "length_ratio": round(lr, 3),
            "soft_corr": soft_corr,
            "chunks": len(chunks),
            "text": edited,
            "regressions": regress,
        }
        return apply_voice_match_gate(
            result,
            before=polished,
            after=edited,
            pack=author_voice_pack,
            genre=genre,
            mode=voice_match_mode,
        )
    result = {
        "status": "ok",
        "text": edited,
        "edit_ratio": round(ratio, 4),
        "length_ratio": round(lr, 3),
        "soft_corr": soft_corr,
        "chunks": len(chunks),
    }
    return apply_voice_match_gate(
        result,
        before=polished,
        after=edited,
        pack=author_voice_pack,
        genre=genre,
        mode=voice_match_mode,
    )


# Shared stiff-surface detector for paragraph soft-edit + batch scan.
STIFF_PARAGRAPH_RE = re.compile(
    r"(?i)\bmột cách\s+\w+"
    r"|\bcác mày\b"
    r"|\bhỗn loạn âm thanh\b"
    r"|\bgò má lại\b"
    r"|\bnỗ lực (?:che giấu|ép buộc)\b"
    r"|\bphơi bày\b"
    r"|\bxác định xem\b"
    r"|\bcảm thấy chút\b"
    r"|\bvừa mới đang\b"
    r"|\bkhông khỏi\b"
    r"|\bquay nhìn quanh rồi đứng dậy\b"
)


def count_stiff_hits(text: str) -> int:
    return len(STIFF_PARAGRAPH_RE.findall(text or ""))


def auto_gate_soft_edit_result(
    result: dict[str, Any],
    *,
    stiff_before: int | None = None,
    stiff_after: int | None = None,
    require_stiff_drop: bool = False,
) -> dict[str, Any]:
    """Decide whether a soft-edit candidate is safe to write (one-way finish).

    Pass = status ok and not voice_match should_block.
    When require_stiff_drop=True, also need stiff_after < stiff_before (taste must improve).
    """
    status = str(result.get("status") or "")
    vm = result.get("voice_match") or {}
    warnings = list(result.get("voice_match_warnings") or vm.get("warnings") or [])
    if status != "ok":
        return {
            "decision": "reject" if status == "reject" else status or "skip",
            "write_ok": False,
            "reason": result.get("reason") or status,
            "voice_match_warnings": warnings,
        }
    if vm.get("should_block"):
        return {
            "decision": "reject",
            "write_ok": False,
            "reason": "voice_match_block",
            "voice_match_warnings": warnings,
        }
    if require_stiff_drop and stiff_before is not None and stiff_after is not None:
        if stiff_after >= stiff_before:
            return {
                "decision": "hold",
                "write_ok": False,
                "reason": f"no_stiff_drop:{stiff_before}->{stiff_after}",
                "voice_match_warnings": warnings,
            }
    return {
        "decision": "pass",
        "write_ok": True,
        "reason": "ok",
        "voice_match_warnings": warnings,
    }


def soft_edit_quality_regressions(before: str, after: str, *, genre: str = "") -> list[str]:
    """Reject soft-edit that worsens blocking quality or invents wrong pronouns/dups."""
    reasons: list[str] = []
    force = (os.environ.get("SOFT_EDIT_FORCE_CHAPTER") or "").strip().lower() in (
        "1",
        "true",
        "yes",
    )
    try:
        from check_translation_quality import run_full_quality_check

        b_block, _ = run_full_quality_check(before, genre=genre or "korean_cultivation")
        a_block, _ = run_full_quality_check(after, genre=genre or "korean_cultivation")
        new = [x for x in a_block if x not in b_block]
        if force:
            # Soft-edit loops sometimes trip repeated_content; force path recovers via dedupe.
            new = [x for x in new if "repeated_content" not in str(x)]
        if new:
            reasons.append("new_blocking:" + "|".join(new[:3]))
    except Exception:
        pass

    for term in ("hắn", "nàng", "Hắn", "Nàng"):
        cb = len(re.findall(rf"\b{re.escape(term)}\b", before))
        ca = len(re.findall(rf"\b{re.escape(term)}\b", after))
        if ca > cb:
            reasons.append(f"pronoun_introduced:{term}:{cb}->{ca}")
            break

    # Duplicate long paragraphs
    def _dup_count(text: str) -> int:
        paras = [p.strip() for p in re.split(r"\n{2,}", text) if len(p.strip()) > 40]
        from collections import Counter

        return sum(1 for _p, n in Counter(paras).items() if n > 1)

    if _dup_count(after) > _dup_count(before) + 1:
        reasons.append("dup_paras_increased")

    # Raw line_count drops on paragraph merge (common Gemini soft-edit) even when
    # body is kept. Only flag when whitespace-stripped length also shrinks hard.
    before_lines = len(before.splitlines())
    after_lines = len(after.splitlines())
    if (
        before_lines >= 20
        and after_lines < before_lines * 0.90
        and length_ratio(before, after) < 0.90
    ):
        reasons.append(f"line_drop:{before_lines}->{after_lines}")

    return reasons


def soft_edit_stiff_paragraphs_only(
    polished: str,
    *,
    genre: str,
    voice_brief: str,
    model: str,
    ollama_url: str,
    max_edit_ratio: float,
    num_ctx: int,
    timeout: int,
    temperature: float,
    keep_alive: str,
    max_paragraphs: int = 12,
    author_voice_pack: dict[str, Any] | None = None,
    voice_match_mode: str = "warn",
    backend: str = "ollama",
    story_id: str = "",
) -> dict[str, Any]:
    """Edit only paragraphs that look stiff — safer for taste without full rewrite."""
    if not (polished or "").strip():
        return {"status": "skip", "reason": "empty_polished"}

    stiff_re = STIFF_PARAGRAPH_RE
    parts = re.split(r"(\n{2,})", polished)
    # parts alternate text, sep, text, sep...
    texts = parts[0::2]
    seps = parts[1::2]
    targets = [i for i, t in enumerate(texts) if stiff_re.search(t or "")]
    if not targets:
        return {"status": "skip", "reason": "no_stiff_paragraphs", "text": polished}

    targets = targets[:max_paragraphs]
    edited_texts = list(texts)
    for i in targets:
        chunk = texts[i]
        out = call_soft_edit_llm(
            backend=backend,
            text=chunk,
            voice_brief=voice_brief,
            genre=genre,
            model=model,
            ollama_url=ollama_url,
            num_ctx=min(num_ctx, 4096),
            timeout=timeout,
            temperature=temperature,
            keep_alive=keep_alive,
        ).strip()
        if not out:
            continue
        # Keep roughly same size; reject wild paragraph rewrite
        if token_edit_ratio(chunk, out) > 0.45 or length_ratio(chunk, out) < 0.6:
            continue
        edited_texts[i] = out

    rebuilt: list[str] = []
    for i, t in enumerate(edited_texts):
        rebuilt.append(t)
        if i < len(seps):
            rebuilt.append(seps[i])
    edited = "".join(rebuilt)
    edited, soft_corr = apply_post_polish_deterministic_fixes(
        edited, genre=genre, story_id=story_id
    )
    edited, n_protect = restore_protected_surfaces(polished, edited)
    if n_protect:
        soft_corr = dict(soft_corr or {})
        soft_corr["protected_restored"] = str(n_protect)

    ratio = token_edit_ratio(polished, edited)
    lr = length_ratio(polished, edited)
    if ratio > max_edit_ratio:
        result = {
            "status": "reject",
            "reason": "edit_ratio_exceeded",
            "edit_ratio": round(ratio, 4),
            "length_ratio": round(lr, 3),
            "text": edited,
            "mode": "stiff_paragraphs",
            "targets": len(targets),
            "soft_corr": soft_corr,
        }
        return apply_voice_match_gate(
            result,
            before=polished,
            after=edited,
            pack=author_voice_pack,
            genre=genre,
            mode=voice_match_mode,
        )
    regress = soft_edit_quality_regressions(polished, edited, genre=genre)
    if regress:
        result = {
            "status": "reject",
            "reason": "quality_regression:" + ",".join(regress[:4]),
            "edit_ratio": round(ratio, 4),
            "length_ratio": round(lr, 3),
            "text": edited,
            "mode": "stiff_paragraphs",
            "regressions": regress,
            "soft_corr": soft_corr,
        }
        return apply_voice_match_gate(
            result,
            before=polished,
            after=edited,
            pack=author_voice_pack,
            genre=genre,
            mode=voice_match_mode,
        )
    if ratio == 0.0:
        return {"status": "skip", "reason": "no_effective_change", "text": polished}
    result = {
        "status": "ok",
        "text": edited,
        "edit_ratio": round(ratio, 4),
        "length_ratio": round(lr, 3),
        "soft_corr": soft_corr,
        "mode": "stiff_paragraphs",
        "targets": len(targets),
    }
    return apply_voice_match_gate(
        result,
        before=polished,
        after=edited,
        pack=author_voice_pack,
        genre=genre,
        mode=voice_match_mode,
    )


def _env_truthy(name: str) -> bool:
    return (os.environ.get(name) or "").strip().lower() in ("1", "true", "yes")


def escalate_soft_edit_text(
    polished: str,
    *,
    genre: str,
    voice_brief: str,
    model: str,
    ollama_url: str,
    max_edit_ratio: float,
    num_ctx: int,
    timeout: int,
    temperature: float,
    keep_alive: str,
    author_voice_pack: dict[str, Any] | None = None,
    voice_match_mode: str = "warn",
    allow_gemini: bool | None = None,
    force_chapter: bool | None = None,
    story_id: str = "",
) -> dict[str, Any]:
    """Local-first escalate: mop → stiff_paragraphs → chapter → optional Gemini free.

    Gemini runs only when GEMINI_API_KEY is set and local still has style debt.
    ``force_chapter`` (or SOFT_EDIT_FORCE_CHAPTER=1): always run chapter soft-edit
    even when soft-gate debt is empty — needed to beat DocLN pairwise on clean text.
    """
    steps: list[str] = []
    force = (
        bool(force_chapter)
        if force_chapter is not None
        else _env_truthy("SOFT_EDIT_FORCE_CHAPTER")
    )
    current, mop_corr = apply_post_polish_deterministic_fixes(
        polished or "", genre=genre, story_id=story_id
    )
    if mop_corr:
        steps.append("mop:" + ",".join(mop_corr.keys()))
    if force:
        steps.append("force_chapter:1")

    base_kwargs = dict(
        genre=genre,
        voice_brief=voice_brief,
        model=model,
        ollama_url=ollama_url,
        max_edit_ratio=max_edit_ratio,
        num_ctx=num_ctx,
        timeout=timeout,
        temperature=temperature,
        keep_alive=keep_alive,
        author_voice_pack=author_voice_pack,
        voice_match_mode=voice_match_mode,
        backend="ollama",
        story_id=story_id,
    )

    result = soft_edit_stiff_paragraphs_only(current, **base_kwargs)
    steps.append(f"stiff_paragraphs:{result.get('status')}")
    if result.get("status") == "ok" and result.get("text"):
        current = str(result["text"])
    elif (
        result.get("status") == "skip"
        and not style_debt_issues(current, genre=genre)
        and not force
    ):
        result = {
            "status": "ok",
            "text": current,
            "edit_ratio": 0.0,
            "length_ratio": 1.0,
            "soft_corr": mop_corr,
            "escalate_steps": steps,
            "style_debt": [],
        }
        return result

    debt = style_debt_issues(current, genre=genre)
    if debt or force:
        chapter_res = soft_edit_chapter_text(current, **base_kwargs)
        steps.append(f"chapter_ollama:{chapter_res.get('status')}")
        if chapter_res.get("status") == "ok" and chapter_res.get("text"):
            current = str(chapter_res["text"])
            result = chapter_res
        elif force and chapter_res.get("text"):
            cand = str(chapter_res["text"])
            # Recover force rejects: dedupe loop artifacts then colder rewrite.
            try:
                from check_translation_quality import dedupe_polished_repeats

                cleaned, n_dup = dedupe_polished_repeats(cand)
            except Exception:
                cleaned, n_dup = cand, 0
            if n_dup:
                steps.append(f"dedupe:{n_dup}")
                cand = cleaned
            ratio_c = token_edit_ratio(polished, cand)
            regress_c = soft_edit_quality_regressions(polished, cand, genre=genre)
            if ratio_c <= max_edit_ratio and not regress_c:
                current = cand
                result = {
                    **chapter_res,
                    "status": "ok",
                    "text": cand,
                    "edit_ratio": round(ratio_c, 4),
                    "reason": "force_recovered_dedupe",
                }
                steps.append("chapter_ollama:recovered_dedupe")
            else:
                cold = soft_edit_chapter_text(
                    current,
                    **{**base_kwargs, "temperature": max(0.05, temperature * 0.45)},
                )
                steps.append(f"chapter_ollama_cold:{cold.get('status')}")
                if cold.get("status") == "ok" and cold.get("text"):
                    current = str(cold["text"])
                    result = cold
                else:
                    # Last resort for force: keep cold/dedupe candidate if ratio OK and
                    # only soft repeated_content remains (mop already tried).
                    alt = str(cold.get("text") or cand)
                    try:
                        from check_translation_quality import dedupe_polished_repeats

                        alt, n2 = dedupe_polished_repeats(alt)
                        if n2:
                            steps.append(f"dedupe2:{n2}")
                    except Exception:
                        pass
                    ratio_a = token_edit_ratio(polished, alt)
                    regress_a = soft_edit_quality_regressions(polished, alt, genre=genre)
                    soft_only = bool(regress_a) and all(
                        "repeated_content" in r or r.startswith("new_blocking:repeated_content")
                        for r in regress_a
                    )
                    if ratio_a <= max_edit_ratio and (not regress_a or soft_only):
                        if soft_only:
                            steps.append("force_allow:repeated_content_soft")
                        current = alt
                        result = {
                            "status": "ok",
                            "text": alt,
                            "edit_ratio": round(ratio_a, 4),
                            "length_ratio": round(length_ratio(polished, alt), 3),
                            "reason": "force_accept_soft_regression",
                        }
                    elif _env_truthy("SOFT_EDIT_PROSE_SOFTEN"):
                        # Chapter soft-edit often line_drops; keep baseline for VR fallback.
                        steps.append(
                            "chapter_reject_continue_vr:"
                            + ",".join((regress_a or ["no_regress"])[:3])
                        )
                        current = polished
                        result = {
                            "status": "ok",
                            "text": polished,
                            "edit_ratio": 0.0,
                            "length_ratio": 1.0,
                            "reason": "chapter_failed_try_vr",
                        }
                    else:
                        result = {
                            **chapter_res,
                            "escalate_steps": steps,
                            "style_debt": debt,
                            "text": alt,
                        }
                        return result
        debt = style_debt_issues(current, genre=genre)

    # Prose soften: model often returns near-no-op (~1% edit). Hot-retry once.
    min_edit = 0.0
    env_min = (os.environ.get("SOFT_EDIT_MIN_EDIT_RATIO") or "").strip()
    if env_min:
        try:
            min_edit = float(env_min)
        except ValueError:
            min_edit = 0.0
    elif _env_truthy("SOFT_EDIT_PROSE_SOFTEN"):
        min_edit = 0.08
    if force and min_edit > 0:
        er_now = float(result.get("edit_ratio") or token_edit_ratio(polished, current))
        if er_now < min_edit:
            hot = soft_edit_chapter_text(
                current,
                **{
                    **base_kwargs,
                    "temperature": min(0.55, max(temperature, 0.2) + 0.28),
                },
            )
            steps.append(f"chapter_min_edit_hot:{hot.get('status')}")
            accepted = False
            if hot.get("status") == "ok" and hot.get("text"):
                cand = str(hot["text"])
                er_hot = token_edit_ratio(polished, cand)
                regress_h = soft_edit_quality_regressions(polished, cand, genre=genre)
                if (
                    er_hot >= min_edit
                    and er_hot <= max_edit_ratio
                    and not regress_h
                ):
                    current = cand
                    result = {
                        **hot,
                        "status": "ok",
                        "text": cand,
                        "edit_ratio": round(er_hot, 4),
                        "reason": "min_edit_hot_retry",
                    }
                    steps.append(f"min_edit_ok:{er_hot:.3f}")
                    accepted = True
                else:
                    steps.append(
                        f"min_edit_keep:{er_now:.3f}->hot={er_hot:.3f}"
                        + (f":regress={regress_h[:2]}" if regress_h else "")
                    )
            # Echo / no-op: fall back to segment voice rewriter (stronger rewrite).
            if not accepted and _env_truthy("SOFT_EDIT_PROSE_SOFTEN"):
                try:
                    from novel_translation.voice_rewriter import rewrite_chapter_text

                    vr_cap = min(0.65, max(max_edit_ratio, 0.45))
                    rewritten, vr_warn = rewrite_chapter_text(
                        current,
                        genre=genre,
                        story_id=story_id,
                        ollama_url=str(base_kwargs.get("ollama_url") or ""),
                        model=str(base_kwargs.get("model") or "qwen3:14b"),
                        timeout=max(int(base_kwargs.get("timeout") or 300), 600),
                        num_ctx=int(base_kwargs.get("num_ctx") or 8192),
                        temperature=max(0.28, float(base_kwargs.get("temperature") or 0.2)),
                        keep_alive=str(base_kwargs.get("keep_alive") or "10m"),
                        max_edit_ratio=vr_cap,
                        author_voice_block=voice_brief,
                    )
                    er_vr = token_edit_ratio(polished, rewritten or "")
                    regress_vr = soft_edit_quality_regressions(
                        polished, rewritten or "", genre=genre
                    )
                    steps.append(
                        f"voice_rewrite_fallback:er={er_vr:.3f}"
                        + (f":warn={vr_warn[:2]}" if vr_warn else "")
                    )
                    vr_floor = min(min_edit, 0.03)
                    if (
                        rewritten
                        and er_vr >= vr_floor
                        and er_vr <= max(max_edit_ratio, vr_cap)
                        and not regress_vr
                    ):
                        current = rewritten
                        result = {
                            "status": "ok",
                            "text": rewritten,
                            "edit_ratio": round(er_vr, 4),
                            "length_ratio": round(length_ratio(polished, rewritten), 3),
                            "reason": "voice_rewrite_fallback",
                        }
                        steps.append(f"min_edit_vr_ok:{er_vr:.3f}")
                    elif rewritten:
                        steps.append(
                            f"min_edit_vr_reject:er={er_vr:.3f}"
                            f" floor={vr_floor:.3f}"
                            + (f":regress={regress_vr[:2]}" if regress_vr else "")
                        )
                except Exception as exc:  # noqa: BLE001
                    steps.append(f"voice_rewrite_fallback:err:{type(exc).__name__}")
            debt = style_debt_issues(current, genre=genre)

    use_gemini = has_gemini_free() if allow_gemini is None else bool(allow_gemini and has_gemini_free())
    if use_gemini and (debt or force):
        gem_kwargs = {**base_kwargs, "backend": "gemini"}
        gem = soft_edit_chapter_text(current, **gem_kwargs)
        steps.append(f"chapter_gemini:{gem.get('status')}")
        if gem.get("status") == "ok" and gem.get("text"):
            current = str(gem["text"])
            result = gem
            debt = style_debt_issues(current, genre=genre)
        elif gem.get("text") and gem.get("status") == "reject":
            # Keep candidate only if debt drops and soft_edit gate would accept later.
            cand = str(gem["text"])
            if force or len(style_debt_issues(cand, genre=genre)) < len(debt or []):
                if token_edit_ratio(polished, cand) <= max_edit_ratio:
                    current = cand
                    result = {**gem, "status": "ok", "reason": "gemini_accept_candidate"}
                    debt = style_debt_issues(current, genre=genre)

    if debt and os.environ.get("SOFT_EDIT_IMPROVE", "").strip() in ("1", "true", "yes"):
        # One colder local retry after optional pack grow (surfaces appended elsewhere).
        cold = soft_edit_chapter_text(
            current,
            **{**base_kwargs, "temperature": max(0.05, temperature * 0.5)},
        )
        steps.append(f"chapter_retry:{cold.get('status')}")
        if cold.get("status") == "ok" and cold.get("text"):
            current = str(cold["text"])
            result = cold
            debt = style_debt_issues(current, genre=genre)

    # Final mop + assemble
    current, corr2 = apply_post_polish_deterministic_fixes(
        current, genre=genre, story_id=story_id
    )
    if corr2:
        steps.append("mop_final:" + ",".join(corr2.keys()))
    ratio = token_edit_ratio(polished, current)
    lr = length_ratio(polished, current)
    if (
        force
        and _env_truthy("SOFT_EDIT_PROSE_SOFTEN")
        and ratio < 0.02
        and not (corr2 or mop_corr)
    ):
        return {
            "status": "reject",
            "reason": "noop_echo",
            "edit_ratio": round(ratio, 4),
            "length_ratio": round(lr, 3),
            "text": current,
            "escalate_steps": steps,
            "style_debt": debt,
            "soft_corr": {**(mop_corr or {}), **(corr2 or {})},
        }
    if ratio > max_edit_ratio:
        return {
            "status": "reject",
            "reason": "edit_ratio_exceeded",
            "edit_ratio": round(ratio, 4),
            "max_edit_ratio": max_edit_ratio,
            "length_ratio": round(lr, 3),
            "text": current,
            "escalate_steps": steps,
            "style_debt": debt,
            "soft_corr": {**(mop_corr or {}), **(corr2 or {})},
        }
    regress = soft_edit_quality_regressions(polished, current, genre=genre)
    if regress:
        return {
            "status": "reject",
            "reason": "quality_regression:" + ",".join(regress[:4]),
            "edit_ratio": round(ratio, 4),
            "length_ratio": round(lr, 3),
            "text": current,
            "escalate_steps": steps,
            "style_debt": debt,
            "regressions": regress,
        }
    out = {
        "status": "ok" if not debt else "ok",
        "text": current,
        "edit_ratio": round(ratio, 4),
        "length_ratio": round(lr, 3),
        "escalate_steps": steps,
        "style_debt": debt,
        "soft_corr": {**(mop_corr or {}), **(corr2 or {})},
        "still_stiff": bool(debt),
    }
    return apply_voice_match_gate(
        out,
        before=polished,
        after=current,
        pack=author_voice_pack,
        genre=genre,
        mode=voice_match_mode,
    )


def ensure_and_persist_author_voice(
    *,
    story_id: str,
    title: str,
    raw_by_chapter: dict[int, str],
    meta: dict[str, Any],
    force: bool = False,
) -> tuple[dict[str, Any], dict[str, Any], bool]:
    """Build author_voice if needed and always persist metadata (not polished text).

    Returns (pack, updated_meta, built_new). Persists even when polished overwrite
    is false — Phase A metadata must land for later polish inject.
    """
    pack, built = load_or_build_author_voice(
        story_id=story_id,
        title=title,
        raw_by_chapter=raw_by_chapter,
        existing_meta=meta,
        force=force,
    )
    updated = {**meta, "author_voice": pack, "voice_brief": author_voice_as_brief(pack)}
    if built:
        persist_author_voice(story_id, pack)
    return pack, updated, built


def process_soft_edit_for_chapter(
    chapter_id: str,
    *,
    overwrite: bool = False,
    model: str = "",
    ollama_url: str = "http://127.0.0.1:11434",
    max_edit_ratio: float = 0.10,
    num_ctx: int = 8192,
    timeout: int = 600,
    temperature: float = 0.3,
    keep_alive: str = "10m",
    retry_colder: bool = True,
    export_dir: str = "",
    genre_override: str = "",
    fingerprint: str = "",
    voice_match_mode: str = "warn",
    edit_mode: str = "stiff_paragraphs",
    require_stiff_drop: bool | None = None,
    auto_apply_on_gate: bool = False,
    escalate: bool = False,
    force_chapter: bool | None = None,
) -> dict[str, Any]:
    """Worker/CLI helper for one chapter. Default never writes polished to DB.

    Result ``outcome`` is one of:
      exported_no_write | rejected_no_write | written | skip
    Never marks chapter quality as passed.
    """
    from story_db.story_pipeline_db.db import connect
    from story_pipeline_db.repository import (
        update_chapter_polished_if_unchanged,
        update_story_metadata,
    )
    from story_quality_common import resolve_genre

    with connect() as conn:
        row = conn.execute(
            """
            SELECT c.id AS chapter_id, c.chapter_number, c.story_id,
                   coalesce(c.raw_text_content, '') AS raw_text,
                   coalesce(c.polished_text_content, '') AS polished_text,
                   s.title, s.metadata, s.language,
                   src.code AS source_code
            FROM chapters c
            JOIN stories s ON s.id = c.story_id
            JOIN sources src ON src.id = s.source_id
            WHERE c.id = %s
            """,
            (chapter_id,),
        ).fetchone()
    if row is None:
        return {"outcome": "skip", "status": "skip", "reason": "chapter_not_found", "ok": False}

    story = {
        "id": str(row["story_id"]),
        "title": row.get("title"),
        "metadata": row.get("metadata") or {},
        "language": row.get("language"),
        "source_code": row.get("source_code"),
    }
    genre = (genre_override or "").strip() or resolve_genre(story)
    polished = str(row["polished_text"] or "")
    ch = int(row["chapter_number"] or 0)
    story_id = str(row["story_id"])
    model = (
        model
        or os.environ.get("SOFT_EDIT_MODEL")
        or os.environ.get("POLISH_VI_MODEL")
        or "qwen3:14b"
    ).strip()
    meta = dict(story.get("metadata") or {})
    mode = (edit_mode or "stiff_paragraphs").strip() or "stiff_paragraphs"
    if escalate or os.environ.get("SOFT_EDIT_ESCALATE", "").strip() in ("1", "true", "yes"):
        mode = "escalate"
    # prose_soften: reading-voice rewrite with higher budget + chapter pass
    prose_mode = mode == "prose_soften"
    if prose_mode:
        os.environ["SOFT_EDIT_PROSE_SOFTEN"] = "1"
        os.environ["SOFT_EDIT_FORCE_CHAPTER"] = "1"
        if max_edit_ratio < 0.15:
            max_edit_ratio = float(os.environ.get("SOFT_EDIT_PROSE_RATIO", "0.20"))
        mode = "escalate"
    stiff_before = count_stiff_hits(polished)
    need_stiff_drop = (
        bool(require_stiff_drop)
        if require_stiff_drop is not None
        else bool(auto_apply_on_gate and stiff_before > 0)
    )

    # Ensure author_voice from ch1–5 raw (or existing metadata).
    raw_map: dict[int, str] = {}
    if int(row["chapter_number"] or 0):
        raw_map[int(row["chapter_number"])] = str(row["raw_text"] or "")
    if not author_voice_prompt_block(meta):
        with connect() as conn:
            extra = conn.execute(
                """
                SELECT chapter_number, coalesce(raw_text_content,'') AS raw_text
                FROM chapters
                WHERE story_id = %s AND chapter_number BETWEEN 1 AND 5
                ORDER BY chapter_number
                """,
                (story_id,),
            ).fetchall()
        for er in extra:
            raw_map[int(er["chapter_number"])] = er["raw_text"]
        _pack, meta, _built = ensure_and_persist_author_voice(
            story_id=story_id,
            title=str(story.get("title") or ""),
            raw_by_chapter=raw_map,
            meta=meta,
            force=False,
        )

    vtext = author_voice_prompt_block(meta) or voice_brief_text(meta)
    vsha = author_voice_sha(meta) or voice_brief_sha(meta)
    av_pack = meta.get("author_voice") if isinstance(meta.get("author_voice"), dict) else None
    vm_mode = (voice_match_mode or os.environ.get("VOICE_MATCH_MODE") or "warn").strip().lower()

    fp = fingerprint or soft_edit_fingerprint(
        chapter_id=chapter_id,
        polished=polished,
        model=model,
        max_edit_ratio=max_edit_ratio,
        voice_sha=vsha,
        mode="prose_soften" if prose_mode else mode,
    )
    before_sha = sha256_text(polished)

    run_kwargs = dict(
        genre=genre,
        voice_brief=vtext,
        model=model,
        ollama_url=ollama_url,
        max_edit_ratio=max_edit_ratio,
        num_ctx=num_ctx,
        timeout=timeout,
        temperature=temperature,
        keep_alive=keep_alive,
        author_voice_pack=av_pack,
        voice_match_mode=vm_mode,
        story_id=story_id,
    )
    if mode == "escalate":
        fc = (
            bool(force_chapter)
            if force_chapter is not None
            else _env_truthy("SOFT_EDIT_FORCE_CHAPTER")
        )
        result = escalate_soft_edit_text(polished, force_chapter=fc, **run_kwargs)
    elif mode == "voice_rewrite":
        from difflib import SequenceMatcher

        from novel_translation.voice_rewriter import rewrite_chapter_text

        entities: list[Any] = []
        try:
            from entity_placeholders import entity_placeholders_enabled, load_entities

            if entity_placeholders_enabled():
                entities = load_entities(genre=genre, story_id=story_id)
        except Exception:
            entities = []

        rewritten, vr_warn = rewrite_chapter_text(
            polished,
            genre=genre,
            story_id=story_id,
            entities=entities or None,
            ollama_url=ollama_url,
            model=model,
            timeout=max(timeout, 600),
            num_ctx=num_ctx,
            temperature=max(0.22, temperature),
            keep_alive=keep_alive,
            max_edit_ratio=max(max_edit_ratio, 0.25),
            author_voice_block=vtext,
        )
        edit_ratio = 1.0 - SequenceMatcher(None, polished, rewritten).ratio()
        status = "ok" if rewritten.strip() and rewritten != polished else "skip"
        if edit_ratio > max(max_edit_ratio, 0.25):
            status = "reject"
            rewritten = polished
            edit_ratio = 0.0
        result = {
            "status": status,
            "text": rewritten,
            "edit_ratio": round(edit_ratio, 4),
            "voice_rewrite_warnings": vr_warn,
            "reason": "" if status == "ok" else "voice_rewrite_no_change_or_over_ratio",
        }
    elif mode == "stiff_paragraphs":
        result = soft_edit_stiff_paragraphs_only(polished, **run_kwargs)
    else:
        result = soft_edit_chapter_text(polished, **run_kwargs)
    # Optional colder retry once on reject — match CLI (skip for escalate; self-retries).
    if mode != "escalate" and result.get("status") == "reject" and retry_colder:
        colder_kwargs = {**run_kwargs, "temperature": max(0.05, temperature * 0.5)}
        if mode == "stiff_paragraphs":
            colder = soft_edit_stiff_paragraphs_only(polished, **colder_kwargs)
        else:
            colder = soft_edit_chapter_text(polished, **colder_kwargs)
        colder["retried_colder"] = True
        if colder.get("status") == "ok" or (
            float(colder.get("edit_ratio") or 1) < float(result.get("edit_ratio") or 1)
        ):
            result = colder

    after = str(result.get("text") or "")
    stiff_after = count_stiff_hits(after) if after else None
    gate = auto_gate_soft_edit_result(
        result,
        stiff_before=stiff_before,
        stiff_after=stiff_after,
        require_stiff_drop=need_stiff_drop,
    )
    result["auto_gate"] = gate
    result["stiff_hits_before"] = stiff_before
    result["stiff_hits_after"] = stiff_after
    result["edit_mode"] = mode

    out_dir = resolve_export_dir(export_dir, story_id)
    export_chapter_preview(
        out_dir,
        chapter_number=ch,
        before=polished,
        after=after,
        stats={
            "status": result.get("status"),
            "reason": result.get("reason"),
            "edit_ratio": result.get("edit_ratio"),
            "fingerprint": fp,
            "overwrite": bool(overwrite),
            "before_sha256": before_sha,
            "after_sha256": sha256_text(after),
            "voice_match": result.get("voice_match"),
            "voice_match_warnings": result.get("voice_match_warnings"),
            "auto_gate": gate,
            "stiff_hits_before": stiff_before,
            "stiff_hits_after": stiff_after,
            "edit_mode": mode,
        },
    )

    status = str(result.get("status") or "skip")
    write_ok = bool(overwrite) and status == "ok" and bool(gate.get("write_ok"))
    if write_ok:
        # Atomic stale-content guard: UPDATE … WHERE polished still equals baseline.
        row = update_chapter_polished_if_unchanged(
            chapter_id,
            expected_polished_text=polished,
            polished_text_content=str(result["text"]),
            clear_audio=True,
        )
        if row is None:
            write_ok = False
            overwrite = False
            result["reason"] = "stale_polished_content"
            result["stale"] = True
            gate = {
                **gate,
                "write_ok": False,
                "decision": "reject",
                "reason": "stale_polished_content",
            }
            result["auto_gate"] = gate
        else:
            try:
                _clear_reader_formatted(chapter_id)
            except Exception:  # noqa: BLE001
                pass
            try:
                meta = dict(story.get("metadata") or {})
                soft_meta = dict(meta.get("soft_edit") or {})
                applied = dict(soft_meta.get("applied") or {})
                applied[chapter_id] = {
                    "hash": fp,
                    "edit_ratio": result.get("edit_ratio"),
                    "chapter_number": ch,
                    "model": model,
                }
                update_story_metadata(story_id, {"soft_edit": {"version": 1, "applied": applied}})
            except Exception:  # noqa: BLE001
                pass
    if write_ok:
        outcome = "written"
    elif result.get("stale"):
        outcome = "stale_no_write"
        status = "reject"
    elif status == "ok" and overwrite and not gate.get("write_ok"):
        outcome = "exported_no_write"
        result["reason"] = gate.get("reason") or "auto_gate_hold"
    elif status == "ok":
        outcome = "exported_no_write"
    elif status == "reject":
        outcome = "rejected_no_write"
    else:
        outcome = "skip"

    return {
        "ok": True,
        "outcome": outcome,
        "status": status,
        "action": "soft_edit",
        "chapter_id": chapter_id,
        "chapter_number": ch,
        "story_id": story_id,
        "fingerprint": fp,
        "export_dir": str(out_dir),
        "overwrite": bool(overwrite),
        "edit_ratio": result.get("edit_ratio"),
        "quality_unchanged": True,  # never flip to passed from dry-run
        "db_written": outcome == "written",
        "reason": result.get("reason") or (gate.get("reason") if outcome != "written" else None),
        "voice_match": result.get("voice_match"),
        "voice_match_warnings": result.get("voice_match_warnings"),
        "auto_gate": gate,
        "stiff_hits_before": stiff_before,
        "stiff_hits_after": stiff_after,
        "edit_mode": mode,
        "auto_apply_on_gate": bool(auto_apply_on_gate),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--story-id", required=True)
    parser.add_argument("--from-chapter", type=int, default=1)
    parser.add_argument("--to-chapter", type=int, default=3)
    parser.add_argument("--overwrite", action="store_true", help="Write polished_text_content (default: dry-run).")
    parser.add_argument("--dry-run", action="store_true", help="Force no-write (default behavior).")
    parser.add_argument(
        "--max-edit-ratio",
        type=float,
        default=None,
        help="Token edit cap (default 0.10; korean_cultivation* default 0.15 for DocLN-style soften).",
    )
    parser.add_argument("--ensure-voice-brief", action="store_true", help="Build/store author_voice (+ voice_brief sync) from raw if missing.")
    parser.add_argument("--refresh-voice-brief", action="store_true", help="Rebuild author_voice even if present.")
    parser.add_argument(
        "--ensure-author-voice",
        action="store_true",
        help="Alias of --ensure-voice-brief (author_voice pack).",
    )
    parser.add_argument(
        "--refresh-author-voice",
        action="store_true",
        help="Alias of --refresh-voice-brief.",
    )
    parser.add_argument("--genre", default="korean_cultivation")
    parser.add_argument(
        "--vi-model",
        default=os.environ.get("SOFT_EDIT_MODEL")
        or os.environ.get("POLISH_VI_MODEL")
        or "qwen3:14b",
        help="Soft-edit model (default SOFT_EDIT_MODEL / POLISH_VI_MODEL / qwen3:14b).",
    )
    parser.add_argument(
        "--edit-mode",
        choices=("chapter", "stiff_paragraphs", "escalate", "prose_soften"),
        default="stiff_paragraphs",
        help="stiff_paragraphs (default), chapter, escalate, or prose_soften (giọng văn khi đọc).",
    )
    parser.add_argument(
        "--escalate",
        action="store_true",
        help="Alias for --edit-mode escalate (DocLN beat path).",
    )
    parser.add_argument(
        "--force-chapter",
        action="store_true",
        help="With escalate: always run chapter soft-edit even when soft-gate debt is empty "
        "(DocLN pairwise beat). Env: SOFT_EDIT_FORCE_CHAPTER=1.",
    )
    parser.add_argument(
        "--chapters",
        default="",
        help="Only process these chapters within --from/--to (e.g. 2,3,5,7-13,15-20).",
    )
    parser.add_argument("--ollama-url", default=os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434"))
    parser.add_argument("--num-ctx", type=int, default=8192)
    parser.add_argument("--timeout", type=int, default=300)
    parser.add_argument("--temperature", type=float, default=0.2)
    parser.add_argument("--keep-alive", default="10m")
    parser.add_argument("--force", action="store_true", help="Ignore idempotency hash skip.")
    parser.add_argument(
        "--export-dir",
        default="",
        help="Write before/after + diff_stats per chapter (default: /tmp/soft_edit_<story>_<ts>).",
    )
    parser.add_argument(
        "--no-export",
        action="store_true",
        help="Skip side-by-side export (not recommended for human gate).",
    )
    parser.add_argument(
        "--retry-colder",
        action="store_true",
        help="On reject, retry once at temperature*0.5 (still enforce max-edit-ratio; never auto-raise cap).",
    )
    parser.add_argument(
        "--voice-match-mode",
        choices=("warn", "block"),
        default=os.environ.get("VOICE_MATCH_MODE", "warn"),
        help="Phase C gate: warn (default) or block soft-edit write when confidence>=medium and rhythm regresses.",
    )
    args = parser.parse_args(argv)
    if args.max_edit_ratio is None:
        # DocLN-style soft-edit needs slightly more room on cultivation prose.
        genre_l = (args.genre or "").lower()
        default_ratio = "0.15" if "korean_cultivation" in genre_l else "0.10"
        args.max_edit_ratio = float(os.environ.get("SOFT_EDIT_MAX_EDIT_RATIO", default_ratio))
    if args.escalate:
        args.edit_mode = "escalate"
    if args.edit_mode == "prose_soften":
        os.environ["SOFT_EDIT_PROSE_SOFTEN"] = "1"
        os.environ["SOFT_EDIT_FORCE_CHAPTER"] = "1"
        args.force_chapter = True
        args.edit_mode = "escalate"
        if args.max_edit_ratio < 0.15:
            args.max_edit_ratio = float(os.environ.get("SOFT_EDIT_PROSE_RATIO", "0.20"))
    if args.force_chapter:
        os.environ["SOFT_EDIT_FORCE_CHAPTER"] = "1"

    write = bool(args.overwrite) and not args.dry_run
    story, rows = _load_story_chapters(args.story_id, args.from_chapter, args.to_chapter)
    if args.chapters.strip():
        want = set(parse_chapter_spec(args.chapters))
        rows = [r for r in rows if int(r.get("chapter_number") or 0) in want]
        print(f"[CHAPTERS] filter={sorted(want)} matched={len(rows)}")
        if not rows:
            print("[ERROR] --chapters matched zero chapters in range", file=sys.stderr)
            return 2
    meta = story.get("metadata") or {}
    if isinstance(meta, str):
        meta = json.loads(meta)

    export_dir: Path | None = None
    if not args.no_export:
        export_dir = resolve_export_dir(args.export_dir, args.story_id)
        export_dir.mkdir(parents=True, exist_ok=True)
        print(f"[EXPORT] {export_dir}")

    # DB non-mutation proof (Codex): polished sha before run.
    polished_sha_before = {str(r["chapter_id"]): sha256_text(r["polished_text"] or "") for r in rows}

    raw_map = {int(r["chapter_number"]): r["raw_text"] for r in rows}
    ensure_voice = bool(
        args.ensure_voice_brief
        or args.refresh_voice_brief
        or getattr(args, "ensure_author_voice", False)
        or getattr(args, "refresh_author_voice", False)
        or not author_voice_prompt_block(meta)
    )
    refresh_voice = bool(args.refresh_voice_brief or getattr(args, "refresh_author_voice", False))
    # Prefer raw from early chapters; if range starts later, still try 1-5 for voice pack
    if ensure_voice:
        if not raw_map or max(raw_map) < 5 or min(raw_map.keys(), default=99) > 1:
            from story_pipeline_db.db import connect

            with connect() as conn:
                extra = conn.execute(
                    """
                    SELECT chapter_number, coalesce(raw_text_content,'') AS raw_text
                    FROM chapters
                    WHERE story_id = %s AND chapter_number BETWEEN 1 AND 5
                    ORDER BY chapter_number
                    """,
                    (args.story_id,),
                ).fetchall()
            for er in extra:
                raw_map[int(er["chapter_number"])] = er["raw_text"]

        pack, meta, built = ensure_and_persist_author_voice(
            story_id=args.story_id,
            title=str(story.get("title") or ""),
            raw_by_chapter=raw_map,
            meta=meta,
            force=refresh_voice,
        )
        if built:
            print(
                f"[AUTHOR_VOICE] stored version={pack.get('version')} "
                f"ngrams={len(pack.get('ngrams') or [])} "
                f"(metadata only; polished overwrite={write})"
            )
        else:
            print("[AUTHOR_VOICE] reused from metadata")

    voice = author_voice_prompt_block(meta) or voice_brief_text(meta)
    vsha = author_voice_sha(meta) or voice_brief_sha(meta)
    applied = dict((meta.get("soft_edit") or {}).get("applied") or {})

    summary: list[dict[str, Any]] = []
    for row in rows:
        ch = int(row["chapter_number"])
        cid = str(row["chapter_id"])
        polished = row["polished_text"] or ""
        fp = soft_edit_fingerprint(
            chapter_id=cid,
            polished=polished,
            model=args.vi_model,
            max_edit_ratio=args.max_edit_ratio,
            voice_sha=vsha,
        )
        if not args.force and applied.get(cid, {}).get("hash") == fp:
            print(f"[SKIP] ch{ch} idempotent hash match")
            item = {"chapter": ch, "status": "skip", "reason": "idempotent"}
            if export_dir is not None:
                export_chapter_preview(
                    export_dir,
                    chapter_number=ch,
                    before=polished,
                    after=polished,
                    stats={**item, "before_sha256": sha256_text(polished)},
                )
            summary.append(item)
            continue

        print(f"[SOFT_EDIT] ch{ch} mode={args.edit_mode} → {args.vi_model} chars={len(polished)}")
        t0 = time.time()
        av_pack = meta.get("author_voice") if isinstance(meta.get("author_voice"), dict) else None

        def _run_once(temperature: float) -> dict[str, Any]:
            kwargs = dict(
                genre=args.genre,
                voice_brief=voice,
                model=args.vi_model,
                ollama_url=args.ollama_url,
                max_edit_ratio=args.max_edit_ratio,
                num_ctx=args.num_ctx,
                timeout=args.timeout,
                temperature=temperature,
                keep_alive=args.keep_alive,
                author_voice_pack=av_pack,
                voice_match_mode=args.voice_match_mode,
                story_id=args.story_id,
            )
            if args.edit_mode == "escalate":
                return escalate_soft_edit_text(
                    polished,
                    force_chapter=bool(args.force_chapter) or _env_truthy("SOFT_EDIT_FORCE_CHAPTER"),
                    **kwargs,
                )
            if args.edit_mode == "stiff_paragraphs":
                return soft_edit_stiff_paragraphs_only(polished, **kwargs)
            return soft_edit_chapter_text(polished, **kwargs)

        try:
            result = _run_once(args.temperature)
            if (
                args.edit_mode != "escalate"
                and result.get("status") == "reject"
                and args.retry_colder
            ):
                cold = max(0.05, float(args.temperature) * 0.5)
                print(f"[RETRY_COLDER] ch{ch} temperature={cold}")
                result = _run_once(cold)
                result["retried_colder"] = True
            gate = auto_gate_soft_edit_result(result)
            result["auto_gate"] = gate
            if result.get("escalate_steps"):
                print(f"[ESCALATE] ch{ch} steps={result.get('escalate_steps')} debt={result.get('style_debt')}")
        except Exception as exc:  # noqa: BLE001
            print(f"[ERROR] ch{ch} {type(exc).__name__}: {exc}")
            summary.append({"chapter": ch, "status": "error", "reason": str(exc)})
            continue
        elapsed = round(time.time() - t0, 1)
        result["chapter"] = ch
        result["elapsed_s"] = elapsed
        result["before_sha256"] = sha256_text(polished)
        result["after_sha256"] = sha256_text(result.get("text") or "")
        print(
            f"[{result['status'].upper()}] ch{ch} edit_ratio={result.get('edit_ratio')} "
            f"length_ratio={result.get('length_ratio')} elapsed={elapsed}s "
            f"reason={result.get('reason', '')}"
            + (
                f" voice_match={((result.get('voice_match') or {}).get('score'))}"
                f" conf={((result.get('voice_match') or {}).get('confidence'))}"
                if result.get("voice_match")
                else ""
            )
            + (
                f" WARN={','.join(result.get('voice_match_warnings') or [])}"
                if result.get("voice_match_warnings")
                else ""
            )
        )

        if export_dir is not None:
            export_chapter_preview(
                export_dir,
                chapter_number=ch,
                before=polished,
                after=str(result.get("text") or ""),
                stats={
                    k: result.get(k)
                    for k in (
                        "status",
                        "reason",
                        "edit_ratio",
                        "length_ratio",
                        "max_edit_ratio",
                        "chunks",
                        "elapsed_s",
                        "retried_colder",
                        "before_sha256",
                        "after_sha256",
                        "soft_corr",
                        "voice_match",
                        "voice_match_warnings",
                        "auto_gate",
                    )
                    if k in result or result.get(k) is not None
                },
            )
            print(f"[EXPORT] ch{ch} → {export_dir / f'ch{ch:04d}'}")

        # Reject never writes. OK writes only with --overwrite AND auto_gate pass.
        gate = result.get("auto_gate") or auto_gate_soft_edit_result(result)
        if result["status"] == "ok" and write and gate.get("write_ok"):
            from story_pipeline_db.repository import (
                update_chapter_polished_if_unchanged,
                update_story_metadata,
            )

            row = update_chapter_polished_if_unchanged(
                cid,
                expected_polished_text=polished,
                polished_text_content=str(result["text"]),
                clear_audio=True,
            )
            if row is None:
                result["db_written"] = False
                result["stale"] = True
                result["reason"] = "stale_polished_content"
                print(f"[STALE] ch{ch} polished changed since edit start — skip write")
            else:
                try:
                    _clear_reader_formatted(cid)
                except Exception as exc:  # noqa: BLE001
                    print(f"[WARN] clear reader_formatted: {exc}")
                applied[cid] = {
                    "hash": fp,
                    "edit_ratio": result.get("edit_ratio"),
                    "chapter_number": ch,
                    "model": args.vi_model,
                }
                update_story_metadata(
                    args.story_id,
                    {"soft_edit": {"version": 1, "applied": applied}},
                )
                result["db_written"] = True
                print(f"[WRITE] ch{ch} polished updated")
        elif result["status"] == "ok" and write and not gate.get("write_ok"):
            result["db_written"] = False
            print(f"[GATE_BLOCK] ch{ch} not written: {gate.get('reason')}")
        elif result["status"] == "ok":
            result["db_written"] = False
            preview = (result.get("text") or "")[:180].replace("\n", " / ")
            print(f"[DRY] ch{ch} preview: {preview}")
        elif result["status"] == "reject":
            result["db_written"] = False
            print(f"[NO_WRITE] ch{ch} rejected — candidate exported only")
        else:
            result["db_written"] = False

        summary.append(result)

    # Re-read polished sha after run (must match before unless write).
    _, rows_after = _load_story_chapters(args.story_id, args.from_chapter, args.to_chapter)
    polished_sha_after = {str(r["chapter_id"]): sha256_text(r["polished_text"] or "") for r in rows_after}
    db_mutated = any(
        polished_sha_before.get(cid) != polished_sha_after.get(cid) for cid in polished_sha_before
    )
    if write:
        db_ok = True  # mutation expected for ok chapters
    else:
        db_ok = not db_mutated
        if db_mutated:
            print("[ERROR] DB polished mutated during dry-run — abort safety")
        else:
            print("[DB_PROOF] polished sha256 unchanged (dry-run)")

    report = {
        "ok": sum(1 for s in summary if s.get("status") == "ok"),
        "reject": sum(1 for s in summary if s.get("status") == "reject"),
        "total": len(summary),
        "write": write,
        "export_dir": str(export_dir) if export_dir else None,
        "db_polished_unchanged": (not db_mutated) if not write else None,
        "db_proof_ok": db_ok,
    }
    if export_dir is not None:
        (export_dir / "summary.json").write_text(
            json.dumps({"report": report, "chapters": summary}, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    print(json.dumps(report, ensure_ascii=False))
    if not db_ok:
        return 3
    return 0 if report["reject"] == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
