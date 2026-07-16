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
_DOCLN_REF_PATH = (
    Path(__file__).resolve().parents[2]
    / "story_data"
    / "seed_glossaries"
    / "regressor_docln_style_reference.json"
)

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
def load_docln_style_reference() -> dict[str, Any]:
    """Curated DocLN-style reference for Regressor (terms/arcs/prompt rules)."""
    if not _DOCLN_REF_PATH.is_file():
        return {}
    try:
        return json.loads(_DOCLN_REF_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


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


def _iter_prompt_rule_items() -> list[Any]:
    """Soft-voice pack rules + DocLN reference rules (reference last = accent)."""
    items: list[Any] = list(load_soft_voice_pack().get("prompt_rules_vi") or [])
    ref = load_docln_style_reference()
    if ref:
        items.extend(ref.get("prompt_rules_vi") or [])
    return items


def soft_prompt_rules_block(genre: str = "") -> str:
    """Compact rules for FAST profile / novel polisher genre_note.

    Rules may be plain strings (all soft genres) or objects:
      {"text": "...", "genres": ["korean_cultivation", ...]}
    Genre-gated rules are omitted when genre does not match (or is empty).
    Also merges ``regressor_docln_style_reference.json`` prompt rules.
    """
    genre_parts = {p.strip() for p in (genre or "").strip().lower().split(",") if p.strip()}
    rules_out: list[str] = []
    seen: set[str] = set()
    for item in _iter_prompt_rule_items():
        if isinstance(item, str):
            text = item.strip()
            only_genres = None
        elif isinstance(item, dict):
            text = str(item.get("text") or item.get("rule") or "").strip()
            only_genres = item.get("genres")
        else:
            continue
        if not text or text in seen:
            continue
        if only_genres:
            allowed = {str(g).strip().lower() for g in only_genres if str(g).strip()}
            if allowed and not (genre_parts & allowed):
                continue
        seen.add(text)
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
    labels = _pattern_labels(text, "style_warning_patterns", genre=genre)
    # Rough-pronoun overuse is computed (not only regex pack) for korean cultivation.
    genre_parts = {p.strip() for p in (genre or "").strip().lower().split(",") if p.strip()}
    if genre_parts & {
        "korean_cultivation",
        "korean_cultivation_regressor",
    }:
        may_n, tao_n = count_rough_pronouns(text)
        # High density almost always means friend/mentor mis-register, not true street talk.
        if may_n + tao_n >= 12:
            labels.append(f"mày/tao overuse:{may_n + tao_n}")
        if re.search(r"\bMày\s+mày\b|\bmày\s+mày\b|\bTao\s+tao\b|\btao\s+tao\b", text or ""):
            labels.append("mày/tao duplicate artifact")
    return labels


# EN-shaped VI that reads dry even when glossary terms are correct.
_STIFF_PROSE_RES: list[tuple[str, re.Pattern[str]]] = [
    ("viec_x_khong_phai", re.compile(r"Việc\s+.{8,80}\s+không phải là (?:điều|việc)", re.I)),
    ("dieu_do_khong_phai", re.compile(r"Điều đó không phải là (?:điều|việc) dễ", re.I)),
    ("duoc_thuc_hien", re.compile(r"\bđược thực hiện\b", re.I)),
    ("mot_cach_adj", re.compile(r"\bmột cách\s+(?:rõ ràng|an toàn|nhẹ nhàng|liên tục|kỳ lạ|chính xác|hoàn hảo)\b")),
    ("toi_tu_hoi_lieu", re.compile(r"Tôi tự hỏi liệu mình có thể", re.I)),
    ("khien_dau_oc", re.compile(r"khiến đầu óc choáng váng", re.I)),
    ("dac_biet_khi_ket_hop", re.compile(r"đặc biệt khi kết hợp với việc", re.I)),
]


def detect_stiff_prose(text: str, genre: str = "") -> list[str]:
    """Reading-voice stiffness: EN calque syntax / dry exposition (not glossary terms)."""
    if not text or not genre_uses_soft_voice(genre):
        return []
    labels = _pattern_labels(text, "reading_voice_patterns", genre=genre)
    for label, pat in _STIFF_PROSE_RES:
        if pat.search(text) and label not in labels:
            labels.append(label)
    return labels


def detect_dry_rhythm(text: str, genre: str = "") -> list[str]:
    """Low break density / long paragraphs — hard to read aloud."""
    if not text or not genre_uses_soft_voice(genre):
        return []
    body = text.strip()
    if len(body) < 1200:
        return []
    labels: list[str] = []
    nl_per_1k = body.count("\n") * 1000 / max(len(body), 1)
    if nl_per_1k < 12.0:
        labels.append(f"low_breaks:{nl_per_1k:.1f}/1k")
    paras = [p.strip() for p in re.split(r"\n{2,}", body) if p.strip()]
    if len(paras) >= 4:
        avg = sum(len(p) for p in paras) / len(paras)
        if avg >= 280:
            labels.append(f"long_paras:{avg:.0f}")
    # Dialogue / monologue markers sparse → dry wall of narration
    quote_hits = len(re.findall(r'[\"“‘\'].{4,120}[\"”’\']', body))
    if len(body) >= 4000 and quote_hits * 1000 / len(body) < 1.2:
        labels.append(f"sparse_quotes:{quote_hits}")
    return labels


_EYEBROW_MAY_RE = re.compile(
    r"(?:nhíu|cau|nhướng|chu|nhăn|đan|lông|đôi|hai)\s+mày|mày\s+(?:mắt|liễu)",
    re.IGNORECASE,
)
_ROUGH_MAY_RE = re.compile(r"(?<!\w)mày(?!\w)", re.IGNORECASE)
_ROUGH_TAO_RE = re.compile(r"(?<!\w)tao(?!\w)", re.IGNORECASE)


def count_rough_pronouns(text: str) -> tuple[int, int]:
    """Count pronoun mày/tao, excluding eyebrow compounds (nhíu mày, …)."""
    if not text:
        return 0, 0
    masked = _EYEBROW_MAY_RE.sub("〈EYE〉", text)
    return len(_ROUGH_MAY_RE.findall(masked)), len(_ROUGH_TAO_RE.findall(masked))


_ROUGH_DUP_FIXES: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\bMày\s+mày\b"), "Mày"),
    (re.compile(r"\bmày\s+mày\b"), "mày"),
    (re.compile(r"\bTao\s+tao\b"), "Tao"),
    (re.compile(r"\btao\s+tao\b"), "tao"),
]


