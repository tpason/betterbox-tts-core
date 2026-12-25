#!/usr/bin/env python3
"""TP T1 — terminology-safe policy tests (POLISH_SAFE_TERMINOLOGY_MOP).

Positive + negative fixtures covering BOTH the ordinary meanings (that must be preserved) and the
legitimate genre/entity surfaces (that must still be corrected). Verifies:
- OFF by default → identical to historical blanket auto-fix (no behaviour change).
- ON → ambiguous ordinary-language surfaces (hồi phục/thế kỷ) preserved; entity surface
  (trọng sinh) still corrected.
- gate severity: ON → ambiguous golden rules downgraded blocking→warning (gate compatibility).
- idempotency, flag-OFF compatibility.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import golden_term_checklist as gt  # noqa: E402


@pytest.fixture(autouse=True)
def _clear_flag(monkeypatch):
    monkeypatch.delenv("POLISH_SAFE_TERMINOLOGY_MOP", raising=False)
    yield


def _on(monkeypatch):
    monkeypatch.setenv("POLISH_SAFE_TERMINOLOGY_MOP", "1")


# ── flag reader ──────────────────────────────────────────────────────────────

def test_flag_off_by_default():
    assert gt.safe_terminology_mop_enabled() is False


def test_flag_on(monkeypatch):
    _on(monkeypatch)
    assert gt.safe_terminology_mop_enabled() is True


# ── auto-fix: OFF (legacy blanket) ──────────────────────────────────────────

def test_off_coerces_hoi_phuc():
    out, n = gt.apply_golden_auto_fixes("khả năng hồi phục của tôi", profile="korean_cultivation_regressor")
    assert "hồi quy" in out and "hồi phục" not in out  # lowercase surface → lowercase canonical
    assert n == 1


def test_off_coerces_the_ky():
    out, n = gt.apply_golden_auto_fixes("nhân viên văn phòng thế kỷ 21", profile="korean_cultivation_regressor")
    assert "ấn quyết" in out and "thế kỷ" not in out
    assert n == 1


# ── auto-fix: ON (safe) preserves ambiguous ordinary surfaces ────────────────

def test_on_preserves_hoi_phuc(monkeypatch):
    _on(monkeypatch)
    out, n = gt.apply_golden_auto_fixes("khả năng hồi phục của tôi", profile="korean_cultivation_regressor")
    assert out == "khả năng hồi phục của tôi"  # unchanged — healing sense preserved
    assert "Hồi Quy" not in out
    assert n == 0


def test_on_preserves_the_ky_century(monkeypatch):
    _on(monkeypatch)
    out, n = gt.apply_golden_auto_fixes("luyện võ hơn một thế kỷ", profile="korean_cultivation_regressor")
    assert out == "luyện võ hơn một thế kỷ"  # century preserved
    assert "Ấn Quyết" not in out
    assert n == 0


def test_on_preserves_the_ky_with_number(monkeypatch):
    _on(monkeypatch)
    out, _ = gt.apply_golden_auto_fixes("nhân viên văn phòng thế kỷ 21", profile="korean_cultivation_regressor")
    assert out == "nhân viên văn phòng thế kỷ 21"


# ── auto-fix: ON still corrects the entity-specific genre surface ────────────

def test_on_still_corrects_trong_sinh(monkeypatch):
    _on(monkeypatch)
    out, n = gt.apply_golden_auto_fixes("đây là một câu chuyện trọng sinh", profile="korean_cultivation_regressor")
    assert "hồi quy" in out and "trọng sinh" not in out  # genre term still canonicalized
    assert n == 1


def test_on_mixed_preserve_and_correct(monkeypatch):
    _on(monkeypatch)
    text = "khả năng hồi phục ở thế kỷ 21, nhưng đây là trọng sinh"
    out, n = gt.apply_golden_auto_fixes(text, profile="korean_cultivation_regressor")
    assert "hồi phục" in out and "thế kỷ" in out  # ordinary preserved
    assert "hồi quy" in out and "trọng sinh" not in out  # entity corrected
    assert n == 1


# ── negative fixtures: legitimate canonical terms untouched both modes ───────

def test_canonical_terms_untouched_off():
    text = "Người Hồi Quy dùng Ấn Quyết để tu luyện"
    out, n = gt.apply_golden_auto_fixes(text, profile="korean_cultivation_regressor")
    assert out == text and n == 0  # already-correct canonical surfaces are not re-touched


def test_canonical_terms_untouched_on(monkeypatch):
    _on(monkeypatch)
    text = "Người Hồi Quy dùng Ấn Quyết để tu luyện"
    out, n = gt.apply_golden_auto_fixes(text, profile="korean_cultivation_regressor")
    assert out == text and n == 0


def test_other_profile_noop_both_modes(monkeypatch):
    text = "khả năng hồi phục ở thế kỷ 21"
    out_off, n_off = gt.apply_golden_auto_fixes(text, profile="vietnamese_default")
    assert out_off == text and n_off == 0
    _on(monkeypatch)
    out_on, n_on = gt.apply_golden_auto_fixes(text, profile="vietnamese_default")
    assert out_on == text and n_on == 0


# ── idempotency ──────────────────────────────────────────────────────────────

def test_idempotent_safe(monkeypatch):
    _on(monkeypatch)
    text = "khả năng hồi phục ở thế kỷ 21, một chuyện trọng sinh"
    once, _ = gt.apply_golden_auto_fixes(text, profile="korean_cultivation_regressor")
    twice, n2 = gt.apply_golden_auto_fixes(once, profile="korean_cultivation_regressor")
    assert once == twice and n2 == 0


# ── gate severity: safe mode downgrades ambiguous rules blocking→warning ─────

def test_gate_blocks_ambiguous_when_off():
    findings = gt.run_golden_checklist(
        {"ch1": "khả năng hồi phục ở thế kỷ 21"}, profile="korean_cultivation_regressor",
        check_encouraged=False,
    )
    assert not gt.gate_passed(findings)  # blocking by default
    sev = {f.matched.lower(): f.severity for f in findings}
    assert sev.get("hồi phục") == "blocking"
    assert sev.get("thế kỷ") == "blocking"


def test_gate_downgrades_ambiguous_when_on(monkeypatch):
    _on(monkeypatch)
    findings = gt.run_golden_checklist(
        {"ch1": "khả năng hồi phục ở thế kỷ 21"}, profile="korean_cultivation_regressor",
        check_encouraged=False,
    )
    sev = {f.matched.lower(): f.severity for f in findings}
    assert sev.get("hồi phục") == "warning"  # preserved → not blocking
    assert sev.get("thế kỷ") == "warning"
    assert gt.gate_passed(findings)  # no blocking from the preserved ordinary surfaces


def test_gate_still_blocks_entity_and_en_when_on(monkeypatch):
    _on(monkeypatch)
    # trọng sinh (entity) + untranslated EN "Qi" must still block even in safe mode.
    findings = gt.run_golden_checklist(
        {"ch1": "một chuyện trọng sinh với Qi"}, profile="korean_cultivation_regressor",
        check_encouraged=False,
    )
    assert not gt.gate_passed(findings)
    matched = {f.matched.lower() for f in findings if f.severity == "blocking"}
    assert "trọng sinh" in matched
    assert "qi" in matched


# ── flag-OFF compatibility: identical to the pre-TP-T1 blanket table ─────────

def test_off_matches_full_blanket_table():
    # With the flag off, every surface in the combined table is still coerced.
    text = "hồi phục, trọng sinh, thế kỷ"
    out, n = gt.apply_golden_auto_fixes(text, profile="korean_cultivation_regressor")
    assert "hồi phục" not in out and "trọng sinh" not in out and "thế kỷ" not in out
    assert out.count("hồi quy") == 2 and "ấn quyết" in out  # lowercase surfaces → lowercase
    assert n == 3


def test_dead_title_case_rule_removal_is_off_neutral():
    """GPT A: removing the duplicate title-case (Trọng Sinh) rule must not change OFF behaviour.

    The IGNORECASE `trọng sinh` rule already handles every case of "Trọng Sinh"/"TRỌNG SINH" with
    correct casing via _case_vi_title, so the former title-case duplicate was dead.
    """
    import re

    orig = [
        (re.compile(r"\bhồi phục\b", re.I), "Hồi Quy", "hồi quy"),
        (re.compile(r"\btrọng sinh\b", re.I), "Hồi Quy", "hồi quy"),
        (re.compile(r"\bTrọng Sinh\b"), "Hồi Quy", "Hồi Quy"),  # the removed dead duplicate
        (re.compile(r"\bthế k[íỉỷ]\b", re.I), "Ấn Quyết", "ấn quyết"),
    ]

    def apply_orig(text):
        out = text
        for pat, ti, lo in orig:
            out = pat.sub(lambda m, t=ti, l=lo: gt._case_vi_title(m, title=t, lower=l), out)
        return out

    for t in ("Trọng Sinh giả", "TRỌNG SINH", "một chuyện trọng sinh",
              "hồi phục ở thế kỷ 21, Trọng Sinh"):
        cur, _ = gt.apply_golden_auto_fixes(t, profile="korean_cultivation_regressor")
        assert cur == apply_orig(t), f"OFF output drifted for {t!r}"


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
