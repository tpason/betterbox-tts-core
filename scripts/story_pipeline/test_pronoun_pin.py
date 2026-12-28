#!/usr/bin/env python3
"""TP D2 — first-person pronoun-pin tests.

Normalizes the minority first-person pronoun to the story's dominant one, in narration
only, for genuinely first-person chapters. "ta" is ambiguous, so the dangerous cases
(3rd-person suffix `anh/cô/ông ta`, plural `chúng/người ta`, other characters' archaic
`ta` in dialogue, system/entity `[...]` messages, 3rd-person stories) must survive even
when the flag is ON. POLISH_SAFE_PRONOUN_PIN OFF must be byte-identical to legacy.
"""
import os
import sys
from pathlib import Path

import pytest

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import check_translation_quality as ctq  # noqa: E402


@pytest.fixture
def flag(monkeypatch):
    def _set(on: bool):
        if on:
            monkeypatch.setenv("POLISH_SAFE_PRONOUN_PIN", "1")
        else:
            monkeypatch.delenv("POLISH_SAFE_PRONOUN_PIN", raising=False)
    yield _set
    monkeypatch.delenv("POLISH_SAFE_PRONOUN_PIN", raising=False)


def _first_person_block(ta_lines: str) -> str:
    """A clearly first-person narration body (many 'tôi') + the lines under test."""
    base = "\n".join(f"Tôi bước đi trong im lặng, tôi nghĩ về ngày hôm đó lần thứ {i}." for i in range(25))
    return base + "\n" + ta_lines


# ---- flag drives everything; function is pure w.r.t. env at call time -----------

def test_pin_is_noop_regardless_until_called_through_flag(flag):
    # pin_first_person_pronoun itself always normalizes; callers gate on the flag.
    flag(False)
    assert ctq.safe_pronoun_pin_enabled() is False
    flag(True)
    assert ctq.safe_pronoun_pin_enabled() is True


# ---- genuine narrator drift IS normalized --------------------------------------

def test_narrator_ta_becomes_toi():
    text = _first_person_block("Ta mở mắt ra. Tuổi thể chất của ta giờ đã 59.")
    out, n = ctq.pin_first_person_pronoun(text)
    assert n == 2
    assert "Tôi mở mắt ra." in out
    assert "Tuổi thể chất của tôi giờ đã 59." in out


# ---- 3rd-person suffix / plural / idiom must NOT change -------------------------

def test_keeps_third_person_suffix_and_plural():
    text = _first_person_block(
        "Anh ta nhìn tôi. Cô ta mỉm cười. Chúng ta cùng đi. Người ta đồn rằng ông ta đã chết."
    )
    out, n = ctq.pin_first_person_pronoun(text)
    assert n == 0
    for keep in ("Anh ta", "Cô ta", "Chúng ta", "Người ta", "ông ta"):
        assert keep in out


# ---- another character's archaic "ta" in dialogue must NOT change ---------------

def test_keeps_npc_archaic_ta_when_addressing_second_person():
    # paragraph addresses "mày"/"ngươi" => NPC speech, skip its "ta"
    text = _first_person_block("Ta sẽ tha cho bọn mày, nhưng ngươi phải dâng máu cho ta.")
    out, n = ctq.pin_first_person_pronoun(text)
    assert n == 0
    assert "cho ta" in out
    assert "Ta sẽ tha" in out


def test_keeps_system_entity_bracket_message():
    text = _first_person_block("[Ý định của ta là mang người phụ nữ này đi.]")
    out, n = ctq.pin_first_person_pronoun(text)
    assert n == 0
    assert "[Ý định của ta là mang người phụ nữ này đi.]" in out


def test_keeps_quoted_dialogue_ta():
    text = _first_person_block('Ông lão nói: “Ta đã chờ ngươi từ lâu.”')
    out, n = ctq.pin_first_person_pronoun(text)
    assert n == 0
    assert "“Ta đã chờ ngươi từ lâu.”" in out


# ---- 1st-person-story gate: 3rd-person stories untouched -----------------------

def test_third_person_story_untouched():
    # no narrator first-person; only an NPC line with "ta" -> gate fails, no change
    text = "\n".join(
        "Hắn bước vào căn phòng tối và nhìn quanh một cách thận trọng." for _ in range(20)
    ) + '\nÔng ta nói: “Ta là chủ nhân nơi này.”'
    out, n = ctq.pin_first_person_pronoun(text)
    assert n == 0
    assert out == text


# ---- pin follows the dominant direction ----------------------------------------

def test_pins_to_ta_when_ta_dominant():
    base = "\n".join(f"Ta rút kiếm, ta tiến lên phía trước lần thứ {i}." for i in range(25))
    text = base + "\nTôi do dự một thoáng."
    out, n = ctq.pin_first_person_pronoun(text)
    assert n == 1
    assert "Ta do dự một thoáng." in out


# ---- detector tracks drift -----------------------------------------------------

def test_detector_flags_mixed_first_person():
    # base has 50 'tôi' (25 lines x2); need >=30% minority 'ta' to trip the detector.
    text = _first_person_block("\n".join("Ta nghĩ về chuyện đó." for _ in range(30)))
    assert ctq._has_pronoun_drift(text) is True


def test_detector_ignores_third_person_story():
    text = "\n".join("Hắn lặng lẽ quan sát khu rừng." for _ in range(20))
    assert ctq._has_pronoun_drift(text) is False


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
