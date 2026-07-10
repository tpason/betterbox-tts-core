"""Tests for pilot soft-save gate."""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = ROOT / "scripts" / "story_pipeline"
for p in (str(ROOT), str(SCRIPT_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from novel_translation.final_qa import FinalQAReport
from novel_translation.pipeline import PipelineResult, ChunkResult
from novel_translation.qa import QAReport, Violation
from pilot_soft_save import chapter_passes_pilot_save, pilot_soft_save_enabled
from quality_catchup import should_learn_issue


def test_pilot_soft_save_env() -> None:
    os.environ["REGRESSOR_PILOT_SOFT_SAVE"] = "1"
    assert pilot_soft_save_enabled() is True
    os.environ.pop("REGRESSOR_PILOT_SOFT_SAVE", None)


def test_chapter_passes_ignores_chunk_length_if_chapter_ok() -> None:
    src = "word " * 500
    out = "từ việt nam " * 350  # ~0.84 ratio vs EN source (no whitespace)
    assert chapter_passes_pilot_save(
        out,
        source_text=src,
        source_language="en",
        final_quality_blocking=[],
        final_qa_verdict="pass",
    )


def test_save_eligible_with_chunk_length_violation(monkeypatch) -> None:
    monkeypatch.setenv("REGRESSOR_PILOT_SOFT_SAVE", "1")
    report = QAReport(chunk_id="c1")
    report.violations.append(
        Violation(
            type="length_ratio",
            line_id="",
            current="0.35",
            expected=">=0.5",
            reason="too short",
            patch_risk="high",
        )
    )
    src = "word " * 500
    out = "từ việt nam " * 350
    result = PipelineResult(
        story_id="s",
        chapter_id="c",
        polished_text=out,
        source_text_for_quality=src,
        source_language="en",
        final_quality_blocking=[],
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
    result.final_qa = FinalQAReport(story_id="s", chapter_id="c", verdict="pass")
    assert result.save_eligible is True
    assert result.success is False


def test_should_not_learn_timeout() -> None:
    assert should_learn_issue("novel pipeline: HTTPConnectionPool Read timed out") is False
    assert should_learn_issue("wrong_pronoun:3") is True
