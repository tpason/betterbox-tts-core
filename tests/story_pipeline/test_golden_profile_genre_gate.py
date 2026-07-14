"""C2: regressor golden must not attach to Chinese rebirth genres."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "story_pipeline"))

from story_quality_common import resolve_golden_profile  # noqa: E402


def test_tien_hiep_maps_to_chinese_not_korean() -> None:
    assert resolve_golden_profile({"title": "Tu tiên"}, genre="tien_hiep") == "chinese_cultivation"


def test_huyen_huyen_maps_to_chinese() -> None:
    assert resolve_golden_profile({}, genre="huyen_huyen") == "chinese_cultivation"


def test_regressor_title_still_korean() -> None:
    story = {"title": "A Regressor's Tale of Cultivation"}
    assert resolve_golden_profile(story, genre="korean_cultivation") == "korean_cultivation_regressor"


def test_korean_cultivation_without_regress_title() -> None:
    assert resolve_golden_profile({"title": "Some Cultivation"}, genre="korean_cultivation") == "korean_cultivation"
