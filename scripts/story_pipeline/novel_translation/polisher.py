"""Step 6 — Constrained Polish Pass.

Improves readability and prose flow AFTER correctness is stable.
Hard constraints — cannot change:
  - pronouns / address terms in protected_pronoun_decisions
  - names and glossary terms (protected_tokens)
  - meaning, event order, speaker/addressee relationships
  - line_id → text_vi mapping structure

Uses /no_think for clean prose output.
Returns [{line_id, text_vi}] with optional polish_notes.
Post-polish validation checks protected tokens haven't changed.
"""
from __future__ import annotations

import json
import re
from typing import Any

from .context import StoryContext
from .llm_json import extract_json_object
from .segmenter import Chunk

# ---------------------------------------------------------------------------
# Prompt
# ---------------------------------------------------------------------------

_SYSTEM_POLISHER = """\
/no_think

You are a Vietnamese fiction editor. Polish TRANSLATION_LINES for **reading voice**
(giọng văn khi đọc): soft, natural, not dry machine prose. This is a real prose pass —
not a tiny typo mop — while keeping hard constraints.

Hard constraints (violations will be caught by post-polish QA):
1. Do NOT change any pronouns or address terms listed in PROTECTED_PRONOUNS.
2. Do NOT change names or any term in PROTECTED_TOKENS.
3. Do NOT change meaning, add information, or remove events.
4. Do NOT change speaker/addressee relationships.
5. Do NOT reorder paragraphs or merge/split line_ids.
6. Preserve line_id → text_vi structure in output.
7. Keep the genre style: {genre_note}

Reading-voice polish (required):
- Rewrite EN-shaped / stiff clauses into natural Vietnamese (short idioms, clear beats)
- Prefer active verbs; cut long subordinate chains (who/which-style)
- Mix short and long sentences; punchy action lines; keep emotional color
- Dialogue must sound spoken; inner thoughts should not look like dialogue quotes
- For korean_cultivation: default friend/hyung/mentor address cậu/anh/em — reserve mày/tao for true insults only; never Mày mày / Tao tao; hostile plural prefer "bọn mày" never "các mày"
- Office titles must be Vietnamese: Manager→Quản lý, Director→Giám đốc, Deputy Manager→Phó quản lý, Section Chief→Trưởng phòng — never leave English titles
- Avoid calques like "hỗn loạn âm thanh", "gò má lại", "mua lòng", "được thực hiện" when "đã luyện/đã làm" is natural
- Keep cultivation terms Sino-Vietnamese; do not flatten Hán Việt realm/art names

Output strict JSON:
{{
  "chunk_id": "...",
  "lines": [
    {{"line_id": "...", "text_vi": "..."}}
  ],
  "polish_notes": []
}}
"""


_CONSERVATIVE_REGISTER_ADDENDUM = """\

ADDITIONAL HARD CONSTRAINTS (register integrity — do not violate):
- Forms of address follow the ESTABLISHED speaker→addressee relationship and the source,
  NOT the scene's emotion. A tense, combat, argument or death scene does not by itself
  change who says mày/tao vs anh/cậu/bạn/tôi.
- PRESERVE NARRATIVE PERSON: if a passage is first-person narration, keep the narrator's
  self-pronoun as the translation chose it (e.g. "tôi"); never roughen "tôi" → "tao" and
  never flip 1st↔3rd person of a reference (e.g. "mẹ anh" must not become "mẹ tôi").
- Only use hostile pronouns (mày/tao/thằng kia) when BOTH the source and the established
  relationship are genuinely hostile; keep friendly/ally address even in heated scenes.
- Do not ban or globally replace any pronoun. Change address only with clear support.
"""


def _append_conservative_register(system_prompt: str) -> str:
    """TP P1-Alpha: add register-integrity hard constraints to the polish prompt when
    POLISH_CONSERVATIVE_REGISTER is on. Genre-agnostic (helps korean_cultivation narration
    too, where the western genre rule does not apply). No-op otherwise."""
    try:
        from genre_prompts import conservative_register_enabled
    except Exception:  # noqa: BLE001
        return system_prompt
    if not conservative_register_enabled():
        return system_prompt
    return system_prompt + _CONSERVATIVE_REGISTER_ADDENDUM


def _build_protected_tokens(ctx: StoryContext, chunk: Chunk) -> tuple[list[str], list[str]]:
    """Return (protected_names, protected_pronouns) for this chunk."""
    rel_glossary = ctx.relevant_glossary(chunk.source_text)
    rel_chars = ctx.relevant_characters(chunk.source_text)

    names: list[str] = []
    for entry in rel_glossary:
        if entry.target_vi:
            names.append(entry.target_vi)
    for char in rel_chars:
        if char.name_vi:
            names.append(char.name_vi)

    # All pronoun variants that appear in char data
    pronouns: list[str] = []
    vn_pronouns = {
        "ta", "tôi", "mình", "tại hạ",
        "hắn", "nàng", "y", "lão", "gã", "ả",
        "anh ta", "cô ta", "anh ấy", "cô ấy",
        "chàng", "ngươi", "người", "tên",
    }
    for char in rel_chars:
        pronouns.extend(char.narrator_reference.values())
    pronouns.extend(vn_pronouns)
    pronouns = list(set(p for p in pronouns if p))

    return names, pronouns


