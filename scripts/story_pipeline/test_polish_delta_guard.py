#!/usr/bin/env python3
"""TP P1-Alpha — conservative semantic delta guard behaviour (pure, no LLM)."""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for p in (str(ROOT), str(ROOT / "scripts" / "story_pipeline")):
    if p not in sys.path:
        sys.path.insert(0, p)

from polish_delta_guard import apply_semantic_delta_guard  # noqa: E402


def _on():
    os.environ["POLISH_SEMANTIC_DELTA_GUARD"] = "1"


def _off():
    os.environ.pop("POLISH_SEMANTIC_DELTA_GUARD", None)


def test_off_is_noop():
    _off()
    t = "Tôi đi.\nTôi về."
    p = "Tôi đi.\nTao về."
    out, rep = apply_semantic_delta_guard(t, p)
    assert out == p and rep.enabled is False


def test_narrator_self_pronoun_repaired():
    _on()
    try:
        t = "Tôi bước vào phòng.\nTôi quyết định ở lại, nên tôi đã dâng tay mình."
        p = "Tôi bước vào phòng.\nTao quyết định ở lại, nên tao đã dâng tay mình."
        out, rep = apply_semantic_delta_guard(t, p)
        assert rep.repaired_self_pronoun == 1 and rep.changed
        assert "tao" not in out.lower().split("\n")[1]
        assert out.split("\n")[1] == t.split("\n")[1]
    finally:
        _off()


def test_person_flip_segment_restored():
    _on()
    try:
        t = "Trời mưa suốt đêm.\nMẹ anh ta mất năm ngoái, cha anh ta bỏ đi."
        p = "Trời mưa suốt đêm.\nMẹ tôi mất năm ngoái, cha tôi bỏ đi."
        out, rep = apply_semantic_delta_guard(t, p)
        assert rep.restored_person_flip == 1 and rep.changed
        assert out.split("\n")[1] == t.split("\n")[1]
    finally:
        _off()


def test_dialogue_tao_left_unknown_not_blocked():
    _on()
    try:
        t = 'Tôi nói với nó điều đó.\n"Tôi không sợ," tôi đáp lại.'
        p = 'Tôi nói với nó điều đó.\n"Tao không sợ," tôi đáp lại.'
        out, rep = apply_semantic_delta_guard(t, p)
        assert rep.repaired_self_pronoun == 0
        assert rep.shadow_unknown == 1
        assert out == p  # dialogue tao kept; never hard-blocked here
    finally:
        _off()


def test_misaligned_segments_abort():
    _on()
    try:
        t = "A dòng một.\nB dòng hai."
        p = "A dòng một.\nB dòng hai.\nC dòng ba thừa."
        out, rep = apply_semantic_delta_guard(t, p)
        assert rep.aligned is False and out == p and not rep.changed
    finally:
        _off()


def test_legit_fluency_edit_untouched():
    _on()
    try:
        t = "Tôi đi.\nCon quái vật limp đi khỏi đống rác."
        p = "Tôi đi.\nCon quái vật khập khiễng đi khỏi đống rác."
        out, rep = apply_semantic_delta_guard(t, p)
        assert not rep.changed and out == p
    finally:
        _off()


if __name__ == "__main__":
    import pytest

    raise SystemExit(pytest.main([__file__, "-q"]))