def apply_rough_pronoun_artifact_fixes(text: str) -> tuple[str, dict[str, str]]:
    """Deterministic mop for duplicated mày/tao artifacts only."""
    if not text:
        return text, {}
    out = text
    corr: dict[str, str] = {}
    for pat, repl in _ROUGH_DUP_FIXES:
        if pat.search(out):
            out2, n = pat.subn(repl, out)
            if n:
                corr[pat.pattern] = f"{repl}×{n}"
                out = out2
    return out, corr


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


def _merged_surface_fix_items(genre: str = "") -> list[dict[str, Any]]:
    """Pack surface_fixes + DocLN stiff_openers (cultivation genres only)."""
    items: list[dict[str, Any]] = list(load_soft_voice_pack().get("surface_fixes") or [])
    genre_parts = {p.strip() for p in (genre or "").strip().lower().split(",") if p.strip()}
    if genre_parts & {"korean_cultivation", "korean_cultivation_regressor"}:
        seen = {str(i.get("from") or "").casefold() for i in items}
        for row in load_docln_style_reference().get("stiff_openers") or []:
            if not isinstance(row, dict):
                continue
            fr = str(row.get("from") or "").strip()
            to = str(row.get("to") or "").strip()
            if not fr or not to or fr.casefold() in seen:
                continue
            items.append(
                {
                    "from": fr,
                    "to": to,
                    "genres": ["korean_cultivation", "korean_cultivation_regressor"],
                }
            )
            seen.add(fr.casefold())
    return items


