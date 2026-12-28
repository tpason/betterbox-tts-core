"""Tests for novel closed-loop context injection (Phase 1)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "story_pipeline"))

from novel_translation.context import load_story_context  # noqa: E402
from novel_translation.pipeline import (  # noqa: E402
    ChunkResult,
    PipelineResult,
    collect_pipeline_blocking_issues,
)
from novel_translation.qa import QAReport, Violation  # noqa: E402
from novel_translation.translator import _build_translator_prompt  # noqa: E402
from novel_translation.segmenter import Chunk  # noqa: E402


def test_load_story_context_includes_catchup_and_voice(tmp_path: Path) -> None:
    mem = tmp_path / "mem"
    mem.mkdir()
    (mem / "glossary.json").write_text("[]", encoding="utf-8")
    (mem / "quality_catchup.json").write_text(
        json.dumps(
            {
                "version": 1,
                "replacements": {"Hồi Quy": "Trọng Sinh", "Kiếm Mềm": "Kiếm Ti"},
                "prompt_rules": [
                    {"rule": "Không dùng 'hồi phục' — dùng 'Hồi Quy'", "hits": 3, "last_chapter": 1},
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    char_map = "## Không dùng từ hồi phục\n### TestChar\n- name: Foo"
    ctx = load_story_context(
        story_id="sid",
        slug="test-slug",
        genre="korean_cultivation",
        memory_dir=mem,
        char_map_raw=char_map,
    )
    block = ctx.learning_prompt_block()
    assert "hồi phục" in block or "Hồi Quy" in block
    assert ctx.catchup_prompt_block
    assert any(e.source == "Kiếm Mềm" and e.target_vi == "Kiếm Ti" for e in ctx.glossary)
    # Known-poisoned pair: dropped on load, never taught to the translator.
    assert not any(e.source == "Hồi Quy" for e in ctx.glossary)


def test_translator_prompt_includes_learning_block(tmp_path: Path) -> None:
    mem = tmp_path / "mem2"
    mem.mkdir()
    (mem / "quality_catchup.json").write_text(
        json.dumps(
            {
                "version": 1,
                "prompt_rules": [{"rule": "REGRESSOR_RULE_XYZ", "hits": 1, "last_chapter": 2}],
            }
        ),
        encoding="utf-8",
    )
    ctx = load_story_context("sid", "slug", "korean_cultivation", memory_dir=mem)
    chunk = Chunk(
        chunk_id="c1",
        chapter_id="ch1",
        segments=[],
        risk="low",
        context_tail="",
        active_characters=[],
    )
    messages = _build_translator_prompt(chunk, ctx, {}, current_chapter=1)
    user = messages[1]["content"]
    assert "REGRESSOR_RULE_XYZ" in user


def test_collect_pipeline_blocking_issues_from_chunk_qa() -> None:
    report = QAReport(chunk_id="c1")
    report.violations.append(
        Violation(
            type="cjk_leakage",
            line_id="l1",
            current="你好",
            expected="",
            reason="CJK in output",
            confidence=1.0,
            patch_risk="high",
        )
    )
    result = PipelineResult(
        story_id="s",
        chapter_id="c",
        polished_text="",
        chunk_results=[
            ChunkResult(
                chunk_id="c1",
                qa_report=report,
                translation={},
                resolution={},
                polished_lines=[],
                polish_warnings=[],
            )
        ],
    )
    issues = collect_pipeline_blocking_issues(result)
    assert any(i.startswith("chunk_qa:cjk_leakage") for i in issues)
    assert issues  # non-empty


def test_low_confidence_pronoun_error_not_blocking() -> None:
    report = QAReport(chunk_id="c1")
    report.violations.append(
        Violation(
            type="pronoun_error",
            line_id="l1",
            current="anh",
            expected="tôi",
            reason="LLM guess",
            confidence=0.8,
            patch_risk="medium",
        )
    )
    result = PipelineResult(
        story_id="s",
        chapter_id="c",
        polished_text="x",
        chunk_results=[
            ChunkResult(
                chunk_id="c1",
                qa_report=report,
                translation={},
                resolution={},
                polished_lines=[],
                polish_warnings=[],
            )
        ],
    )
    issues = collect_pipeline_blocking_issues(result)
    assert not any(i.startswith("chunk_qa:pronoun_error") for i in issues)