def _genre_note(genre: str, ctx: StoryContext | None = None) -> str:
    notes = {
        "tien_hiep": "cổ phong trang nghiêm, Hán Việt khi cần",
        "huyen_huyen": "Hán Việt vừa phải, không quá cổ",
        "western_fantasy": "hiện đại, không dùng hắn/nàng/lão cổ phong; soft natural VI",
        "korean_cultivation": (
            "Hán Việt thuật ngữ tu luyện + văn kể Korean LN hiện đại; "
            "giọng văn khi đọc mềm, sống (không khô dịch máy); "
            "xưng hô bạn/hyung: cậu/anh/em; mày/tao chỉ khi sỉ vả thật; bọn mày không các mày"
        ),
        "mat_the": "câu ngắn, căng thẳng",
        "do_thi": "đô thị, không Hán Việt cổ phong",
        "lang_man": "mềm mại, cảm xúc",
    }
    base = notes.get(genre) or "giữ phong cách gốc"
    try:
        from soft_voice import genre_uses_soft_voice, soft_prompt_rules_block

        if genre_uses_soft_voice(genre):
            soft = soft_prompt_rules_block(genre)
            if soft:
                base = f"{base}. {soft}"
    except Exception:  # noqa: BLE001
        pass
    if ctx is not None:
        voice = (ctx.author_voice_block or "").strip()
        if voice:
            tip = voice.splitlines()[0]
            if tip:
                return f"{base}. Voice cue: {tip[:120]}"
    return base


def _build_polisher_prompt(
    chunk: Chunk,
    translation_lines: list[dict],
    ctx: StoryContext,
) -> list[dict[str, str]]:
    names, pronouns = _build_protected_tokens(ctx, chunk)

    system = _SYSTEM_POLISHER.format(genre_note=_genre_note(ctx.genre, ctx))
    system = _append_conservative_register(system)
    lines_json = json.dumps(translation_lines, ensure_ascii=False, indent=2)

    parts = [
        f"GENRE: {ctx.genre}",
        f"PROTECTED_TOKENS: {', '.join(names[:30])}",
        f"PROTECTED_PRONOUNS: {', '.join(pronouns[:20])}",
        f"\nTRANSLATION_LINES:\n{lines_json}",
    ]
    learning = ctx.learning_prompt_block()
    if learning:
        parts.insert(1, learning)
    user_content = "\n".join(parts)

    return [
        {"role": "system", "content": system},
        {"role": "user", "content": user_content},
    ]


# ---------------------------------------------------------------------------
# Post-polish validation
# ---------------------------------------------------------------------------

def _validate_protected_tokens(
    before: list[dict],
    after: list[dict],
    protected: list[str],
) -> list[str]:
    """Return list of tokens that were present before but missing after."""
    before_text = " ".join(item.get("text_vi") or "" for item in before)
    after_text = " ".join(item.get("text_vi") or "" for item in after)
    removed = [t for t in protected if t in before_text and t not in after_text]
    return removed


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------

def _strip_think(text: str) -> str:
    return re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL).strip()


def run_polisher(
    chunk: Chunk,
    translation_lines: list[dict],
    ctx: StoryContext,
    ollama_url: str,
    model: str = "qwen3:14b",
    timeout: int = 300,
    num_ctx: int = 16384,
    keep_alive: str = "10m",
    ctx_tracker: Any | None = None,
) -> tuple[list[dict], list[str]]:
    """Polish translation_lines.

    Returns:
        (polished_lines, warnings)
        warnings: list of protected tokens that changed (post-polish validation failures)
    """
    import requests

    names, pronouns = _build_protected_tokens(ctx, chunk)
    all_protected = list(set(names + pronouns))
    messages = _build_polisher_prompt(chunk, translation_lines, ctx)

    payload = {
        "model": model,
        "messages": messages,
        "stream": False,
        "options": {
            "temperature": 0.25,
            "top_p": 0.90,
            "repeat_penalty": 1.05,
            "num_ctx": num_ctx,
        },
        "keep_alive": keep_alive,
    }
    try:
        from ollama_context import with_think

        payload = with_think(payload, False)
    except ImportError:
        pass

    try:
        try:
            from ollama_context import ollama_chat_with_retry

            resp = ollama_chat_with_retry(
                f"{ollama_url.rstrip('/')}/api/chat",
                payload,
                timeout=timeout,
                label=f"novel-polisher {chunk.chunk_id}",
            )
        except ImportError:
            resp = requests.post(
                f"{ollama_url.rstrip('/')}/api/chat",
                json=payload,
                timeout=timeout,
            )
            resp.raise_for_status()
        data = resp.json()
        try:
            from ollama_context import record_chat_response

            est = sum(len(str(m.get("content") or "")) for m in messages)
            record_chat_response(
                data,
                num_ctx,
                f"novel-polisher {chunk.chunk_id}",
                ctx_tracker,
                estimated_chars=est,
            )
        except ImportError:
            pass
        raw = data.get("message", {}).get("content", "")
        data = extract_json_object(raw)
        polished_lines = data.get("lines") or translation_lines

        warnings = _validate_protected_tokens(translation_lines, polished_lines, all_protected)
        if warnings:
            # Revert lines where token was removed
            line_map_before = {item["line_id"]: item for item in translation_lines}
            for item in polished_lines:
                lid = item.get("line_id") or ""
                if lid in line_map_before:
                    before_text = line_map_before[lid].get("text_vi") or ""
                    after_text = item.get("text_vi") or ""
                    # If this line lost a protected token, revert it
                    if any(t in before_text and t not in after_text for t in all_protected):
                        item["text_vi"] = before_text

        return polished_lines, warnings

    except Exception as exc:
        return translation_lines, [f"polisher error: {exc}"]
