"""Regression: soft-edit must reject wrong-pronoun / dup / Triệu Hồi damage."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "story_pipeline"))

from soft_edit_pass import restore_protected_surfaces, soft_edit_quality_regressions  # noqa: E402
from soft_voice import load_soft_voice_pack  # noqa: E402


def setup_function() -> None:
    load_soft_voice_pack.cache_clear()


def test_restore_trieu_hoi_not_hoi_quy() -> None:
    before = 'Ngày đầu tiên chúng ta Triệu Hồi xuống thế giới kỳ lạ này!'
    after = 'Ngày đầu tiên chúng ta hồi quy xuống thế giới kỳ lạ này!'
    fixed, n = restore_protected_surfaces(before, after)
    assert n >= 1
    assert "Triệu Hồi" in fixed
    assert "hồi quy xuống thế giới" not in fixed.lower()


def test_regression_detects_han_introduction() -> None:
    before = "Anh ta đứng dậy."
    after = "Hắn đứng dậy."
    reasons = soft_edit_quality_regressions(before, after, genre="korean_cultivation")
    assert any("pronoun_introduced" in r for r in reasons)
