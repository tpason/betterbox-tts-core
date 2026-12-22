#!/usr/bin/env python3
"""Deterministic mop for Soldier story glossary drift (ranks / Affinity / March).

Bulk-safe: no LLM. Rank rewrites are gated on English source evidence (Codex).
Apply uses compare-and-swap so concurrent polish cannot be clobbered.

Usage:
  viterbox/venv/bin/python scripts/story_pipeline/mop_soldier_glossary.py \\
    --from-chapter 1 --to-chapter 50
  APPLY=1 viterbox/venv/bin/python scripts/story_pipeline/mop_soldier_glossary.py \\
    --from-chapter 35 --to-chapter 45 --apply
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = Path(__file__).resolve().parent
for p in (str(ROOT), str(SCRIPT_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from story_db.story_pipeline_db import repository as repo
from story_db.story_pipeline_db.db import connect
from platform_notice_strip import strip_platform_notices

STORY_ID = "0f3e3695-cb82-4e51-bc60-9d766c206f4e"

# Safe glossary surfaces — no rank semantics.
_SAFE: list[tuple[str, re.Pattern[str], str]] = [
    (
        "affinity_long",
        re.compile(r"khả năng liên kết nguyên tố", re.IGNORECASE),
        "Affinity",
    ),
    (
        "march_vi_mixed",
        re.compile(r"March của Chiến binh", re.IGNORECASE),
        "Soldier's March",
    ),
    # Rank left in English (ch145) — always safe surface mop.
    (
        "private_en",
        re.compile(r"\bPrivate\b"),
        "binh nhì",
    ),
    (
        "sergeant_en",
        re.compile(r'([“"])Sergeant([,”"])'),
        r"\1Trung sĩ\2",
    ),
    # Model mistranslation: CALM DOWN → cám ơn (ch157)
    (
        "calm_down_cam_on",
        re.compile(r"MỌI NGƯỜI HÃY CÁM ƠN!"),
        "MỌI NGƯỜI BÌNH TĨNH!",
    ),
    (
        "mercenary_en",
        re.compile(r"\bmercenary\b", re.IGNORECASE),
        "lính đánh thuê",
    ),
    (
        "v_yes",
        re.compile(r"\bV-yes\b"),
        "Vâng",
    ),
    (
        "dien_ra_anh_ta",
        re.compile(r"Quá trình diễn ra anh ta như trước"),
        "Quá trình diễn ra như trước",
    ),
    (
        "dang_xu_ly_xong",
        re.compile(r"và những người khác đang xử lý xong"),
        "và xử lý xong những kẻ còn lại",
    ),
]

# Semantic repairs — require EN evidence (Codex: not unconditional _SAFE).
_SAFE_GATED: list[tuple[str, re.Pattern[str], re.Pattern[str], str]] = [
    (
        "quan_vuong",
        re.compile(r"\bRoyal\s+Army\b", re.I),
        re.compile(r"\bquân vương\b", re.IGNORECASE),
        "quân đội hoàng gia",
    ),
]

# Phrase mop needing aligned EN (not chapter-wide Capt flag alone).
_PHRASE_EN_GATED: list[tuple[str, re.Pattern[str], re.Pattern[str], str]] = [
    (
        "gap_trung_ta_cpt",
        re.compile(r"(?i)\b(?:see|meet|met|seeing)\s+the\s+captain\b"),
        re.compile(r"(?i)gặp Trung tá"),
        "gặp Đại úy",
    ),
    (
        "trung_ta_cung_thieu_uy_cpt",
        re.compile(r"(?i)\bcaptain\s+and\s+lieutenant\b"),
        re.compile(r"(?i)Trung\s*tá cùng Thiếu\s*úy"),
        "Đại úy cùng Thiếu úy",
    ),
    (
        "nhin_ve_phia_trung_ta_cpt",
        re.compile(r"(?i)\blook(?:ed|ing)?\s+(?:at|toward|towards)\s+the\s+captain\b"),
        re.compile(r"(?i)nhìn về phía Trung tá"),
        "nhìn về phía Đại úy",
    ),
]

# RR author revision lead-in — only when EN source also has the edit note.
_AUTHOR_EDIT_EN = re.compile(
    r"(?is)\bI made a small change\b|\bHere'?s the edited paragraph\b|"
    r"\badded a short scene where\b.{0,40}\bedited paragraph\b",
)
_AUTHOR_EDIT_VI = re.compile(
    r"(?m)^(Tôi đã chỉnh sửa[^\n]*(?:chương trước|đoạn đã chỉnh)[^\n]*\n+)"
    r"(?:Đây là đoạn đã chỉnh sửa:\s*\n+)?",
)

# (tag, need_flags, forbid_flags, pattern, replace)
# need_flags: all must be true in raw; forbid_flags: any true → skip.
_RANK_RULES: list[tuple[str, frozenset[str], frozenset[str], re.Pattern[str], str]] = [
    (
        "clifford_lt",
        frozenset({"lieutenant"}),
        frozenset(),
        re.compile(r"\b[Tt]hiếu tá Clifford\b"),
        "Thiếu úy Clifford",
    ),
    (
        "clifford_lt2",
        frozenset({"lieutenant"}),
        frozenset(),
        re.compile(r"\b[Tt]rung tá Clifford\b"),
        "Thiếu úy Clifford",
    ),
    (
        "farid_joke",
        frozenset(),
        frozenset({"major"}),
        re.compile(r"\b[Tt]hiếu tá Farid\b"),
        "Farid",
    ),
    (
        "sir_major_tease",
        frozenset(),
        frozenset({"major"}),
        re.compile(r"\bngài thiếu tá\b", re.IGNORECASE),
        "ngài",
    ),
    (
        "intel_captain",
        frozenset({"captain"}),
        frozenset({"major", "lieutenant"}),
        re.compile(r"\b[Tt]rung tá của [Bb]ộ phận [Tt]ình báo\b"),
        "Đại úy của Bộ phận Tình báo",
    ),
    (
        "intel_captain2",
        frozenset({"captain"}),
        frozenset({"major", "lieutenant"}),
        re.compile(r"\btrung tá của bộ phận Tình báo\b", re.IGNORECASE),
        "đại úy của bộ phận Tình báo",
    ),
    (
        "captain_q",
        frozenset({"captain"}),
        frozenset({"major", "lieutenant"}),
        re.compile(r'"Trung tá\?', re.IGNORECASE),
        '"Đại úy?',
    ),
    (
        "a_captain_down",
        frozenset({"captain"}),
        frozenset({"major", "lieutenant"}),
        re.compile(r"\bmột trung tá lại xuống\b", re.IGNORECASE),
        "một đại úy lại xuống",
    ),
    (
        "sgt_and_lt",
        frozenset({"sergeant", "lieutenant"}),
        frozenset({"major"}),
        re.compile(r"\btrung sĩ và thiếu tá\b", re.IGNORECASE),
        "trung sĩ và thiếu úy",
    ),
    (
        "lt_and_sgt",
        frozenset({"sergeant", "lieutenant"}),
        frozenset({"major"}),
        re.compile(r"\bthiếu tá và trung sĩ\b", re.IGNORECASE),
        "thiếu úy và trung sĩ",
    ),
    (
        "cpt_or_lt",
        frozenset({"captain", "lieutenant"}),
        frozenset({"major"}),
        re.compile(r"\btrung tá hay thiếu tá\b", re.IGNORECASE),
        "đại úy hay thiếu úy",
    ),
    (
        "cpt_or_lt2",
        frozenset({"captain", "lieutenant"}),
        frozenset({"major"}),
        re.compile(r"\bđại úy hay thiếu tá\b", re.IGNORECASE),
        "đại úy hay thiếu úy",
    ),
    (
        "one_lt_many_sgt",
        frozenset({"lieutenant", "sergeant"}),
        frozenset({"major"}),
        re.compile(r"\bmột thiếu tá, gần chục trung sĩ\b", re.IGNORECASE),
        "một thiếu úy, gần chục trung sĩ",
    ),
    (
        "lt_commander",
        frozenset({"lieutenant"}),
        frozenset({"major"}),
        re.compile(r"\bMột thiếu tá, chỉ huy\b"),
        "Một thiếu úy, chỉ huy",
    ),
    (
        "intro_to_lt",
        frozenset({"lieutenant"}),
        frozenset({"major"}),
        re.compile(r"\bgiới thiệu anh với thiếu tá\b", re.IGNORECASE),
        "giới thiệu anh với thiếu úy",
    ),
    (
        "so_captain",
        frozenset({"captain"}),
        frozenset({"major", "lieutenant"}),
        re.compile(r'"Vậy, thiếu tá,', re.IGNORECASE),
        '"Vậy, đại úy,',
    ),
    (
        "so_captain2",
        frozenset({"captain"}),
        frozenset({"major", "lieutenant"}),
        re.compile(r"\bVậy, thiếu tá,", re.IGNORECASE),
        "Vậy, đại úy,",
    ),
    (
        "addr_lt",
        frozenset({"lieutenant"}),
        frozenset({"major"}),
        re.compile(r"C[─\-]Thiếu tá\b"),
        "Thiếu úy",
    ),
    (
        "yes_sir_lt",
        frozenset({"lieutenant"}),
        frozenset({"major"}),
        re.compile(r"Vâng,\s*thưa trung sĩ!", re.IGNORECASE),
        "Vâng, thưa ngài!",
    ),
    (
        "sir_trung_ta_lt",
        frozenset({"lieutenant"}),
        frozenset({"major"}),
        re.compile(r"(?i)thưa trung tá"),
        "thưa thiếu úy",
    ),
    (
        "with_trung_ta_lt",
        frozenset({"lieutenant"}),
        frozenset({"major"}),
        re.compile(r"(?i)với Trung tá"),
        "với Thiếu úy",
    ),
    (
        "khi_trung_ta_cpt",
        frozenset({"captain"}),
        frozenset({"major", "lieutenant"}),
        re.compile(r"Khi Trung tá nói"),
        "Khi Đại úy nói",
    ),
    (
        "em_biet_on_lt",
        frozenset({"lieutenant"}),
        frozenset({"major"}),
        re.compile(r"(?i)biết ơn trung tá"),
        "biết ơn thiếu úy",
    ),
    (
        "trung_ta_cho_phep_lt",
        frozenset({"lieutenant"}),
        frozenset({"major"}),
        re.compile(r"(?i)trung tá đã cho phép"),
        "thiếu úy đã cho phép",
    ),
    (
        "fortress_captains",
        frozenset({"captain"}),
        frozenset({"major", "lieutenant"}),
        re.compile(r"(?i)các trung tá trại"),
        "các đại úy thành trì",
    ),
    # Context / named referents (Codex: no bare broaden when Captain+Lt mixed).
    (
        "trung_ta_cicero_lt",
        frozenset({"lieutenant"}),
        frozenset({"major"}),
        re.compile(r"(?i)Trung\s*tá\s+Cicero"),
        "Thiếu úy Cicero",
    ),
    # Named Captains — OK with Lt present (Tellus/Petrae never Lt).
    (
        "trung_ta_tellus_cpt",
        frozenset({"captain"}),
        frozenset({"major"}),
        re.compile(r"(?i)Trung\s*tá\s+Tellus"),
        "Đại úy Tellus",
    ),
    (
        "trung_ta_petrae_cpt",
        frozenset({"captain"}),
        frozenset({"major"}),
        re.compile(r"(?i)Trung\s*tá\s+Petrae"),
        "Đại úy Petrae",
    ),
    # Senior Lieutenant names mislabeled Trung tá (ch197/202)
    (
        "trung_ta_torquatus_lt",
        frozenset({"lieutenant"}),
        frozenset({"major"}),
        re.compile(r"(?i)Trung\s*tá\s+Torquatus"),
        "Thiếu úy Torquatus",
    ),
    (
        "trung_ta_caeso_lt",
        frozenset({"lieutenant"}),
        frozenset({"major"}),
        re.compile(r"(?i)Trung\s*tá\s+Caeso"),
        "Thiếu úy Caeso",
    ),
    (
        "trung_ta_scaevola_lt",
        frozenset({"lieutenant"}),
        frozenset({"major"}),
        re.compile(r"(?i)Trung\s*tá\s+Scaevola"),
        "Thiếu úy Scaevola",
    ),
    (
        "cpt_stepped_out",
        frozenset({"captain"}),
        frozenset({"major", "lieutenant"}),
        re.compile(r"(?i)Sau đó,\s*Trung\s*tá\s+bước ra"),
        "Sau đó, Đại úy bước ra",
    ),
    (
        "cpt_men_said",
        frozenset({"captain"}),
        frozenset({"major", "lieutenant"}),
        re.compile(
            "(?i)((?:\"|\u201c)Các anh,(?:\"|\u201d)\\s*)Trung\\s*tá(\\s+nói)"
        ),
        r"\1Đại úy\2",
    ),
    (
        "cpt_my_and_his",
        frozenset({"captain"}),
        frozenset({"major", "lieutenant"}),
        re.compile(r"(?i)của tôi và của Trung\s*tá"),
        "của tôi và của Đại úy",
    ),
    (
        "cpt_why_assign",
        frozenset({"captain"}),
        frozenset({"major", "lieutenant"}),
        re.compile(r"(?i)tại sao Trung\s*tá lại giao"),
        "tại sao Đại úy lại giao",
    ),
    (
        "cpt_and_i",
        frozenset({"captain"}),
        frozenset({"major", "lieutenant"}),
        re.compile(r'(?i)(["\u201c]?)Trung\s*tá và tôi'),
        r"\1Đại úy và tôi",
    ),
    (
        "cpt_hold_ceremony",
        frozenset({"captain"}),
        frozenset({"major", "lieutenant"}),
        re.compile(r"(?i)Trung\s*tá sẽ tổ chức"),
        "Đại úy sẽ tổ chức",
    ),
    (
        "cpt_announced_tide",
        frozenset({"captain"}),
        frozenset({"major", "lieutenant"}),
        re.compile(r"(?i)khi Trung\s*tá thông báo"),
        "khi Đại úy thông báo",
    ),
    (
        "cpt_had_plan",
        frozenset({"captain"}),
        frozenset({"major", "lieutenant"}),
        re.compile(r"(?i)hoặc là Trung\s*tá đã có kế hoạch"),
        "hoặc là Đại úy đã có kế hoạch",
    ),
    # Model naval calque: captain → thuyền trưởng (Soldier ch164/167)
    (
        "captain_thuyen_truong",
        frozenset({"captain"}),
        frozenset({"major"}),
        re.compile(r"\bthuyền trưởng\b", re.IGNORECASE),
        "đại úy",
    ),
    (
        "captain_thuyen_truong_cap",
        frozenset({"captain"}),
        frozenset({"major"}),
        re.compile(r"\bThuyền trưởng\b"),
        "Đại úy",
    ),
    (
        "thuong_si_peter_sgt",
        frozenset({"sergeant"}),
        frozenset({"major", "master_sergeant", "staff_sergeant", "first_sergeant"}),
        re.compile(r"(?i)Thượng\s*sĩ\s+Peter"),
        "Trung sĩ Peter",
    ),
    (
        "trung_ta_fenward_sgt",
        frozenset({"sergeant"}),
        frozenset({"major", "master_sergeant", "staff_sergeant", "first_sergeant"}),
        re.compile(r"(?i)trung\s*tá\s+Fenward"),
        "Trung sĩ Fenward",
    ),
]

def _raw_flags(raw: str) -> dict[str, bool]:
    r = raw or ""
    # Strip civilian "major events/changes/…" so Capt/Lt mop is not blocked (Codex FP).
    r_rank = re.sub(
        r"\bmajor\s+(?:events?|changes?|problems?|issues?|differences?|"
        r"parts?|roles?|factors?|reasons?|points?|concerns?|things?|nodes?|"
        r"clans?|attacks?|wars?|breakthroughs?)\b",
        " ",
        r,
        flags=re.I,
    )
    # "Major Clan X" / "their major clans" — org name, not army rank.
    r_rank = re.sub(r"\bMajor\s+Clans?\b", " ", r_rank)
    r_rank = re.sub(r"\ba\s+major\s+(?:attack|war|breakthrough)\b", " ", r_rank, flags=re.I)
    return {
        # Rank title only — never bare "major concerns/events" (civilian adj).
        # "Major X" must stay case-sensitive; "a/the major(s)" = rank.
        "major": bool(
            re.search(r"\b(?:the|a|an)\s+majors?\b", r_rank, re.I)
            or re.search(r"\bMajor\s+[A-ZÁÀẢÃẠ]", r_rank)
            or re.search(r"\bmajors\b", r_rank, re.I)
        ),
        "lieutenant": bool(re.search(r"\blieutenants?\b", r_rank, re.I)),
        "sergeant": bool(re.search(r"\bsergeants?\b", r_rank, re.I)),
        "captain": bool(re.search(r"\bcaptains?\b", r_rank, re.I)),
        # Compound EN ranks — Thượng sĩ may be intentional; never mop via sergeant rules.
        "master_sergeant": bool(re.search(r"\bmaster\s+sergeants?\b", r_rank, re.I)),
        "staff_sergeant": bool(re.search(r"\bstaff\s+sergeants?\b", r_rank, re.I)),
        "first_sergeant": bool(re.search(r"\bfirst\s+sergeants?\b", r_rank, re.I)),
    }


def _flags_ok(
    flags: dict[str, bool], need: frozenset[str], forbid: frozenset[str]
) -> bool:
    if any(flags.get(f) for f in forbid):
        return False
    return all(flags.get(f) for f in need)


def mop_text(raw: str, polished: str) -> tuple[str, list[str]]:
    """Return (new_text, correction tags)."""
    text = polished or ""
    if not text.strip():
        return text, []
    corr: list[str] = []
    out = text
    flags = _raw_flags(raw)
    raw_s = raw or ""

    cleaned, wm_n = strip_platform_notices(out)
    if wm_n:
        out = cleaned
        corr.append(f"platform_notice×{wm_n}")

    for tag, pat, repl in _SAFE:
        out2, n = pat.subn(repl, out)
        if n:
            out = out2
            corr.append(f"{tag}×{n}")

    for tag, en_pat, vi_pat, repl in _SAFE_GATED:
        if not en_pat.search(raw_s):
            continue
        # Royal Army elsewhere must not rewrite a real king (Codex).
        if tag == "quan_vuong" and re.search(r"(?i)\bthe\s+king\b|\bkings?\b", raw_s):
            continue
        out2, n = vi_pat.subn(repl, out)
        if n:
            out = out2
            corr.append(f"{tag}×{n}")

    if _AUTHOR_EDIT_EN.search(raw_s) and _AUTHOR_EDIT_VI.search(out):
        out2, n = _AUTHOR_EDIT_VI.subn("", out)
        if n:
            out = re.sub(r"\n{3,}", "\n\n", out2)
            corr.append(f"author_edit_note×{n}")

    for tag, need, forbid, pat, repl in _RANK_RULES:
        if not _flags_ok(flags, need, forbid):
            continue
        out2, n = pat.subn(repl, out)
        if n:
            out = out2
            corr.append(f"{tag}×{n}")

    # Phrase mop: gap/nhin only when Lt is absent (Codex: no chapter-wide Capt
    # hit rewriting named/saw Lt). "Captain and Lieutenant" collocation is OK.
    if not flags["major"]:
        for tag, en_pat, vi_pat, repl in _PHRASE_EN_GATED:
            if not en_pat.search(raw_s):
                continue
            if tag in ("gap_trung_ta_cpt", "nhin_ve_phia_trung_ta_cpt") and flags[
                "lieutenant"
            ]:
                continue
            out2, n = vi_pat.subn(repl, out)
            if n:
                out = out2
                corr.append(f"{tag}×{n}")

    # Bare thiếu tá only when no Major in EN (prefer Lt).
    if not flags["major"] and re.search(r"(?i)\bthiếu tá\b", out):
        if flags["lieutenant"]:
            out2, n = re.subn(r"(?i)\bthiếu tá\b", "thiếu úy", out)
            if n:
                out = out2
                corr.append(f"bare_lt×{n}")
        elif flags["sergeant"]:
            out2, n = re.subn(r"(?i)\bthiếu tá\b", "trung sĩ", out)
            if n:
                out = out2
                corr.append(f"bare_sgt×{n}")
        elif flags["captain"]:
            out2, n = re.subn(r"(?i)\bthiếu tá\b", "đại úy", out)
            if n:
                out = out2
                corr.append(f"bare_cpt×{n}")

    # trung úy is never Soldier glossary Lt (canonical = thiếu úy).
    if flags["lieutenant"] and re.search(r"(?i)\btrung úy\b", out):

        def _trung_uy_repl(m: re.Match[str]) -> str:
            return "Thiếu úy" if m.group(0)[0].isupper() else "thiếu úy"

        out2, n = re.subn(r"(?i)\btrung úy\b", _trung_uy_repl, out)
        if n:
            out = out2
            corr.append(f"trung_uy_to_thieu_uy×{n}")

    # Captain-only "Yes, sir!" → không đổi thưa thiếu úy đúng khi Lt cũng có mặt.
    if (
        flags["captain"]
        and not flags["major"]
        and not flags["lieutenant"]
        and re.search(r'(?i)\byes,?\s*sir\b', raw_s)
    ):
        out2, n = re.subn(
            r"(?i)Vâng,\s*thưa thiếu úy!",
            "Vâng, thưa đại úy!",
            out,
        )
        if n:
            out = out2
            corr.append(f"yes_sir_cpt×{n}")

    # Bare trung tá only when exactly one of Capt/Lt is present in EN
    # (Codex: no chapter-wide dominance wipe — mislabels minority officers).
    if not flags["major"] and re.search(r"(?i)\btrung tá\b", out):
        if flags["captain"] and not flags["lieutenant"]:
            out2, n = re.subn(r"(?i)\btrung tá\b", "đại úy", out)
            if n:
                out = out2
                corr.append(f"bare_trung_ta_cpt×{n}")
        elif flags["lieutenant"] and not flags["captain"]:
            out2, n = re.subn(r"(?i)\btrung tá\b", "thiếu úy", out)
            if n:
                out = out2
                corr.append(f"bare_trung_ta_lt×{n}")

    if flags["captain"] and not flags["major"]:
        out2, n = re.subn(
            r"(?i)Tốt\.\s*Thiếu úy đang siết",
            "Tốt. Đại úy đang siết",
            out,
        )
        if n:
            out = out2
            corr.append(f"captain_discipline×{n}")
        out2, n = re.subn(
            r"(?i)Tốt\.\s*Thiếu tá đang siết",
            "Tốt. Đại úy đang siết",
            out,
        )
        if n:
            out = out2
            corr.append(f"captain_discipline×{n}")

    out = re.sub(r"(?<=[\.\?\!\"\u201c]\s)thiếu úy\b", "Thiếu úy", out)
    out = re.sub(r"(?<=[\.\?\!\"\u201c]\s)đại úy\b", "Đại úy", out)
    out = re.sub(r"(?<=[\.\?\!\"\u201c]\s)trung sĩ\b", "Trung sĩ", out)
    out = re.sub(r"^thiếu úy\b", "Thiếu úy", out, flags=re.M)
    out = re.sub(r"^đại úy\b", "Đại úy", out, flags=re.M)

    # Pipeline leaks (JSON line_id / 『』) — same auto-mop pass as glossary.
    try:
        from strip_pipeline_artifacts import strip_pipeline_artifacts

        out2, art = strip_pipeline_artifacts(out)
        if art:
            out = out2
            corr.extend(art)
    except Exception:
        pass

    return out, corr


def save_polish_cas(chapter_id: str, expected: str, polished: str) -> bool:
    """Compare-and-swap polished text. Returns False if concurrent write won."""
    text = (polished or "").strip()
    if not text:
        raise ValueError("refusing empty polished_text_content")
    row = repo.update_chapter_polished_if_unchanged(
        str(chapter_id),
        expected_polished_text=expected,
        polished_text_content=text,
        clear_audio=True,
    )
    return row is not None


def mop_chapter_by_number(story_id: str, chapter_number: int) -> list[str]:
    """Load one chapter, mop, CAS-save. Returns corr tags (empty if no-op)."""
    with connect() as conn:
        row = conn.execute(
            """
            SELECT id, polished_text_content, raw_text_content
            FROM chapters
            WHERE story_id = %s::uuid AND chapter_number = %s
              AND coalesce(polished_text_content, '') <> ''
            """,
            (story_id, chapter_number),
        ).fetchone()
    if not row:
        return []
    raw = row["raw_text_content"] or ""
    text = row["polished_text_content"] or ""
    fixed, corr = mop_text(raw, text)
    if not corr or fixed == text:
        return []
    ok = save_polish_cas(str(row["id"]), text, fixed)
    if not ok:
        print(f"[mop] ch{chapter_number} CAS skip (concurrent)", flush=True)
        return []
    return corr


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--story-id", default=STORY_ID)
    ap.add_argument("--from-chapter", type=int, default=1)
    ap.add_argument("--to-chapter", type=int, default=200)
    ap.add_argument(
        "--apply",
        action="store_true",
        default=os.environ.get("APPLY") == "1",
    )
    args = ap.parse_args()

    writes = 0
    touched = 0
    skipped_cas = 0
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT id, chapter_number, polished_text_content, raw_text_content
            FROM chapters
            WHERE story_id = %s::uuid
              AND chapter_number BETWEEN %s AND %s
              AND coalesce(polished_text_content, '') <> ''
            ORDER BY chapter_number
            """,
            (args.story_id, args.from_chapter, args.to_chapter),
        ).fetchall()

    for row in rows:
        ch = int(row["chapter_number"])
        raw = row["raw_text_content"] or ""
        text = row["polished_text_content"] or ""
        fixed, corr = mop_text(raw, text)
        if not corr or fixed == text:
            continue
        touched += 1
        print(f"ch{ch:03d}: {', '.join(corr)}")
        if args.apply:
            ok = save_polish_cas(str(row["id"]), text, fixed)
            if ok:
                writes += 1
            else:
                skipped_cas += 1
                print(f"ch{ch:03d}: SKIP cas mismatch (concurrent polish)")

    mode = "APPLY" if args.apply else "DRY"
    print(
        f"[{mode}] touched={touched} writes={writes} "
        f"cas_skip={skipped_cas} / scanned={len(rows)}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
