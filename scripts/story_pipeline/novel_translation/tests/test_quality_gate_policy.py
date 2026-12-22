"""Tests for QUALITY_GATE_MODE bulk vs strict partition (Codex two-mode)."""
from __future__ import annotations

import os

import pytest

from quality_gate_policy import (
    filter_objective_codes,
    gate_mode,
    is_objective_issue,
    partition_issues_for_gate_mode,
)


@pytest.fixture(autouse=True)
def _clear_gate_mode(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("QUALITY_GATE_MODE", raising=False)
    yield
    monkeypatch.delenv("QUALITY_GATE_MODE", raising=False)


def test_default_mode_is_strict():
    assert gate_mode() == "strict"


def test_bulk_demotes_style_keeps_objective(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("QUALITY_GATE_MODE", "bulk")
    blocking = [
        "large_en_block:dialogue:1",
        "stiff_prose:dung_vay_overuse:7",
        "forbidden_narrator:lão",
        "platform_notice_residual:x",
        "not_vietnamese",
    ]
    keep, warn = partition_issues_for_gate_mode(blocking, [])
    assert "large_en_block:dialogue:1" in keep
    assert "platform_notice_residual:x" in keep
    assert "not_vietnamese" in keep
    assert "stiff_prose:dung_vay_overuse:7" in warn
    assert "forbidden_narrator:lão" in warn
    assert "stiff_prose:dung_vay_overuse:7" not in keep


def test_strict_keeps_style_blocking(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("QUALITY_GATE_MODE", "strict")
    blocking = ["stiff_prose:x", "large_en_block:1"]
    keep, warn = partition_issues_for_gate_mode(blocking, ["untranslated_slang:HP"])
    assert keep == blocking
    assert warn == ["untranslated_slang:HP"]


def test_pre_audio_alias_is_strict_partition(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("QUALITY_GATE_MODE", "pre_audio")
    assert gate_mode() == "pre_audio"
    keep, _ = partition_issues_for_gate_mode(["forbidden_narrator:hắn"], [])
    assert keep == ["forbidden_narrator:hắn"]


def test_objective_helpers():
    assert is_objective_issue("large_en_block:dialogue:2")
    assert is_objective_issue("term/name drift: Thiếu tá")
    assert not is_objective_issue("stiff_calque:x")
    assert filter_objective_codes(["stiff_prose:a", "cjk_not_translated:1"]) == [
        "cjk_not_translated:1"
    ]


def test_split_blocking_honors_bulk_mode(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("QUALITY_GATE_MODE", "bulk")
    monkeypatch.setenv("QUALITY_BLOCK_READING_VOICE", "1")
    from check_translation_quality import split_blocking_warnings

    issues = [
        "stiff_prose:dung_vay_overuse:5",
        "large_en_block:1",
        "dry_rhythm:low_breaks",
    ]
    blocking, warnings = split_blocking_warnings(issues, source_language="en")
    assert "large_en_block:1" in blocking
    assert "stiff_prose:dung_vay_overuse:5" in warnings
    assert "dry_rhythm:low_breaks" in warnings
