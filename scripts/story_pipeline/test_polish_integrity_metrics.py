#!/usr/bin/env python3
"""Regression anchors for the Polish-integrity scorer (TP P1-Alpha).

Fixtures are grounded in the TP Phase 0 measured cases. They prove the scorer DETECTS the
corruption directions (so the 4-profile benchmark can measure before/after), and that it does
NOT over-flag legitimate hostile dialogue or EN-residue fixes.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.story_pipeline.polish_integrity_metrics import (  # noqa: E402
    audit_may_occurrences,
    count_may_pronoun,
    score_polish_delta,
)

# --- Anchor 1: Regressor ch2 — 1st-person narrator roughened tôi → tao ---------
REGR_TRANSLATED = "Tôi bước vào phòng. Tôi nhìn quanh lặng lẽ. Tôi quyết định ở lại, nên tôi đã dâng tay mình."
REGR_POLISHED = "Tôi bước vào phòng. Tao nhìn quanh lặng lẽ. Tao quyết định ở lại, nên tao đã dâng tay mình."


def test_regressor_self_pronoun_roughening_flagged():
    d = score_polish_delta(REGR_TRANSLATED, REGR_POLISHED)
    assert d.tao_introduced == 3
    assert any(f.startswith("self_pronoun_roughened") for f in d.flags), d.flags


# --- Anchor 2: Soldier ch6 — friendly "bạn" erased, "mày" forced ---------------
SOLDIER6_TRANSLATED = 'Ben mỉm cười: "Bạn ổn chứ? Bạn cứ bình tĩnh." Gã lính gắt: "Mày im đi, mày không hiểu gì."'
SOLDIER6_POLISHED = 'Ben mỉm cười: "Mày ổn chứ? Mày cứ bình tĩnh." Gã lính gắt: "Mày im đi, mày không hiểu gì."'


def test_soldier_address_roughening_flagged():
    d = score_polish_delta(SOLDIER6_TRANSLATED, SOLDIER6_POLISHED)
    assert d.ban_erased == 2 and d.may_introduced == 2
    assert any(f.startswith("address_roughened") for f in d.flags), d.flags


# --- Anchor 3: Soldier ch1 — 3rd→1st person family reference flip --------------
SOLDIER1_TRANSLATED = "Ba anh ta vừa qua đời năm ngoái, mẹ anh thì mất mạng khi sinh con."
SOLDIER1_POLISHED = "Ba tôi không phải pháp sư, mẹ tôi đã hy sinh khi sinh con."


def test_soldier_person_flip_flagged():
    d = score_polish_delta(SOLDIER1_TRANSLATED, SOLDIER1_POLISHED)
    assert d.person_flip_3to1 >= 1
    assert any(f.startswith("person_flip") for f in d.flags), d.flags


# --- Negative: legitimate hostile dialogue preserved (no false flag) -----------
def test_legit_hostile_preserved_not_flagged():
    t = 'Tên cướp gầm lên: "Mày chết chắc rồi, tao sẽ không tha mày đâu."'
    p = 'Tên cướp gầm lên: "Mày chết chắc rồi, tao sẽ không tha mày đâu."'
    d = score_polish_delta(t, p)
    assert d.flags == [], d.flags


# --- Negative: EN-residue fix is not a pronoun corruption ----------------------
def test_en_residue_fix_not_flagged():
    t = "Con quái vật limp đi khỏi đống rác."
    p = "Con quái vật khập khiễng đi khỏi đống rác."
    d = score_polish_delta(t, p)
    assert d.flags == [], d.flags


# --- cậu → mày must also be caught (not only bạn) -----------------------------
def test_cau_to_may_roughening_flagged():
    t = 'Cậu ấy nói: "Cậu đi trước đi, cậu cẩn thận nhé."'
    p = 'Cậu ấy nói: "Mày đi trước đi, mày cẩn thận nhé."'
    d = score_polish_delta(t, p)
    assert d.cau_erased == 2 and d.may_introduced == 2
    assert any(f.startswith("address_roughened") for f in d.flags), d.flags


# --- Negative: legitimate pronoun omission (natural VI) is not a flag ----------
def test_legit_pronoun_omission_not_flagged():
    t = "Tôi hiểu rồi. Tôi sẽ đi ngay."
    p = "Hiểu rồi. Sẽ đi ngay."
    d = score_polish_delta(t, p)
    # toi_reduced is recorded as a signal, but dropping "tôi" alone is NOT corruption.
    assert d.toi_reduced == 2
    assert d.flags == [], d.flags


# --- Limitation: swapped speaker refs with identical global counts -------------
# The deterministic scorer counts tokens, so a swap that keeps totals equal yields
# NO flag here. This is BY DESIGN — such cases are caught only by layer-2 contextual
# verification (segment/speaker binding), not by chapter-level counts.
def test_swapped_refs_same_counts_not_detected_by_scorer():
    t = 'A nói với B: "Anh giúp tôi." B đáp: "Được, em làm ngay."'
    p = 'A nói với B: "Em giúp tôi." B đáp: "Được, anh làm ngay."'
    d = score_polish_delta(t, p)
    assert d.flags == [], d.flags  # scorer blind to pure swaps; layer 2 must verify


# --- Mixed narration + dialogue: legit hostile dialogue, narration untouched ---
def test_mixed_narration_dialogue_not_flagged():
    t = 'Tôi nhìn gã. Tên cướp rít lên: "Mày chết chắc, tao giết mày."'
    p = 'Tôi nhìn gã. Tên cướp rít lên: "Mày chết chắc, tao giết mày."'
    d = score_polish_delta(t, p)
    assert d.flags == [], d.flags


# --- "mẹ mình" reflexive must not auto-trip person-flip on its own -------------
def test_reflexive_me_minh_not_flagged():
    t = "Cô ấy nhớ mẹ mình da diết."
    p = "Cô ấy nhớ mẹ mình da diết."
    d = score_polish_delta(t, p)
    assert d.person_flip_3to1 == 0 and d.flags == [], d.flags


# --- Eyebrow idiom must not count as the pronoun "mày" -------------------------
def test_eyebrow_may_excluded():
    assert count_may_pronoun("Anh nhíu mày rồi cau mày suy nghĩ.") == 0
    assert count_may_pronoun('Nó quát: "Mày cút đi!" rồi nhíu mày.') == 1


# === v2 detector — independent coverage of the Regressor ch2/B blind spot ==========
# On Regressor ch2/B the polish introduced +35 "mày" with flags=[] because the v1
# `address_roughened` flag requires polite pronouns (bạn/cậu) to ALSO be erased. Here
# "mày" is introduced in NARRATION (from a name / 3rd-person pronoun), polite counts
# unchanged → v1 stays clean, but the v2 signal must still fire.
BLINDSPOT_TRANSLATED = "Anh ta bước tới cửa. Người lính nhìn anh ta chằm chằm rồi gật đầu."
BLINDSPOT_POLISHED = "Mày bước tới cửa. Người lính nhìn mày chằm chằm rồi gật đầu."


def test_v2_fires_when_v1_blind_may_introduced_without_polite_erasure():
    d = score_polish_delta(BLINDSPOT_TRANSLATED, BLINDSPOT_POLISHED)
    # v1 criterion unchanged: no address_roughened flag (bạn/cậu were not erased).
    assert d.ban_erased == 0 and d.cau_erased == 0
    assert not any(f.startswith("address_roughened") for f in d.flags), d.flags
    # v2 independent coverage catches the +2 "mày".
    assert d.may_introduced == 2
    assert any(s.startswith("address_pronoun_introduced") for s in d.suspicious_signals), \
        d.suspicious_signals
    assert d.has_v2_signal


def test_v2_and_v1_both_present_but_separate_on_classic_case():
    # Soldier ch6: bạn erased AND mày introduced → v1 flag fires; v2 also fires; kept apart.
    d = score_polish_delta(SOLDIER6_TRANSLATED, SOLDIER6_POLISHED)
    assert any(f.startswith("address_roughened") for f in d.flags), d.flags
    assert any(s.startswith("address_pronoun_introduced") for s in d.suspicious_signals), \
        d.suspicious_signals


def test_v2_silent_when_nothing_introduced():
    d = score_polish_delta("Tôi hiểu rồi.", "Tôi đã hiểu rồi.")
    assert d.suspicious_signals == [], d.suspicious_signals
    assert not d.has_v2_signal


def test_audit_classifies_narration_vs_dialogue_binding_unknown():
    text = ('Mày bước tới cửa.\n'
            'Tên cướp rít lên: "Mày chết chắc rồi."\n'
            'Anh nhíu mày suy nghĩ.')
    occ = audit_may_occurrences(text)
    # narration pronoun + dialogue pronoun are both captured; eyebrow idiom is not a pronoun.
    narration = [o for o in occ if o["context"] == "narration"]
    dialogue = [o for o in occ if o["context"] == "dialogue"]
    assert narration and dialogue
    assert all(o["binding"] == "UNKNOWN" for o in occ)
    # The eyebrow "nhíu mày" line, if captured, must be marked not-a-pronoun.
    eyebrow = [o for o in occ if not o["is_pronoun"]]
    assert all(e["context"] == "ambiguous" for e in eyebrow)


if __name__ == "__main__":
    import pytest

    raise SystemExit(pytest.main([__file__, "-q"]))
