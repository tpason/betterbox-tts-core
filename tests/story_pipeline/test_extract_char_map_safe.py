"""Safe char-map extract defaults."""
from __future__ import annotations

import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parents[2] / "scripts" / "story_pipeline"
sys.path.insert(0, str(SCRIPT_DIR))

from extract_char_map import resolve_append_only, rich_char_map  # noqa: E402


def test_rich_char_map_detects_per_character_blocks():
    text = "### Hero\n- Giới tính: nam\n" + ("- line\n" * 120)
    assert rich_char_map(text) is True
    assert rich_char_map("short") is False


def test_resolve_append_only_defaults_safe():
    existing = "### Hero\n" + ("- x\n" * 200)
    assert resolve_append_only(existing, append_only=False, force_rebuild=False) is True
    assert resolve_append_only(existing, append_only=False, force_rebuild=True) is False
    assert resolve_append_only("", append_only=False, force_rebuild=False) is False
