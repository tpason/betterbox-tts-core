#!/usr/bin/env python3
"""Tier-1 deterministic EN source ↔ VI output term alignment (no LLM).

Catches mistranslations like hand seal → thế kí when the English source clearly
uses the anchor term.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
GLOSSARY_DIR = ROOT / "story_data" / "seed_glossaries"

_CULTIVATION_GENRES = frozenset({
    "korean_cultivation",
    "korean_cultivation_regressor",
    "tien_hiep",
    "huyen_huyen",
    "kiem_hiep",
    "xuyen_khong",
    "mat_the",
    "he_thong",
})


@dataclass(frozen=True)
class TermAnchor:
    anchor_id: str
    source_re: re.Pattern[str]
    forbidden_vi: tuple[re.Pattern[str], ...]
    hint: str


_BUILTIN_ANCHORS: list[TermAnchor] = [
    TermAnchor(
        anchor_id="hand_seal",
        source_re=re.compile(r"\bhand seals?\b", re.IGNORECASE),
        forbidden_vi=(
            re.compile(r"\bthế k[íỉỷ]\b", re.IGNORECASE),
        ),
        hint="hand seal → ấn quyết / kết ấn (không phải thế kí/thế kỷ)",
    ),
    TermAnchor(
        anchor_id="spiritual_power",
        source_re=re.compile(r"\bspiritual power\b", re.IGNORECASE),
        forbidden_vi=(
            re.compile(r"\bnăng lượng tinh thần\b", re.IGNORECASE),
        ),
        hint="spiritual power → linh lực (không dịch word-for-word 'năng lượng tinh thần')",
    ),
    TermAnchor(
        anchor_id="severing_mountain",
        source_re=re.compile(
            r"\bSevering Mountain(?: Swordsmanship)?\b",
            re.IGNORECASE,
        ),
        forbidden_vi=(
            re.compile(r"\b(?:Kiếm Pháp |Công Pháp |Vũ Pháp |Bộ Pháp )?Chém Núi\b", re.IGNORECASE),
            re.compile(r"\b(?:Bộ Pháp |Kiếm Pháp )?Cắt Núi\b", re.IGNORECASE),
            re.compile(r"\bPhá Núi\b", re.IGNORECASE),
            re.compile(r"\bPhá Sơn Kiếm Pháp\b", re.IGNORECASE),
        ),
        hint="Severing Mountain → Đoạn Sơn / Đoạn Sơn Kiếm Pháp (Hán Việt, không Chém/Cắt Núi)",
    ),
    TermAnchor(
        anchor_id="higher_realm",
        source_re=re.compile(r"\b(?:higher|upper)\s+realms?\b", re.IGNORECASE),
        forbidden_vi=(
            re.compile(r"\bthế giới đỉnh cao\b", re.IGNORECASE),
            re.compile(r"\bThế Giới Cao Cả\b", re.IGNORECASE),
            re.compile(r"\bThế Giới Đỉnh Phong\b", re.IGNORECASE),
            re.compile(r"\bGiới Trên\b"),
        ),
        hint="Higher/Upper Realm → Thượng Giới (không dịch nghĩa đỉnh cao/cao cả)",
    ),
]


def _genre_uses_cultivation_anchors(genre: str) -> bool:
    g = (genre or "").strip().lower()
    if not g:
        return True
    if g in _CULTIVATION_GENRES:
        return True
    return any(part in g for part in _CULTIVATION_GENRES)


def _seed_glossary_path(genre: str) -> Path | None:
    """Map genre → single seed glossary file (profile-scoped, not all JSONs)."""
    g = (genre or "").strip().lower()
    if not g:
        return None
    if g.endswith("_regressor"):
        base = g[: -len("_regressor")]
        path = GLOSSARY_DIR / f"{base}.json"
        if path.is_file():
            return path
    path = GLOSSARY_DIR / f"{g}.json"
    return path if path.is_file() else None


def _anchors_from_glossary(genre: str, *, max_anchors: int = 24) -> list[TermAnchor]:
    """Priority seed entries with wrong_translations — one genre file only."""
    path = _seed_glossary_path(genre)
    if not path:
        return []
    try:
        entries = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    if not isinstance(entries, list):
        return []
    anchors: list[TermAnchor] = []
    for entry in entries:
        if len(anchors) >= max_anchors:
            break
        if not isinstance(entry, dict):
            continue
        if not entry.get("priority"):
            continue
        wrong = entry.get("wrong_translations") or []
        sources = entry.get("source_terms") or []
        canonical = str(entry.get("canonical_vi") or "").strip()
        if not wrong or not sources:
            continue
        src_pat = "|".join(re.escape(s) for s in sources if isinstance(s, str) and len(s) > 2)
        if not src_pat:
            continue
        forb = tuple(
            re.compile(rf"\b{re.escape(str(w).strip())}\b", re.IGNORECASE)
            for w in wrong
            if isinstance(w, str) and w.strip()
        )
        if not forb:
            continue
        anchor_id = re.sub(r"[^a-z0-9]+", "_", canonical.lower())[:40] or path.stem
        anchors.append(
            TermAnchor(
                anchor_id=anchor_id,
                source_re=re.compile(rf"\b(?:{src_pat})\b", re.IGNORECASE),
                forbidden_vi=forb,
                hint=f"dùng {canonical!r} theo glossary",
            )
        )
    return anchors


def _canonical_for_anchor(anchor: TermAnchor, genre: str) -> str:
    """Best-effort canonical VI for glossary-driven anchors."""
    builtin = {
        "hand_seal": "ấn quyết",
        "spiritual_power": "linh lực",
        "severing_mountain": "Đoạn Sơn Kiếm Pháp",
        "higher_realm": "Thượng Giới",
    }
    if anchor.anchor_id in builtin:
        return builtin[anchor.anchor_id]
    path = _seed_glossary_path(genre)
    if not path:
        return ""
    try:
        entries = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return ""
    for entry in entries if isinstance(entries, list) else []:
        if not isinstance(entry, dict):
            continue
        canonical = str(entry.get("canonical_vi") or "").strip()
        if not canonical:
            continue
        aid = re.sub(r"[^a-z0-9]+", "_", canonical.lower())[:40]
        if aid == anchor.anchor_id:
            return canonical
    if anchor.anchor_id == "h_i_quy":
        return "Hồi Quy"
    return ""


def apply_term_alignment_auto_fixes(
    source_text: str,
    polished_text: str,
    *,
    genre: str = "",
) -> tuple[str, int]:
    """When EN hits a glossary anchor, replace forbidden VI with canonical (pre-gate)."""
    if not (source_text or "").strip() or not (polished_text or "").strip():
        return polished_text, 0
    fixed = polished_text
    changes = 0
    anchors = list(_BUILTIN_ANCHORS)
    if _genre_uses_cultivation_anchors(genre):
        anchors.extend(_anchors_from_glossary(genre))
    for anchor in anchors:
        if not anchor.source_re.search(source_text):
            continue
        canonical = _canonical_for_anchor(anchor, genre)
        if not canonical:
            continue
        title = canonical
        lower = canonical.lower() if canonical.isascii() else canonical
        for pat in anchor.forbidden_vi:
            def _repl(m: re.Match[str], t: str = title, lo: str = lower) -> str:
                s = m.group(0)
                if s.isupper():
                    return t.upper()
                if s[0].isupper():
                    return t
                return lo

            new_fixed, n = pat.subn(_repl, fixed)
            if n:
                changes += n
                fixed = new_fixed
    return fixed, changes


def check_term_alignment(
    source_text: str,
    polished_text: str,
    *,
    genre: str = "",
) -> list[str]:
    """Return blocking issue codes (empty = OK)."""
    if not (source_text or "").strip() or not (polished_text or "").strip():
        return []

    issues: list[str] = []
    anchors = list(_BUILTIN_ANCHORS)
    if _genre_uses_cultivation_anchors(genre):
        anchors.extend(_anchors_from_glossary(genre))

    seen: set[str] = set()
    for anchor in anchors:
        if not anchor.source_re.search(source_text):
            continue
        for pat in anchor.forbidden_vi:
            m = pat.search(polished_text)
            if m:
                code = f"term_alignment:{anchor.anchor_id}"
                if code not in seen:
                    seen.add(code)
                    issues.append(f"{code}:{m.group(0)!r}")
    return issues


def build_proactive_term_anchor_hints(source_text: str, *, genre: str = "") -> str:
    """Hints to inject into translate prompts when EN source contains known anchors."""
    if not (source_text or "").strip():
        return ""
    if not _genre_uses_cultivation_anchors(genre):
        return ""
    lines: list[str] = []
    for anchor in _BUILTIN_ANCHORS:
        if anchor.source_re.search(source_text):
            lines.append(f"- {anchor.hint}")
    if _genre_uses_cultivation_anchors(genre):
        for anchor in _anchors_from_glossary(genre):
            if anchor.source_re.search(source_text):
                lines.append(f"- {anchor.hint}")
    return "\n".join(dict.fromkeys(lines))


def term_alignment_to_issues_dict(issues: list[str]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for issue in issues:
        base = issue.split(":", 1)[0]
        evidence = issue.split(":", 2)[-1] if issue.count(":") >= 2 else ""
        out.append({
            "code": issue,
            "severity": "blocking",
            "tier": 1,
            "evidence": evidence.strip("'\""),
        })
    return out
