"""Tests for western register fixes and strict quality gate."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = ROOT / "scripts" / "story_pipeline"
for p in (str(ROOT), str(SCRIPT_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from check_translation_quality import (  # noqa: E402
    check_completeness,
    fix_western_register_in_text,
    is_strict_quality_gate,
    run_full_quality_check,
)


def test_fix_western_register_nguoi_and_ban() -> None:
    raw = 'Hắn nhìn ngươi. "Bạn có đi không?"'
    fixed, n = fix_western_register_in_text(raw)
    assert n >= 2
    assert "ngươi" not in fixed.lower()
    assert "Bạn" not in fixed
    assert "mày" in fixed
    assert "cậu" in fixed


def test_is_strict_quality_gate() -> None:
    assert is_strict_quality_gate(argparse.Namespace(quality_gate="strict"))
    assert not is_strict_quality_gate(argparse.Namespace(quality_gate="block"))


def test_strict_gate_promotes_warnings() -> None:
    text = "Anh ta dùng Phép Thuật. Ngươi đứng đó."
    b, w = run_full_quality_check(text, genre="western_fantasy", char_map="", strict=False)
    assert w
    b2, w2 = run_full_quality_check(text, genre="western_fantasy", char_map="", strict=True)
    assert not w2
    assert len(b2) >= len(b)


def test_structure_drift_en_source_allows_merged_paragraphs() -> None:
    """EN→VI polish merges short EN paragraphs; repolish gate must use EN floor."""
    src = "\n\n".join(["line"] * 197)
    out = "\n\n".join(["para"] * 93)
    vi_issues = check_completeness(out, src, "vi")
    en_issues = check_completeness(out, src, "en")
    assert any(i.startswith("structure_drift") for i in vi_issues)
    assert not any(i.startswith("structure_drift") for i in en_issues)
