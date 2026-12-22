"""Tests for pipeline orchestration without Ollama."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))

from scripts.story_pipeline.novel_translation import pipeline
from scripts.story_pipeline.novel_translation.context import StoryContext
from scripts.story_pipeline.novel_translation.pipeline import (
    ChunkResult,
    PipelineConfig,
    PipelineResult,
    translate_chapter,
)
from scripts.story_pipeline.novel_translation.qa import QAReport
from scripts.story_pipeline.novel_translation.qa import Violation


def test_blocking_is_stiff_only_helper():
    assert pipeline._blocking_is_stiff_only(["stiff_prose:dung_cach"]) is True
    assert pipeline._blocking_is_stiff_only(
        ["stiff_prose:x", "stiff_calque:y"]
    ) is True
    assert pipeline._blocking_is_stiff_only(
        ["stiff_prose:x", "large_en_block:1"]
    ) is False
    assert pipeline._blocking_is_stiff_only([]) is False


def test_term_alignment_append_blockers(monkeypatch):
    """Term check after rewrite must still surface term_alignment blockers."""
    def fake_check(source, text, genre=""):
        return ["term_alignment:Qi Refining→Luyện Khí"]

    import scripts.story_pipeline.term_alignment_check as ta

    monkeypatch.setattr(ta, "check_term_alignment", fake_check)

    blockers = pipeline._term_alignment_append_blockers(
        "Bản nháp đã mềm nhưng lệch term.",
        source_text="Qi Refining realm.",
        genre="korean_cultivation",
        blocking=["stiff_prose:dung_cach"],
    )
    assert "term_alignment:Qi Refining→Luyện Khí" in blockers
    assert "stiff_prose:dung_cach" in blockers


def test_slices_for_stiff_retry_uses_current_text_not_stale_lines():
    class _C:
        def __init__(self, src):
            self.source_text = src

    chunks = [_C("EN-A"), _C("EN-B")]
    pairs = pipeline._slices_for_stiff_retry("VI-A mopped\n\nVI-B mopped", chunks)
    assert pairs == [("EN-A", "VI-A mopped"), ("EN-B", "VI-B mopped")]
    # Many paragraphs (reconstruct_text style) → pack into N chunk buckets, not one blob
    many = "\n\n".join([f"p{i}" for i in range(6)])
    pairs2 = pipeline._slices_for_stiff_retry(many, chunks)
    assert len(pairs2) == 2
    assert pairs2[0][0] == "EN-A" and pairs2[1][0] == "EN-B"
    assert "p0" in pairs2[0][1]
    assert "p5" in pairs2[1][1]
    joined = "\n\n".join(vi for _, vi in pairs2)
    assert joined == many


def test_pipeline_result_fails_when_final_quality_blocks():
    result = PipelineResult(
        story_id="s1",
        chapter_id="chapter_0001",
        polished_text="Đây là một đoạn tiếng Việt đủ dài để không bị rỗng.",
        final_quality_blocking=["large_en_block:1"],
    )
    assert result.success is False
    assert result.needs_review is True


def test_refresh_chunk_length_clears_stale_blocking():
    from scripts.story_pipeline.novel_translation.pipeline import collect_pipeline_blocking_issues
    from scripts.story_pipeline.novel_translation.qa import refresh_chunk_length_ratios
    from scripts.story_pipeline.novel_translation.segmenter import Chunk, Segment

    chunk = Chunk(
        chunk_id="c003",
        chapter_id="ch30",
        segments=[Segment(line_id="p1", text="A" * 200, kind="narration")],
        risk="high",
    )
    report = QAReport(chunk_id="c003")
    report.violations.append(Violation(
        type="length_ratio",
        line_id="",
        current="0.15",
        expected=">=0.5",
        reason="Translation is too short (15% of source)",
        confidence=1.0,
        patch_risk="high",
    ))
    cr = ChunkResult(
        chunk_id="c003",
        translation={"lines": []},
        resolution={},
        qa_report=report,
        polished_lines=[{"line_id": "p1", "text_vi": "B" * 180}],
        polish_warnings=[],
    )
    result = PipelineResult(
        story_id="s1",
        chapter_id="chapter_0030",
        polished_text="B" * 180,
        chunk_results=[cr],
    )
    assert collect_pipeline_blocking_issues(result)
    refresh_chunk_length_ratios([chunk], [cr])
    assert not collect_pipeline_blocking_issues(result)
    assert result.success is True


def test_settlement_requires_pipeline_success():
    """Settlement must not run when chunk QA still blocks (Codex gate)."""
    from scripts.story_pipeline.novel_translation.pipeline import collect_pipeline_blocking_issues

    report = QAReport(chunk_id="c001")
    report.violations.append(Violation(
        type="length_ratio",
        line_id="",
        current="0.15",
        expected=">=0.5",
        reason="Translation is too short (15% of source)",
        patch_risk="high",
    ))
    result = PipelineResult(
        story_id="s1",
        chapter_id="chapter_0001",
        polished_text="short",
        chunk_results=[ChunkResult(
            chunk_id="c001",
            translation={"lines": []},
            resolution={},
            qa_report=report,
            polished_lines=[],
            polish_warnings=[],
        )],
    )
    assert result.success is False
    assert collect_pipeline_blocking_issues(result)


def test_pipeline_result_fails_when_chunk_qa_blocks():
    report = QAReport(chunk_id="c001")
    report.violations.append(Violation(
        type="format_error",
        line_id="p001_n17",
        current="(missing)",
        expected="translated line",
        reason="Line_id present in source but missing from translation",
        confidence=0.95,
        patch_risk="high",
    ))
    result = PipelineResult(
        story_id="s1",
        chapter_id="chapter_0001",
        polished_text="Đây là bản dịch thử.",
        chunk_results=[ChunkResult(
            chunk_id="c001",
            translation={"lines": []},
            resolution={},
            qa_report=report,
            polished_lines=[],
            polish_warnings=[],
        )],
    )
    assert result.success is False
    assert result.needs_review is True


def test_translate_chapter_max_chunks_returns_partial_without_final_qa(monkeypatch):
    processed: list[str] = []

    def fake_load_story_context(**kwargs):
        return StoryContext(story_id="s1", slug="story", genre="western_fantasy")

    def fake_process_chunk(chunk, ctx, cfg, chapter_number):
        processed.append(chunk.chunk_id)
        return ChunkResult(
            chunk_id=chunk.chunk_id,
            translation={"lines": [{"line_id": chunk.segments[0].line_id, "text_vi": "Anh ta bước đi thật nhanh."}]},
            resolution={},
            qa_report=QAReport(chunk_id=chunk.chunk_id),
            polished_lines=[{"line_id": chunk.segments[0].line_id, "text_vi": "Anh ta bước đi thật nhanh."}],
            polish_warnings=[],
        )

    def fake_quality_check(*args, **kwargs):
        return [], []

    def fail_final_qa(*args, **kwargs):
        raise AssertionError("final QA must not run for partial debug runs")

    monkeypatch.setattr(pipeline, "load_story_context", fake_load_story_context)
    monkeypatch.setattr(pipeline, "_process_chunk", fake_process_chunk)
    monkeypatch.setattr(pipeline, "run_final_qa", fail_final_qa)

    import scripts.story_pipeline.check_translation_quality as quality
    monkeypatch.setattr(quality, "run_full_quality_check", fake_quality_check)

    source_text = "\n".join([
        "Enkrid walked forward.",
        "The sun was low.",
        "Krang appeared by the gate.",
        "Shinar raised her blade.",
    ])
    result = translate_chapter(
        source_text=source_text,
        story_id="s1",
        slug="story",
        genre="western_fantasy",
        chapter_number=1,
        cfg=PipelineConfig(max_chunks=1, chunk_size=40, skip_polish=True),
    )

    assert len(processed) == 1
    assert result.is_partial is True
    assert result.success is False
    assert result.polished_text
