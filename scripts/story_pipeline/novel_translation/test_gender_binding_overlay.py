#!/usr/bin/env python3
"""TP G1.2 — CPU plumbing tests for the isolated Kim Yeon gender-binding overlay.

Proves the overlay makes gender reach the SAME consumer the translate/polish prompts use
(ctx.relevant_characters → ctx.format_characters_for_prompt), is OFF by default, keeps Director Kim
distinct, never binds the bare ambiguous "Kim", and preserves UNKNOWN. No LLM, no DB, no production.
"""
from __future__ import annotations

import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))

from context import CharacterProfile, StoryContext  # noqa: E402
import gender_binding_overlay as gbo  # noqa: E402

_REGRESSOR = "1a1af87a-e85e-476f-87b7-1aeac2dadb1d"
# A short synthetic text carrying the real running surfaces of both Kims.
_TEXT = ('Tôi đưa thảo dược cho ông Kim Giám đốc và Quản lý Kim. '
         'Bà Kim đột nhiên quay đầu lại. "Quản lý Kim, anh thử cái này." '
         'Giám đốc Kim bravely chặn đường.')


def _fresh_ctx() -> StoryContext:
    return StoryContext(story_id=_REGRESSOR, slug="regressor", genre="korean_cultivation")


def _set(flag: bool):
    if flag:
        os.environ["GENDER_BINDING_OVERLAY"] = "1"
    else:
        os.environ.pop("GENDER_BINDING_OVERLAY", None)


def test_flag_off_by_default():
    _set(False)
    assert gbo.gender_binding_overlay_enabled() is False
    ctx = _fresh_ctx()
    assert gbo.apply_overlay(ctx) == 0
    assert ctx.characters == []
    # consumer path stays empty (what translate/polish would see)
    assert ctx.relevant_characters(_TEXT) == []
    assert (ctx.format_characters_for_prompt(ctx.relevant_characters(_TEXT)) or "") == ""


def test_flag_on_binds_kim_yeon_with_gender_into_consumer():
    _set(True)
    try:
        ctx = _fresh_ctx()
        added = gbo.apply_overlay(ctx)
        assert added == 1
        rel = ctx.relevant_characters(_TEXT)
        keys = {c.key for c in rel}
        assert "kim_yeon" in keys
        block = ctx.format_characters_for_prompt(rel)
        # the gender-bearing line the translate AND polish prompts consume
        assert "Kim Yeon (female" in block
        assert "narrator_ref=" in block and "cô ấy" in block
    finally:
        _set(False)


def test_bare_kim_never_a_surface():
    _set(True)
    try:
        profs = gbo.overlay_profiles(_REGRESSOR)
        assert len(profs) == 1
        surfaces = {s.strip().lower() for s in profs[0].all_surfaces}
        assert "kim" not in surfaces  # bare ambiguous surname excluded
        assert "quản lý kim" in surfaces and "bà kim" in surfaces
    finally:
        _set(False)


def test_director_kim_not_shadowed():
    """Director Kim is a separate seed-glossary ENTITY, not a character key here; the overlay must not
    introduce a 'kim'/'giam_oc_kim' character that could shadow him."""
    _set(True)
    try:
        ctx = _fresh_ctx()
        gbo.apply_overlay(ctx)
        keys = {c.key for c in ctx.characters}
        assert keys == {"kim_yeon"}
        assert "giam_oc_kim" not in keys and "kim" not in keys
    finally:
        _set(False)


def test_unknown_gender_not_invented():
    """Overlay only covers the one evidenced character; it never adds a gender for anyone else
    (e.g. Chief Oh stays absent → no invented male/female)."""
    _set(True)
    try:
        ctx = _fresh_ctx()
        gbo.apply_overlay(ctx)
        assert all(c.key == "kim_yeon" for c in ctx.characters)
        assert not any(c.key in {"chief_oh", "oh"} for c in ctx.characters)
    finally:
        _set(False)


def test_overlay_never_overrides_existing_key():
    _set(True)
    try:
        ctx = _fresh_ctx()
        ctx.characters.append(CharacterProfile(
            key="kim_yeon", source_names=["Kim Yeon"], name_vi="Kim Yeon",
            gender="female", role="supporting"))
        added = gbo.apply_overlay(ctx)
        assert added == 0  # real parsed character wins
        assert len(ctx.characters) == 1
    finally:
        _set(False)


def test_other_story_no_overlay():
    _set(True)
    try:
        ctx = StoryContext(story_id="some-other-story", slug="x", genre="korean_cultivation")
        assert gbo.apply_overlay(ctx) == 0
    finally:
        _set(False)


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
