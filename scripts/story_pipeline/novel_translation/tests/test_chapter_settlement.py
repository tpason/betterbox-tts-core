"""Tests for rule-based chapter settlement."""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
PKG = Path(__file__).resolve().parents[1]
for p in (str(PKG), str(ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)

from novel_translation.chapter_settlement import build_rule_recap, settle_chapter_memory


def test_build_rule_recap_truncates():
    text = "Đoạn đầu tiên của chương.\n\nĐoạn thứ hai."
    recap = build_rule_recap(30, text, max_chars=200)
    assert recap.startswith("Chương 30:")
    assert "Đoạn đầu tiên" in recap
    assert "Đoạn thứ hai" not in recap


def test_settle_chapter_memory_writes_recap():
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp)
        (path / "glossary.json").write_text("[]", encoding="utf-8")
        stats = settle_chapter_memory(
            path,
            30,
            "Kim Đan rung lên. Hắn mở mắt.\n\nCảnh giới thay đổi.",
        )
        assert stats["recap_saved"] is True
        recap_file = path / "recaps.json"
        assert recap_file.is_file()
        assert "Kim Đan" in recap_file.read_text(encoding="utf-8")
