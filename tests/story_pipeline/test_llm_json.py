"""Tests for hardened LLM JSON extraction."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = ROOT / "scripts" / "story_pipeline"
for p in (str(ROOT), str(SCRIPT_DIR)):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from novel_translation.llm_json import extract_json_object, sanitize_json_fragment  # noqa: E402


def test_extract_json_strips_control_chars() -> None:
    raw = '{"lines": [{"line_id": "a", "text_vi": "ok\x07"}]}'
    data = extract_json_object(raw)
    assert data["lines"][0]["text_vi"].strip() == "ok"


def test_sanitize_fixes_bad_escape() -> None:
    frag = '{"x": "path\\q"}'
    cleaned = sanitize_json_fragment(frag)
    data = extract_json_object(cleaned)
    assert "x" in data


def test_extract_json_strips_raw_newline_in_string() -> None:
    raw = '{"lines": [{"line_id": "a", "text_vi": "dòng\nhai"}]}'
    data = extract_json_object(raw)
    assert data["lines"][0]["text_vi"] == "dòng hai"


def test_sanitize_fixes_trailing_comma() -> None:
    raw = '{"lines": [{"line_id": "a", "text_vi": "ok"},]}'
    data = extract_json_object(raw)
    assert data["lines"][0]["text_vi"] == "ok"


def test_salvage_unescaped_quote_in_text_vi() -> None:
    raw = (
        '{"chunk_id": "c1", "lines": ['
        '{"line_id": "p1", "text_vi": "Anh nói "xin chào" rồi đi."},'
        '{"line_id": "p2", "text_vi": "ok"}'
        "]}"
    )
    data = extract_json_object(raw)
    assert data["lines"][0]["text_vi"] == 'Anh nói "xin chào" rồi đi.'
    assert data["lines"][1]["text_vi"] == "ok"
    assert any(f.get("issue") == "json_salvaged" for f in data.get("translator_flags", []))
