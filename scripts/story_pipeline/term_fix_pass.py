"""Lightweight Ollama pass: fix glossary terms and pronouns only — no full rewrite."""
from __future__ import annotations

import argparse
import re
import time
from pathlib import Path
from typing import Any

import requests

from genre_prompts import (
    filter_char_map_for_text,
    get_polish_genre_addendum,
    inject_char_map_into_system,
    inject_genre_into_system,
    load_char_map,
)
from ollama_context import log_prompt_eval, resolve_num_ctx, warn_pre_call_budget, with_think
from ollama_context import OllamaContextTracker
from polish_chapter_texts_ollama import (
    clean_for_audiobook_tts,
    has_editorial_noise,
    output_too_short,
    split_text,
)
from story_memory import (
    apply_seed_glossary_replacements,
    apply_story_memory_replacements_tracked,
    build_story_memory_prompt,
    find_story_memory_quality_issues,
    load_story_memory,
)

TERM_FIX_SYSTEM = """Bạn là biên tập viên chuyên thuật ngữ và xưng hô trong truyện dịch tiếng Việt.

Nhiệm vụ DUY NHẤT: sửa tên nhân vật, thuật ngữ glossary, và đại từ/xưng hô sai theo character map và glossary — KHÔNG viết lại câu, KHÔNG đổi văn phong, KHÔNG tóm tắt hay thêm nội dung.

Quy tắc:
- Chỉ thay từ sai → đúng theo glossary/char map
- Nhân vật trẻ / văn phòng: KHÔNG dùng Ông/Bà + tên (Ông Kim, Bà Kim, Ông Seo…) — đổi sang chức danh hoặc tên/anh/chị theo glossary
- korean_cultivation — xưng hô (ƯU TIÊN CAO):
  * Bạn / Hyung-nim / mentor–học trò / giảng bài / ra lệnh đồng đội / xin lỗi:
    gọi → cậu / anh / em / các cậu / mọi người ; tự xưng → tôi hoặc ta
    ĐỔI mày→cậu (hoặc anh/em nếu rõ tuổi), bọn mày→các cậu/mọi người, tao→tôi (xin lỗi/nói bình thường) hoặc ta (võ giả kiêu ngạo)
  * CHỈ GIỮ mày/tao khi lời thoại rõ ràng sỉ vả tục tĩu / côn đồ / kẻ địch thô lỗ đang chửi (vd: "Mày đồ khốn!")
  * Giữ nguyên "nhíu mày/cau mày" (lông mày). Sửa artifact "Mày mày"/"Tao tao"
- Giữ nguyên cấu trúc câu, dấu câu, đoạn văn
- Chỉ trả về văn bản đã sửa, không ghi chú, không markdown
"""

TERM_FIX_USER = """Sửa CHỈ thuật ngữ và xưng hô theo quy tắc trên. Giữ nguyên mọi câu khác.
Ưu tiên giảm mày/tao sai register (bạn/hyung/mentor/xin lỗi) — đừng bỏ sót.

{text}
"""

# Quality warnings term-fix can address (not structure/retranslate-class issues).
TERM_FIXABLE_ISSUE_PREFIXES = (
    "term/name drift",
    "term drift",
    "forbidden_term:",
    "wrong_pronoun:",
    "register drift",
    "dialogue register",
    "untranslated_slang:",
    "en_title_leak:",
    "stiff_calque:",
    "stiff_style:",
)

# Young-office honorific misuse (Mr./Ms. calqued as Ông/Bà).
_YOUNG_ONG_BA_RE = re.compile(
    r"\b(?:Ông|ông)\s+(?:Seo|Kim|Oh|Jeon|Kang)\b"
    r"|\b(?:Bà|bà)\s+Kim\b"
    r"|\bVương Hải Long\b"
    r"|\bTiến\s*[Ss]ĩ\s+Kim\b",
)


def is_term_fixable_issue(issue: str) -> bool:
    return any(str(issue).startswith(p) for p in TERM_FIXABLE_ISSUE_PREFIXES)


def issues_need_term_fix(issues: list[str]) -> bool:
    return any(is_term_fixable_issue(i) for i in issues)


