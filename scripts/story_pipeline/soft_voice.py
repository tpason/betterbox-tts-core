#!/usr/bin/env python3
"""Durable soft-voice pack — code-owned surfaces that bypass glossary overbroad filter.

Single source of truth for:
  - EN office title → VI replacements
  - known stiff calques → soft VI
  - blocking / warning detectors for soft genres
  - compact prompt rules injected into FAST polish profile

Do NOT put Manager/Director into story glossary wrong_translations expecting
auto-replace — is_overbroad_glossary_surface strips ASCII EN→VI pairs.
Expand soft_voice_surfaces.json instead.
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

_PACK_PATH = Path(__file__).resolve().parents[2] / "story_data" / "seed_glossaries" / "soft_voice_surfaces.json"

_EN_OFFICE_TITLE_RE = re.compile(
    r"\b(?:Deputy\s+Manager|Section\s+Chief|Phó\s+Manager|"
    r"Manager|Director|Chief)\b",
    re.IGNORECASE,
)

_DEFAULT_GENRES = frozenset({
    "korean_cultivation",
    "korean_cultivation_regressor",
    "western_fantasy",
    "tien_hiep",
    "huyen_huyen",
    "do_thi",
})


def _compile_flags(flags: str) -> int:
    out = 0
    if "i" in (flags or "").lower():
        out |= re.IGNORECASE
    return out


@lru_cache(maxsize=1)
def load_soft_voice_pack() -> dict[str, Any]:
    if not _PACK_PATH.is_file():
        return {
            "genres": list(_DEFAULT_GENRES),
            "title_fixes": [],
            "surface_fixes": [],
            "blocking_patterns": [],
            "style_warning_patterns": [],
            "prompt_rules_vi": [],
        }
    return json.loads(_PACK_PATH.read_text(encoding="utf-8"))


def soft_voice_genres() -> frozenset[str]:
    pack = load_soft_voice_pack()
    genres = pack.get("genres") or list(_DEFAULT_GENRES)
    return frozenset(str(g).strip() for g in genres if str(g).strip())


def genre_uses_soft_voice(genre: str) -> bool:
    parts = {p.strip() for p in (genre or "").strip().lower().split(",") if p.strip()}
    return bool(parts & soft_voice_genres())


def soft_prompt_rules_block(genre: str = "") -> str:
    """Compact rules for FAST profile / novel polisher genre_note.

    Rules may be plain strings (all soft genres) or objects:
      {"text": "...", "genres": ["korean_cultivation", ...]}
    Genre-gated rules are omitted when genre does not match (or is empty).
    """
    genre_parts = {p.strip() for p in (genre or "").strip().lower().split(",") if p.strip()}
    rules_out: list[str] = []
    for item in load_soft_voice_pack().get("prompt_rules_vi") or []:
        if isinstance(item, str):
            text = item.strip()
            only_genres = None
        elif isinstance(item, dict):
            text = str(item.get("text") or item.get("rule") or "").strip()
            only_genres = item.get("genres")
        else:
            continue
        if not text:
            continue
        if only_genres:
            allowed = {str(g).strip().lower() for g in only_genres if str(g).strip()}
            if allowed and not (genre_parts & allowed):
                continue
        rules_out.append(text)
    if not rules_out:
        return ""
    return "Soft-voice (bắt buộc):\n" + "\n".join(f"- {r}" for r in rules_out)


def detect_en_office_titles(text: str) -> list[str]:
    if not text:
        return []
    found: list[str] = []
    seen: set[str] = set()
    for m in _EN_OFFICE_TITLE_RE.finditer(text):
        term = m.group(0)
        key = term.casefold()
        if key not in seen:
            seen.add(key)
            found.append(term)
    return found


def _pattern_labels(text: str, key: str, *, genre: str = "") -> list[str]:
    if not text:
        return []
    genre_parts = {p.strip() for p in (genre or "").strip().lower().split(",") if p.strip()}
    found: list[str] = []
    for item in load_soft_voice_pack().get(key) or []:
        pat = str(item.get("pattern") or "")
        label = str(item.get("label") or item.get("id") or pat)
        if not pat:
            continue
        only_genres = item.get("genres")
        if only_genres:
            allowed = {str(g).strip().lower() for g in only_genres if str(g).strip()}
            if allowed and not (genre_parts & allowed):
                continue
        if re.search(pat, text, flags=_compile_flags(str(item.get("flags") or ""))):
            found.append(label)
    return found


def detect_stiff_calques(text: str, genre: str = "") -> list[str]:
    return _pattern_labels(text, "blocking_patterns", genre=genre)


def detect_stiff_style(text: str, genre: str = "") -> list[str]:
    return _pattern_labels(text, "style_warning_patterns", genre=genre)


def apply_en_office_title_fixes(text: str) -> tuple[str, dict[str, str]]:
    if not text:
        return text, {}
    corrections: dict[str, str] = {}
    out = text
    items = list(load_soft_voice_pack().get("title_fixes") or [])
    # Longest-first so "Section Chief" / "Chief Oh" win over bare "Chief".
    items.sort(key=lambda x: len(str(x.get("from") or "")), reverse=True)
    for item in items:
        surface = str(item.get("from") or "").strip()
        replacement = str(item.get("to") or "").strip()
        if not surface or not replacement:
            continue
        pat = re.compile(rf"(?<![A-Za-z0-9_]){re.escape(surface)}(?![A-Za-z0-9_])", re.IGNORECASE)
        if pat.search(out):
            out = pat.sub(replacement, out)
            corrections[surface] = replacement
    return out, corrections


def apply_soft_surface_fixes(text: str) -> tuple[str, dict[str, str]]:
    if not text:
        return text, {}
    corrections: dict[str, str] = {}
    out = text
    items = list(load_soft_voice_pack().get("surface_fixes") or [])
    items.sort(key=lambda x: len(str(x.get("from") or "")), reverse=True)
    for item in items:
        surface = str(item.get("from") or "").strip()
        replacement = str(item.get("to") or "").strip()
        if not surface or not replacement:
            continue
        pat = re.compile(re.escape(surface), re.IGNORECASE)
        if pat.search(out):
            out = pat.sub(replacement, out)
            corrections[surface] = replacement
    return out, corrections


def apply_post_polish_deterministic_fixes(
    text: str,
    *,
    genre: str = "",
    profile: str = "",
) -> tuple[str, dict[str, str]]:
    """Mandatory post-LLM soft + golden layer. Returns (text, corrections).

    Golden auto-fixes only run for korean_cultivation / korean_cultivation_regressor
    (or an explicit profile in that set) — never rewrite unrelated stories.
    """
    out, corr = apply_en_office_title_fixes(text)
    out2, corr2 = apply_soft_surface_fixes(out)
    corr.update(corr2)
    prof = (profile or "").strip()
    if not prof:
        # Genre may be comma-joined; pick first matching cultivation tag.
        parts = {p.strip() for p in (genre or "").lower().split(",") if p.strip()}
        if "korean_cultivation_regressor" in parts:
            prof = "korean_cultivation_regressor"
        elif "korean_cultivation" in parts:
            prof = "korean_cultivation"
        else:
            prof = ""
    if prof in ("korean_cultivation_regressor", "korean_cultivation"):
        try:
            from golden_term_checklist import apply_golden_auto_fixes

            out3, n_golden = apply_golden_auto_fixes(out2, profile=prof)
            if n_golden:
                corr["golden_auto_fixes"] = str(n_golden)
                out2 = out3
        except Exception:
            pass
    return out2, corr


def soft_voice_quality_issues(text: str, genre: str = "") -> list[str]:
    """Issue codes for Tier 0 — empty if genre not in soft set."""
    if not genre_uses_soft_voice(genre):
        return []
    issues: list[str] = []
    titles = detect_en_office_titles(text)
    if titles:
        issues.append(f"en_title_leak:{','.join(titles[:8])}")
    for label in detect_stiff_calques(text, genre=genre):
        issues.append(f"stiff_calque:{label}")
    for label in detect_stiff_style(text, genre=genre):
        issues.append(f"stiff_style:{label}")
    return issues
