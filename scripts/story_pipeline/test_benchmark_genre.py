"""Tests for benchmark genre resolution."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

from benchmark_translate_profiles import _detect_genre


def test_detect_genre_prefers_metadata_genre():
    story = {
        "category": None,
        "language": "en",
        "source_code": "wetriedtls",
        "metadata": {"genre": "korean_cultivation"},
    }
    assert _detect_genre(story, char_map_raw="", override="") == "korean_cultivation"


def test_detect_genre_override_wins():
    story = {"metadata": {"genre": "korean_cultivation"}}
    assert _detect_genre(story, char_map_raw="", override="western_fantasy") == "western_fantasy"
