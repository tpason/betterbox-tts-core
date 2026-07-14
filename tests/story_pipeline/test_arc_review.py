"""Tests for arc-level quality review."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = ROOT / "scripts" / "story_pipeline"
sys.path.insert(0, str(SCRIPT_DIR))

from arc_review import _arc_deterministic_checks, run_arc_review


def _arc_chapters(n: int = 5) -> list[dict]:
    base = "Enkrid bước vào thành. Anh ta không khỏi giật mình."
    return [{"chapter_number": i, "polished": f"{base} Chương {i}."} for i in range(1, n + 1)]


def test_arc_deterministic_style_warnings():
    chapters = _arc_chapters(6)
    for ch in chapters:
        ch["polished"] += " Đột nhiên đột nhiên trong lòng trong lòng."
    warnings = _arc_deterministic_checks(chapters, genre="western_fantasy")
    assert isinstance(warnings, list)


def test_arc_review_no_llm_accepts_clean_window():
    chapters = _arc_chapters(5)
    result = run_arc_review(chapters, genre="western_fantasy", use_llm=False)
    assert result.error == ""
    assert result.final_verdict == "accept"


def test_arc_deterministic_warnings_stay_observational():
    chapters = _arc_chapters(5)
    chapters[0]["polished"] = "John Smith entered. John smith waited."
    chapters[1]["polished"] = "John smith smiled. John Smith nodded."
    result = run_arc_review(chapters, genre="western_fantasy", use_llm=False)
    assert result.final_verdict == "accept"
    assert result.deterministic_warnings
