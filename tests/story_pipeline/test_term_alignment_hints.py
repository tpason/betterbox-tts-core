"""Tests for proactive term anchor hints in translate."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = ROOT / "scripts" / "story_pipeline"
sys.path.insert(0, str(SCRIPT_DIR))

from term_alignment_check import build_proactive_term_anchor_hints, check_term_alignment


def test_proactive_hint_for_hand_seal_source():
    hints = build_proactive_term_anchor_hints(
        "I formed a hand seal and activated the hand seals.",
        genre="korean_cultivation",
    )
    assert "hand seal" in hints.lower()
    assert "ấn quyết" in hints.lower() or "kết ấn" in hints.lower()


def test_term_alignment_blocks_the_ky():
    issues = check_term_alignment(
        "He performed hand seals.",
        "Anh ta tạo thế kỷ và kích hoạt thế kí.",
        genre="korean_cultivation",
    )
    assert issues
    assert any("hand_seal" in i for i in issues)