def resolve_quality_genre(genre: str, char_map_file: str, *, story_id: str = "") -> str:
    """Align with check_translation_quality: char-map inference beats metadata genre."""
    if char_map_file:
        try:
            from genre_prompts import infer_genre_from_char_map

            inferred = infer_genre_from_char_map(load_char_map(char_map_file, story_id))
            if inferred:
                return inferred
        except Exception:  # noqa: BLE001
            pass
    return genre or ""


def _genres_for_term_fix(genre: str, quality_genre: str) -> list[str]:
    """Genres whose seed glossaries should be scanned for forbidden surfaces."""
    genres = [g for g in dict.fromkeys([quality_genre, genre]) if g]
    # Korean LN often uses Magic/Mana — western_fantasy seed catches Phép Thuật drift.
    if any(g in {"korean_cultivation", "western_fantasy", "tien_hiep", "huyen_huyen"} for g in genres):
        if "western_fantasy" not in genres:
            genres.append("western_fantasy")
    return genres


def collect_term_fix_issues(
    text: str,
    *,
    story_memory,
    genre: str,
    char_map_file: str = "",
    story_id: str = "",
    story_slug: str = "",
    story_memory_dir: str = "",
    quality_issues: list[str] | None = None,
) -> list[str]:
    """Union story-memory drift + term-fixable quality warnings."""
    if not (text or "").strip():
        return []
    issues: list[str] = []
    quality_genre = resolve_quality_genre(genre, char_map_file, story_id=story_id)
    genres = _genres_for_term_fix(genre, quality_genre)
    for g in genres:
        mem = story_memory
        if g != genre:
            mem = apply_seed_glossary_replacements(
                load_story_memory(
                    story_memory_dir=story_memory_dir,
                    story_id=story_id,
                    slug=story_slug,
                    char_map_file=char_map_file,
                ),
                g,
            )
        issues.extend(find_story_memory_quality_issues(text, mem, genre=g))
    if _YOUNG_ONG_BA_RE.search(text):
        issues.append(
            "register drift: `Ông/Bà + tên` (hoặc Vương Hải Long / Tiến sĩ Kim) "
            "với nhân vật trẻ — dùng chức danh hoặc tên theo glossary"
        )
    if quality_issues is not None:
        issues.extend(i for i in quality_issues if is_term_fixable_issue(i))
    else:
        try:
            from check_translation_quality import run_full_quality_check

            for g in dict.fromkeys([quality_genre, *genres]):
                blocking, warnings = run_full_quality_check(
                    text,
                    genre=g,
                    char_map=char_map_file,
                    story_id=story_id,
                    slug=story_slug,
                    story_memory_dir=story_memory_dir,
                )
                issues.extend(
                    i for i in (*blocking, *warnings) if is_term_fixable_issue(i)
                )
        except Exception:  # noqa: BLE001
            pass
    return list(dict.fromkeys(issues))


def needs_term_fix_pass(
    text: str,
    *,
    story_memory,
    genre: str,
    issue_limit: int = 1,
    char_map_file: str = "",
    story_id: str = "",
    story_slug: str = "",
    story_memory_dir: str = "",
    quality_issues: list[str] | None = None,
) -> bool:
    if not (text or "").strip():
        return False
    issues = collect_term_fix_issues(
        text,
        story_memory=story_memory,
        genre=genre,
        char_map_file=char_map_file,
        story_id=story_id,
        story_slug=story_slug,
        story_memory_dir=story_memory_dir,
        quality_issues=quality_issues,
    )
    return len(issues) >= issue_limit


def build_term_fix_messages(
    text: str,
    *,
    genre: str,
    char_map: str,
    story_memory_context: str,
    story_id: str = "",
    memory_dir: str = "",
) -> list[dict[str, str]]:
    addendum = get_polish_genre_addendum(genre)
    system = inject_genre_into_system(TERM_FIX_SYSTEM, addendum)
    focused = filter_char_map_for_text(char_map, text) if char_map else ""
    system = inject_char_map_into_system(system, focused)
    if story_memory_context:
        system += (
            "\n\n══════ GLOSSARY / THUẬT NGỮ (ƯU TIÊN CAO) ══════\n"
            f"{story_memory_context}"
        )
    try:
        from relation_pronoun_matrix import build_relation_prompt_block

        rel_block = build_relation_prompt_block(
            text=text,
            genre=genre,
            story_id=story_id,
            memory_dir=memory_dir or None,
        )
        if rel_block:
            system += f"\n\n{rel_block}"
    except ImportError:
        pass
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": TERM_FIX_USER.format(text=text)},
    ]


