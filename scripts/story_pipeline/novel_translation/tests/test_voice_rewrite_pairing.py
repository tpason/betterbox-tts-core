"""MLVP: source-anchored rewrite pairs the correct EN slice per VI chunk."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))

from scripts.story_pipeline.novel_translation.voice_rewriter import (  # noqa: E402
    build_rewrite_user_content,
    rewrite_paired_slices,
)


def test_build_rewrite_user_content_includes_matching_source_only():
    content = build_rewrite_user_content(
        "VI slice A — đòn kiếm đã được thực hiện.",
        source_en="EN slice A — the sword strike was performed.",
        voice_block="",
        soft_rules="",
        calque_hints="",
    )
    assert "SOURCE (EN, meaning lock):" in content
    assert "EN slice A — the sword strike was performed." in content
    assert "DRAFT (VI, rewrite for reading voice):" in content
    assert "VI slice A" in content
    assert "EN slice B" not in content


def test_rewrite_paired_slices_prompts_use_per_slice_source(monkeypatch):
    seen: list[tuple[str, str]] = []

    def fake_call(text, *, source_en="", **kwargs):
        seen.append((source_en, text))
        return text + " ·rewritten"

    monkeypatch.setattr(
        "scripts.story_pipeline.novel_translation.voice_rewriter._call_rewrite",
        fake_call,
    )
    # Bypass length/edit reject by returning near-identical text
    def fake_call_keep(text, *, source_en="", **kwargs):
        seen.append((source_en, text))
        return text

    monkeypatch.setattr(
        "scripts.story_pipeline.novel_translation.voice_rewriter._call_rewrite",
        fake_call_keep,
    )

    pairs = [
        ("SOURCE_ONE unique alpha", "VI draft one alpha"),
        ("SOURCE_TWO unique beta", "VI draft two beta"),
    ]
    outs, warnings = rewrite_paired_slices(
        pairs,
        genre="korean_cultivation",
        ollama_url="http://127.0.0.1:9",
        model="dummy",
        timeout=5,
    )
    assert len(outs) == 2
    assert seen[0][0] == "SOURCE_ONE unique alpha"
    assert seen[1][0] == "SOURCE_TWO unique beta"
    assert "SOURCE_TWO" not in seen[0][0]
    assert "SOURCE_ONE" not in seen[1][0]
    assert seen[0][1] == "VI draft one alpha"
    assert seen[1][1] == "VI draft two beta"
    assert outs == ["VI draft one alpha", "VI draft two beta"]
    assert warnings == []
