"""Tests for quality improvement flow."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = ROOT / "scripts" / "story_pipeline"
sys.path.insert(0, str(SCRIPT_DIR))

from genre_prompts import append_char_map_voice_rules
from quality_improvement_flow import classify_issue


def test_classify_term_alignment_as_glossary() -> None:
    a = classify_issue("term_alignment:hand_seal:'thế kỷ'", genre="korean_cultivation")
    assert a.category == "glossary"
    assert "wrong_translations" in a.glossary_action


def test_classify_register_as_char_map_voice() -> None:
    a = classify_issue(
        "register drift: cảnh hiện đại/công sở không nên dùng ngươi/mi",
        genre="korean_cultivation",
    )
    assert a.category == "register"
    assert a.char_map_action


def test_append_voice_rules_dedupes() -> None:
    cm = "## Quy tắc văn phong\n- Rule cũ\n"
    updated, n = append_char_map_voice_rules(cm, ["Rule mới", "Rule cũ"])
    assert n == 1
    assert "Rule mới" in updated