def apply_soft_surface_fixes(text: str, *, genre: str = "") -> tuple[str, dict[str, str]]:
    """Apply surface fixes. Items may set ``genres`` to limit application."""
    if not text:
        return text, {}
    genre_parts = {p.strip() for p in (genre or "").strip().lower().split(",") if p.strip()}
    corrections: dict[str, str] = {}
    out = text
    items = _merged_surface_fix_items(genre)
    items.sort(key=lambda x: len(str(x.get("from") or "")), reverse=True)
    for item in items:
        surface = str(item.get("from") or "").strip()
        replacement = str(item.get("to") or "").strip()
        if not surface or not replacement or surface == replacement:
            continue
        only_genres = item.get("genres")
        if only_genres:
            allowed = {str(g).strip().lower() for g in only_genres if str(g).strip()}
            if allowed and not (genre_parts & allowed):
                continue
        # Avoid "Hưởng Có"→"Hưởng Cốc" rewriting existing "Hưởng Cốc" into "Hưởng Cốcc…"
        if replacement.casefold().startswith(surface.casefold()) and len(replacement) > len(surface):
            rest = re.escape(replacement[len(surface) :])
            pat = re.compile(re.escape(surface) + rf"(?!{rest})", re.IGNORECASE)
        else:
            pat = re.compile(re.escape(surface), re.IGNORECASE)
        if pat.search(out):
            out2, n = pat.subn(replacement, out)
            if n:
                out = out2
                corrections[surface] = replacement
    return out, corrections


# Double-quoted paragraph that reads as first-person inner monologue (not dialogue).
_DQ_PARA_RE = re.compile(
    r'^[ \t]*["“](.+?)["”][ \t]*$',
    re.MULTILINE | re.DOTALL,
)
_INNER_FIRST_RE = re.compile(r"(?<!\w)(tôi|mình)(?!\w)", re.IGNORECASE)
_DIALOGUE_ADDRESS_RE = re.compile(
    r"^\s*(?:này|ê|ôi|ủa|ạ|ơi)|"
    r"\b(?:anh|em|cậu|chị|ông|bà|ngài)\s+[A-ZÀ-Ỵ]"
    r"|\b(?:Phó quản lý|Trưởng phòng|Giám đốc|Trợ lý)\b",
    re.IGNORECASE,
)
_INNER_MARKERS_RE = re.compile(
    r"\b(?:nên|phải|đã|sẽ|không thể|không khỏi|thường thì|"
    r"bây giờ khi|đã hồi quy|kiếp trước|trong các tiểu thuyết)\b",
    re.IGNORECASE,
)


def _looks_like_inner_monologue(body: str) -> bool:
    body = (body or "").strip()
    if len(body) < 12 or len(body) > 420:
        return False
    if not _INNER_FIRST_RE.search(body):
        return False
    if _DIALOGUE_ADDRESS_RE.search(body):
        return False
    # Prefer thought/planning markers; also allow rhetorical first-person alone.
    if _INNER_MARKERS_RE.search(body):
        return True
    return body.endswith("?") or body.endswith("？")


def detect_monologue_misquotes(text: str) -> list[str]:
    """Paragraphs wrapped in dialogue quotes that are likely inner thoughts."""
    if not text:
        return []
    hits: list[str] = []
    for m in _DQ_PARA_RE.finditer(text):
        body = m.group(1).strip()
        if _looks_like_inner_monologue(body):
            preview = body[:48] + ("…" if len(body) > 48 else "")
            hits.append(preview)
    return hits


def apply_monologue_quote_fixes(text: str, *, genre: str = "") -> tuple[str, dict[str, str]]:
    """Convert misquoted inner thoughts \"…\" → '…' (cultivation / soft genres)."""
    if not text or not genre_uses_soft_voice(genre):
        return text or "", {}
    n_fix = 0

    def _repl(m: re.Match[str]) -> str:
        nonlocal n_fix
        body = m.group(1).strip()
        if not _looks_like_inner_monologue(body):
            return m.group(0)
        n_fix += 1
        return f"'{body}'"

    out = _DQ_PARA_RE.sub(_repl, text)
    if not n_fix:
        return text, {}
    return out, {"monologue_quotes": f"×{n_fix}"}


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
    out2, corr2 = apply_soft_surface_fixes(out, genre=genre)
    corr.update(corr2)
    out3, corr3 = apply_rough_pronoun_artifact_fixes(out2)
    corr.update(corr3)
    out4, corr4 = apply_monologue_quote_fixes(out3, genre=genre)
    corr.update(corr4)
    out2 = out4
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
    for label in detect_stiff_prose(text, genre=genre):
        issues.append(f"stiff_prose:{label}")
    for label in detect_dry_rhythm(text, genre=genre):
        issues.append(f"dry_rhythm:{label}")
    mono = detect_monologue_misquotes(text)
    if mono:
        issues.append(f"monologue_misquote:{len(mono)}")
    return issues
