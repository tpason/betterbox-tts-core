"""Tests for novel segmenter reconstruct_text dialogue wrapping."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = ROOT / "scripts" / "story_pipeline"
for p in (str(ROOT), str(SCRIPT_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from novel_translation.segmenter import reconstruct_text  # noqa: E402


def test_reconstruct_wraps_dialogue_segments() -> None:
    lines = [
        {"line_id": "p001", "text_vi": "Anh ta bước vào phòng."},
        {"line_id": "p001_d01", "text_vi": "Ngươi đến đây làm gì?"},
    ]
    kinds = {"p001": "narration", "p001_d01": "dialogue"}
    out = reconstruct_text(lines, segment_kinds=kinds)
    assert '"Ngươi đến đây làm gì?"' in out
    assert out.index("Anh ta") < out.index('"Ngươi')


def test_reconstruct_skips_quote_when_already_present() -> None:
    lines = [{"line_id": "p002_d01", "text_vi": '"Đã hiểu."'}]
    kinds = {"p002_d01": "dialogue"}
    out = reconstruct_text(lines, segment_kinds=kinds)
    assert out == '"Đã hiểu."'
