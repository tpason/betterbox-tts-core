"""Deterministic strip of pipeline leaks into polished chapter text.

Bulk-safe: no LLM. Used before FINAL_QUALITY save gate and by Soldier auto-mop.
"""
from __future__ import annotations

import re

# Dialogue spans — keep quoted speech untouched when mopping narrator pronouns.
_DIALOGUE_QUOTES = re.compile(
    r'[“"][^”"]*[”"]|'
    r"'[^']*'|"
    r"‘[^’]*’|"
    r"『[^』]*』"
)

# JSON segment wrappers leaked from voice-rewrite / chunk pairing dumps.
# Allow truncated closing quote (Soldier ch106: "line_id": "p004_n02 ).
_LINE_ID_BLOCK = re.compile(
    r"(?ms)"
    r"(?:^\s*\},?\s*\n)?"
    r"^\s*\{\s*\n"
    r'\s*"line_id"\s*:\s*"p\d+_[nd]\d+"?\s*\n?'
    r"(?:^\s*\},?\s*\n)?"
)
_LINE_ID_INLINE = re.compile(r'\s*"line_id"\s*:\s*"p\d+_[nd]\d+"?\s*')
_LINE_ID_ANY = re.compile(r'"line_id"\s*:\s*"p\d+_[nd]\d+"?')
_BARE_JSON_BRACES = re.compile(r"(?m)^\s*\},?\s*$\n?|^\s*\{\s*$\n?|^\s*\],?\s*$\n?")
_CORNER = re.compile(r"[『』]")
# Polisher dump: ],\n"polish_notes": [\n"…"  (quotes inside note often broken)
_POLISH_NOTES_KEY = re.compile(r'^\s*"polish_notes"\s*:\s*\[?\s*$')


def strip_polish_notes_leak(text: str) -> tuple[str, int]:
    """Remove polisher ``polish_notes`` JSON fragments leaked mid-chapter."""
    if not text or "polish_notes" not in text:
        return text or "", 0
    lines = text.splitlines(keepends=True)
    out: list[str] = []
    removed = 0
    i = 0
    while i < len(lines):
        raw = lines[i]
        s = raw.strip()
        # Bare ], immediately before polish_notes key
        if s in ("]", "],") and i + 1 < len(lines) and "polish_notes" in lines[i + 1]:
            removed += 1
            i += 1
            continue
        if _POLISH_NOTES_KEY.match(s) or (
            s.startswith('"polish_notes"') and ":" in s
        ):
            removed += 1
            i += 1
            while i < len(lines):
                t = lines[i].strip()
                if not t:
                    removed += 1
                    i += 1
                    break
                if t in ("]", "],", "}", "},") or t.startswith('"'):
                    removed += 1
                    i += 1
                    continue
                break
            continue
        out.append(raw)
        i += 1
    return "".join(out), removed


def strip_pipeline_artifacts(text: str) -> tuple[str, list[str]]:
    """Remove segment-JSON + corner brackets. Returns (text, tags)."""
    if not text:
        return text or "", []
    out = text
    tags: list[str] = []

    out2, n = strip_polish_notes_leak(out)
    if n:
        out = out2
        tags.append(f"polish_notes×{n}")

    out2, n = _LINE_ID_BLOCK.subn("\n", out)
    if n:
        out = out2
        tags.append(f"line_id_block×{n}")

    out2, n = _LINE_ID_INLINE.subn("", out)
    if n:
        out = out2
        tags.append(f"line_id_inline×{n}")

    out2, n = _LINE_ID_ANY.subn("", out)
    if n:
        out = out2
        tags.append(f"line_id_any×{n}")

    out2, n = _BARE_JSON_BRACES.subn("", out)
    if n:
        out = out2
        tags.append(f"json_braces×{n}")

    out2, n = _CORNER.subn('"', out)
    if n:
        out = out2
        tags.append(f"corner_to_quote×{n}")

    # Collapse excess blank lines from removals
    out2, nblank = re.subn(r"\n{3,}", "\n\n", out)
    if nblank:
        out = out2

    return out, tags


def _mop_narrator_span(narr: str) -> tuple[str, int]:
    """Deterministic archaic-pronoun mop for one narrative span (not inside quotes)."""
    n = 0
    out = narr
    for pat, repl in (
        (r"\bHắn\b", "Anh ta"),
        (r"\bhắn\b", "anh ta"),
        (r"\bNàng\b", "Cô ấy"),
        (r"\bnàng\b", "cô ấy"),
        # Bare lão as pronoun; skip compounds via negative lookaround (ông/bà/trưởng lão).
        (
            r"(?<![\wÀ-ỹ])(?<!ông )(?<!Ông )(?<!bà )(?<!Bà )(?<!cụ )(?<!Cụ )"
            r"(?<!trưởng )(?<!Trưởng )Lão(?![\wÀ-ỹ])(?! thành)(?! Thành)"
            r"(?! luyện)(?! Luyện)(?! già)(?! Già)",
            "Ông ta",
        ),
        (
            r"(?<![\wÀ-ỹ])(?<!ông )(?<!Ông )(?<!bà )(?<!Bà )(?<!cụ )(?<!Cụ )"
            r"(?<!trưởng )(?<!Trưởng )lão(?![\wÀ-ỹ])(?! thành)(?! Thành)"
            r"(?! luyện)(?! Luyện)(?! già)(?! Già)",
            "ông ta",
        ),
    ):
        out, c = re.subn(pat, repl, out)
        n += c
    return out, n


def fix_narrator_pronouns_outside_quotes(text: str) -> tuple[str, int]:
    """Replace hắn/nàng/lão outside quoted dialogue (incl. same-line attributions).

    ``_fix_pronouns_in_text`` skips whole lines that start with a quote, so
    ``"…" hắn nói`` / ``"…" nàng hỏi`` never mopped — ship_killers then blocked SAVE.
    """
    if not text:
        return text or "", 0
    n = 0
    parts: list[str] = []
    last = 0
    for m in _DIALOGUE_QUOTES.finditer(text):
        narr2, c = _mop_narrator_span(text[last : m.start()])
        n += c
        parts.append(narr2)
        parts.append(m.group(0))
        last = m.end()
    narr2, c = _mop_narrator_span(text[last:])
    n += c
    parts.append(narr2)
    return "".join(parts), n