def call_term_fix_ollama(
    *,
    base_url: str,
    model: str,
    messages: list[dict[str, str]],
    num_ctx: int,
    timeout: int,
    retries: int,
    keep_alive: str,
    label: str,
    session: requests.Session | None = None,
    log=print,
    ctx_tracker: OllamaContextTracker | None = None,
) -> str:
    from translate_chapter_texts_ollama import clean_model_output

    url = base_url.rstrip("/") + "/api/chat"
    est_chars = sum(len(m.get("content", "")) for m in messages)
    warn_pre_call_budget(messages, num_ctx, label, log=log)
    send_messages = list(messages)
    if "qwen3" in model.lower():
        for i, msg in enumerate(send_messages):
            if msg.get("role") == "user":
                send_messages[i] = {**msg, "content": "/no_think\n\n" + msg["content"]}
                break
    payload: dict[str, Any] = {
        "model": model,
        "stream": False,
        "messages": send_messages,
        "options": {"temperature": 0.1, "num_ctx": num_ctx, "repeat_penalty": 1.05},
        "keep_alive": keep_alive,
    }
    payload = with_think(payload, False)
    last_error: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            client = session or requests
            log(f"[TERM_FIX] → {model} ({label}, attempt {attempt}/{retries})")
            response = client.post(url, json=payload, timeout=timeout)
            if response.status_code >= 400:
                raise RuntimeError(f"HTTP {response.status_code}: {response.text[:500]}")
            data = response.json()
            metrics = log_prompt_eval(data, num_ctx, label, estimated_chars=est_chars, log=log)
            if ctx_tracker is not None:
                ctx_tracker.record_term_fix(metrics)
            content = data.get("message", {}).get("content", "")
            if not content.strip():
                raise ValueError("Ollama trả về rỗng")
            return clean_model_output(content)
        except Exception as exc:
            last_error = exc
            log(f"[TERM_FIX WARN] {exc}")
            if attempt < retries:
                time.sleep(2)
    raise RuntimeError(f"term_fix failed after {retries} retries: {last_error}")


