#!/usr/bin/env python3
"""TP P1-Alpha: POLISH_CONSERVATIVE_REGISTER gate behaviour.

Proves the scene-emotion hostile-address rule is replaced by the relationship/source
anchored rule across the polish, translate and translate-EN genre addenda and the voice
rewriter — only when the flag is ON — while the legitimate "ngươi/mi" ban and non-western
genres are left intact.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for p in (str(ROOT), str(ROOT / "scripts" / "story_pipeline")):
    if p not in sys.path:
        sys.path.insert(0, p)

import genre_prompts as g  # noqa: E402
from novel_translation import polisher as P  # noqa: E402
from novel_translation import voice_rewriter as vr  # noqa: E402

OLD_VI = "Lời thoại thù địch"
OLD_EN = "HOSTILE DIALOGUE"
OLD_VOICE = "Thoại thù địch"
NEW_VI = "theo cảm xúc cảnh"
NEW_EN = "scene's emotion"


def _set(flag: bool):
    if flag:
        os.environ["POLISH_CONSERVATIVE_REGISTER"] = "1"
    else:
        os.environ.pop("POLISH_CONSERVATIVE_REGISTER", None)


def test_off_keeps_legacy_rule():
    _set(False)
    assert OLD_VI in g.get_polish_genre_addendum("western_fantasy")
    assert OLD_VI in g.get_translate_genre_addendum("western_fantasy")
    assert OLD_EN in g.get_translate_genre_addendum("western_fantasy", for_english_model=True)
    assert OLD_VOICE in vr._apply_conservative_register(
        vr._SYSTEM_VOICE_REWRITE.format(genre_note="x")
    )


def test_on_replaces_rule_everywhere():
    _set(True)
    try:
        pol = g.get_polish_genre_addendum("western_fantasy")
        tr = g.get_translate_genre_addendum("western_fantasy")
        en = g.get_translate_genre_addendum("western_fantasy", for_english_model=True)
        voice = vr._apply_conservative_register(vr._SYSTEM_VOICE_REWRITE.format(genre_note="x"))
        assert OLD_VI not in pol and NEW_VI in pol
        assert OLD_VI not in tr and NEW_VI in tr
        assert OLD_EN not in en and NEW_EN in en
        assert OLD_VOICE not in voice
    finally:
        _set(False)


def test_on_preserves_nguoi_mi_ban_and_perspective():
    _set(True)
    try:
        pol = g.get_polish_genre_addendum("western_fantasy")
        en = g.get_translate_genre_addendum("western_fantasy", for_english_model=True)
        assert "ngươi/mi" in pol and "ngươi/mi" in en
        assert "ngôi 1" in pol  # narration-perspective guard present
        assert "first-person narrator" in en
    finally:
        _set(False)


def test_on_leaves_non_western_genre_untouched():
    _set(True)
    try:
        kc_on = g.get_polish_genre_addendum("korean_cultivation")
        _set(False)
        kc_off = g.get_polish_genre_addendum("korean_cultivation")
        assert kc_on == kc_off  # no western rule present → nothing to rewrite
    finally:
        _set(False)


def test_polisher_addendum_gated():
    _set(False)
    assert "ADDITIONAL HARD CONSTRAINTS" not in P._append_conservative_register("BASE")
    _set(True)
    try:
        on = P._append_conservative_register("BASE")
        assert "PRESERVE NARRATIVE PERSON" in on and "scene's emotion" in on
    finally:
        _set(False)


if __name__ == "__main__":
    import pytest

    raise SystemExit(pytest.main([__file__, "-q"]))
