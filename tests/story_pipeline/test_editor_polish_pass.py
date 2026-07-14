"""Tests for editor polish pass helpers."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = ROOT / "scripts" / "story_pipeline"
sys.path.insert(0, str(SCRIPT_DIR))

from editor_polish_pass import merge_repair_hints
from editor_review import EditorReviewResult, build_editor_repair_hints, should_run_editor_pass


def test_build_editor_repair_hints_from_review():
    review = EditorReviewResult(
        summary="Văn hơi cứng",
        dimensions=[],
        issues=[{
            "type": "naturalness",
            "severity": "error",
            "description": "Câu dịch máy",
            "evidence": "Anh ta đi đi đi",
            "suggestion": "Viết lại tự nhiên hơn",
        }],
        final_verdict="polish",
    )
    hints = build_editor_repair_hints(review)
    assert "Viết lại tự nhiên hơn" in hints
    assert "Văn hơi cứng" in hints


def test_merge_repair_hints_dedupes():
    merged = merge_repair_hints("- a", "- a\n- b")
    assert merged.count("- a") == 1
    assert "- b" in merged


def test_should_run_editor_pass_sample_deterministic():
    assert should_run_editor_pass(1, "off", seed="story") is False
    assert should_run_editor_pass(1, "always", seed="story") is True
    a = should_run_editor_pass(10, "sample", seed="abc")
    b = should_run_editor_pass(10, "sample", seed="abc")
    assert a == b
