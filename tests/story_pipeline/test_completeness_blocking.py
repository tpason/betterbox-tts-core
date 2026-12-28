"""Tests for P1 completeness quality gates."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = ROOT / "scripts" / "story_pipeline"
for p in (str(ROOT), str(SCRIPT_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from check_translation_quality import (  # noqa: E402
    _count_dialogue_lines,
    _line_has_dialogue,
    check_completeness,
    completeness_blocking_enabled,
    run_full_quality_check,
    split_blocking_warnings,
)


def test_truncated_output_on_severe_ratio() -> None:
    src = "word " * 500
    out = "chữ " * 80
    issues = check_completeness(out, src, "en")
    assert any(i.startswith("truncated_output") for i in issues)
    assert any(i.startswith("length_ratio_low") for i in issues)


def test_completeness_blocking_default_on(monkeypatch) -> None:
    monkeypatch.delenv("QUALITY_BLOCK_COMPLETENESS", raising=False)
    assert completeness_blocking_enabled()


def test_dialogue_drift_blocks_by_default(monkeypatch) -> None:
    monkeypatch.delenv("QUALITY_BLOCK_COMPLETENESS", raising=False)
    issues = [
        "length_ratio_low:0.45<0.75",
        "structure_drift:dialogue_lines:20/95",
        "structure_drift:paragraphs:3/12",
    ]
    blocking, warnings = split_blocking_warnings(issues, source_language="en")
    assert any(i.startswith("length_ratio_low") for i in blocking)
    assert any(i.startswith("structure_drift:dialogue_lines") for i in blocking)
    assert not any(i.startswith("structure_drift:paragraphs") for i in blocking)
    assert warnings == ["structure_drift:paragraphs:3/12"]


def test_completeness_blocking_off(monkeypatch) -> None:
    monkeypatch.setenv("QUALITY_BLOCK_COMPLETENESS", "0")
    issues = ["length_ratio_low:0.45<0.75", "structure_drift:dialogue_lines:20/95"]
    blocking, warnings = split_blocking_warnings(issues, source_language="en")
    assert blocking == []
    assert len(warnings) == 2


def test_paragraph_drift_blocks_non_en(monkeypatch) -> None:
    monkeypatch.delenv("QUALITY_BLOCK_COMPLETENESS", raising=False)
    issues = ["structure_drift:paragraphs:3/12"]
    blocking, _ = split_blocking_warnings(issues, source_language="zh")
    assert blocking == issues


def test_run_full_quality_check_promotes_dialogue_drift(monkeypatch) -> None:
    monkeypatch.delenv("QUALITY_BLOCK_COMPLETENESS", raising=False)
    src = "\n".join(['"Hello there," he said.'] * 30) + "\n" + "word " * 200
    out = "\n".join(['"Xin chào," anh ta nói.'] * 5) + "\n" + "chữ " * 200
    blocking, _warnings = run_full_quality_check(
        out,
        genre="korean_cultivation",
        source_text=src,
        source_language="en",
    )
    assert any(i.startswith("structure_drift:dialogue_lines") for i in blocking)


def test_inline_vi_dialogue_not_counted_as_zero() -> None:
    assert _line_has_dialogue('Anh ta nói: "Xin chào các ngươi."')
    assert not _line_has_dialogue('Tên kỹ năng: "Hỏa Cầu"')
    assert _count_dialogue_lines('Anh ta nói: "Một."\nCô ta đáp: "Hai."') == 2


def test_inline_vi_dialogue_passes_completeness(monkeypatch) -> None:
    monkeypatch.delenv("QUALITY_BLOCK_COMPLETENESS", raising=False)
    src = "\n".join([f'"Line {i}," he said.' for i in range(40)])
    out = "\n".join([f'Anh ta nói: "Dòng {i}."' for i in range(40)])
    issues = check_completeness(out, src, "en")
    assert not any(i.startswith("structure_drift:dialogue_lines") for i in issues)
