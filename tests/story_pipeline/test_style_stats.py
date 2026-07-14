"""Tests for cross-chapter style statistics."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = ROOT / "scripts" / "story_pipeline"
sys.path.insert(0, str(SCRIPT_DIR))

from style_stats import compute_style_stats, style_warnings_for_chapter


def _make_chapters(n: int, *, suffix: str = "") -> list[str]:
    base = (
        "Anh ta bước vào phòng. Đột nhiên không khỏi giật mình. "
        "Trong lòng dâng lên một cảm giác khó tả."
    )
    return [f"{base} Chương {i}. {suffix}" for i in range(1, n + 1)]


def test_compute_style_stats_requires_min_chapters():
    assert compute_style_stats(_make_chapters(3)) is None
    stats = compute_style_stats(_make_chapters(6))
    assert stats is not None
    assert stats.chapters == 6
    assert stats.patterns  # dot_nhien, trong_long, etc.


def test_repeated_sentence_detected():
    repeated = "Câu này lặp lại xuyên suốt nhiều chương để test thống kê phong cách."
    chapters = _make_chapters(5)
    for i in range(len(chapters)):
        chapters[i] = chapters[i] + " " + repeated
    stats = compute_style_stats(chapters)
    assert stats is not None
    assert any(r["chapters"] >= 2 for r in stats.repeated_sentences)


def test_style_warnings_for_chapter():
    prior = _make_chapters(5)
    current = prior[-1] + " Đột nhiên đột nhiên đột nhiên trong lòng trong lòng."
    warnings = style_warnings_for_chapter(current, prior)
    assert isinstance(warnings, list)