def run_term_fix_pass(
    text: str,
    args: argparse.Namespace,
    *,
    genre: str = "",
    char_map_file: str = "",
    story_id: str = "",
    story_slug: str = "",
    current_chapter: int = 0,
    source_text: str = "",
    log=print,
    ctx_tracker: OllamaContextTracker | None = None,
) -> str:
    """Run term/pronoun-only fix when story-memory QA still reports issues.

    Always applies deterministic glossary/char-map replacements first (cheap).
    Optionally applies EN↔VI term_alignment auto-fixes when source_text is given.
    LLM chunk pass runs only when issues remain and deterministic_only is false.
    """
    text = (text or "").strip()
    if not text:
        return text

    story_memory_dir = str(getattr(args, "story_memory_dir", "") or "")
    story_memory = load_story_memory(
        story_memory_dir=story_memory_dir,
        story_id=story_id,
        slug=story_slug,
        char_map_file=char_map_file,
    )
    quality_genre = resolve_quality_genre(genre, char_map_file, story_id=story_id)
    story_memory = apply_seed_glossary_replacements(story_memory, quality_genre or genre)
    if (quality_genre or genre) == "korean_cultivation":
        story_memory = apply_seed_glossary_replacements(story_memory, "western_fantasy")

    # Deterministic first — no GPU, no rewrite.
    text, corrections = apply_story_memory_replacements_tracked(text, story_memory)
    if corrections:
        log(f"[TERM_FIX] deterministic: {len(corrections)} surface(s) → {list(corrections.items())[:8]}")

    try:
        from soft_voice import apply_post_polish_deterministic_fixes

        text, title_corr = apply_post_polish_deterministic_fixes(
            text, genre=quality_genre or genre, story_id=story_id
        )
        if title_corr:
            log(f"[TERM_FIX] soft/en_title: {title_corr}")
            corrections.update(title_corr)
    except Exception as exc:  # noqa: BLE001
        log(f"[TERM_FIX WARN] soft/en_title fix skipped: {exc}")

    if (source_text or "").strip():
        try:
            from term_alignment_check import apply_term_alignment_auto_fixes

            text2, n_ta = apply_term_alignment_auto_fixes(
                source_text, text, genre=quality_genre or genre
            )
            if n_ta:
                log(f"[TERM_FIX] term_alignment auto-fix: {n_ta} replacement(s)")
                text = text2
        except Exception as exc:  # noqa: BLE001
            log(f"[TERM_FIX WARN] term_alignment auto-fix skipped: {exc}")

    deterministic_only = bool(getattr(args, "deterministic_only", False))
    if deterministic_only:
        return text

    if not needs_term_fix_pass(
        text,
        story_memory=story_memory,
        genre=quality_genre or genre,
        char_map_file=char_map_file,
        story_id=story_id,
        story_slug=story_slug,
        story_memory_dir=story_memory_dir,
    ):
        return text

    genre = quality_genre or genre
    char_map = load_char_map(char_map_file, story_id) if char_map_file else ""
    num_ctx = resolve_num_ctx(int(getattr(args, "num_ctx", 16384) or 16384))
    max_chunk = int(getattr(args, "term_fix_max_chars", 3200) or 3200)
    sm_max = int(getattr(args, "term_fix_story_memory_max_chars", 1200) or 1200)
    min_ratio = float(getattr(args, "min_output_ratio", 0.70) or 0.70)
    model = str(getattr(args, "vi_model", "") or getattr(args, "model", "") or "qwen3:14b")

    chunks = split_text(text, max_chunk)
    log(f"[TERM_FIX] {len(chunks)} chunk(s), genre={genre or 'default'}")
    fixed_parts: list[str] = []
    with requests.Session() as session:
        for idx, chunk in enumerate(chunks, 1):
            smc = build_story_memory_prompt(
                story_memory,
                chunk,
                genre=genre,
                current_chapter=current_chapter,
                max_chars=sm_max,
            )
            messages = build_term_fix_messages(
                chunk,
                genre=genre,
                char_map=char_map,
                story_memory_context=smc,
                story_id=story_id,
                memory_dir=str(getattr(story_memory, "directory", "") or story_memory_dir or ""),
            )
            label = f"term_fix {idx}/{len(chunks)}"
            try:
                out = call_term_fix_ollama(
                    base_url=args.ollama_url,
                    model=model,
                    messages=messages,
                    num_ctx=num_ctx,
                    timeout=int(getattr(args, "timeout", 300) or 300),
                    retries=int(getattr(args, "retries", 3) or 3),
                    keep_alive=str(getattr(args, "keep_alive", "30m") or "30m"),
                    label=label,
                    session=session,
                    log=log,
                    ctx_tracker=ctx_tracker,
                )
            except Exception as exc:
                log(f"[TERM_FIX WARN] chunk {idx} failed ({exc}); keeping original")
                fixed_parts.append(chunk)
                continue
            out = clean_for_audiobook_tts(out)
            if has_editorial_noise(out) or output_too_short(chunk, out, min_ratio):
                log(f"[TERM_FIX WARN] chunk {idx} bad output; keeping original")
                fixed_parts.append(chunk)
            else:
                fixed_parts.append(out)

    result = "\n\n".join(fixed_parts).strip()
    result, post_corr = apply_story_memory_replacements_tracked(result, story_memory)
    if post_corr:
        log(f"[TERM_FIX] post-LLM deterministic: {len(post_corr)} surface(s)")
    try:
        from soft_voice import apply_post_polish_deterministic_fixes

        result, title_corr = apply_post_polish_deterministic_fixes(
            result, genre=quality_genre or genre, story_id=story_id
        )
        if title_corr:
            log(f"[TERM_FIX] post-LLM soft/en_title: {title_corr}")
    except Exception:  # noqa: BLE001
        pass
    remaining = find_story_memory_quality_issues(result, story_memory, genre=genre)
    if remaining:
        log(f"[TERM_FIX] done; {len(remaining)} issue(s) remain")
    else:
        log("[TERM_FIX] done; story-memory issues cleared")
    return result