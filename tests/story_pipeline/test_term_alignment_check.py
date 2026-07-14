"""Term alignment auto-fix (regression quay lại → hồi quy)."""
from __future__ import annotations

import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parents[2] / "scripts" / "story_pipeline"
sys.path.insert(0, str(SCRIPT_DIR))

from term_alignment_check import apply_term_alignment_auto_fixes, check_term_alignment  # noqa: E402


def test_auto_fix_quay_lai_when_source_has_regression():
    en = "The Regression power let him return to Monday."
    vi = "Sức mạnh quay lại giúp anh ta về thứ Hai."
    fixed, n = apply_term_alignment_auto_fixes(en, vi, genre="korean_cultivation")
    assert n >= 1
    assert "quay lại" not in fixed.lower()
    assert not check_term_alignment(en, fixed, genre="korean_cultivation")


def test_no_fix_quay_lai_without_regression_source():
    en = "He turned back and looked at the door."
    vi = "Anh ta quay lại nhìn cánh cửa."
    fixed, n = apply_term_alignment_auto_fixes(en, vi, genre="korean_cultivation")
    assert n == 0
    assert "quay lại" in fixed
