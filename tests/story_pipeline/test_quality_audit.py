"""Tests for quality_audit compose."""
from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "story_pipeline"))

from arc_review import ArcReviewResult  # noqa: E402
from quality_audit import (  # noqa: E402
    ChapterAuditResult,
    _should_run_judge,
    audit_chapter_row,
    audit_story_range,
    resolve_arc_review_mode,
    resolve_editor_review_mode,
)


def test_no_judge_disables_editor_and_arc_by_default(monkeypatch):
    monkeypatch.setenv("QUALITY_EDITOR_REVIEW", "failed")
    monkeypatch.setenv("QUALITY_ARC_REVIEW", "deterministic")
    assert resolve_editor_review_mode("", no_judge=True) == "off"
    assert resolve_arc_review_mode("", no_judge=True) == "off"
    assert resolve_editor_review_mode("always", no_judge=True) == "always"
    assert resolve_editor_review_mode("", no_judge=False) == "failed"
    assert resolve_arc_review_mode("", no_judge=False) == "deterministic"


def test_arc_default_off_without_env(monkeypatch):
    monkeypatch.delenv("QUALITY_ARC_REVIEW", raising=False)
    assert resolve_arc_review_mode("", no_judge=False) == "off"


def test_judge_sample_deterministic():
    assert _should_run_judge(1, 5, seed="story-a") == _should_run_judge(1, 5, seed="story-a")
    assert _should_run_judge(2, 5, seed="story-a") in {True, False}


def test_audit_chapter_fails_hand_seal_row():
    row = {
        "chapter_id": "00000000-0000-0000-0000-000000000001",
        "chapter_number": 50,
        "story_id": "test",
        "source_code": "wetriedtls",
        "raw_language": "en",
        "raw_text_content": "I formed a hand seal. The hand seals were perfected.",
        "polished_text_content": (
            "Tôi tạo ra một thế kí. "
            "Những thế kí hoàn hảo qua việc thấu hiểu trước khi đột phá có thể được kích hoạt. "
            "Một đợt năng lượng bùng phát, thế kí được kích hoạt. "
            "Sau khi sử dụng thế kí, tôi cảm thấy đau đầu. " * 3
        ),
    }
    result = audit_chapter_row(
        row,
        genre="korean_cultivation",
        tiers=(0, 1),
        judge_sample=0,
    )
    assert not result.passed
    assert any("term_alignment" in b or "golden" in b or "thế" in b for b in result.blocking)


def test_audit_arc_deterministic_warnings_are_non_blocking():
    """Deterministic arc heuristics must not fail every chapter in the window (R1)."""
    rows = [
        {
            "chapter_id": f"00000000-0000-0000-0000-00000000000{i}",
            "chapter_number": i,
            "story_id": "story-arc-warn",
            "polished_text_content": "Enkrid bước vào thành. " * 20,
            "raw_text_content": "Enkrid entered the city. " * 20,
            "raw_language": "en",
            "source_code": "royalroad",
        }
        for i in range(1, 6)
    ]

    def fake_audit_row(row, **_kwargs):
        return ChapterAuditResult(
            chapter_id=str(row["chapter_id"]),
            chapter_number=int(row["chapter_number"]),
            passed=True,
            blocking=[],
        )

    arc_result = ArcReviewResult(
        from_chapter=1,
        to_chapter=5,
        final_verdict="accept",
        deterministic_warnings=["arc:terminology_drift:john smith:John Smith,John smith"],
    )

    story = {
        "id": "story-arc-warn",
        "title": "Arc Warn",
        "metadata": {"slug": "arc-warn"},
        "source_story_id": "arc-warn",
        "language": "en",
        "source_code": "royalroad",
        "category": "",
    }

    with patch("quality_audit.repo.get_story_by_id", return_value=story), patch(
        "quality_audit.find_char_map_file", return_value=""
    ), patch("quality_audit.resolve_genre_from_context", return_value="western_fantasy"), patch(
        "quality_audit.resolve_golden_profile", return_value=""
    ), patch("quality_audit.fetch_audit_chapter_rows", return_value=rows), patch(
        "quality_audit.audit_chapter_row", side_effect=fake_audit_row
    ), patch("quality_audit.persist_audit_result") as persist, patch(
        "quality_catchup.persist_quality_learnings", return_value=0
    ), patch("arc_review.run_arc_review", return_value=arc_result):
        summary = audit_story_range(
            "story-arc-warn",
            tiers=(0,),
            arc_review_mode="deterministic",
            arc_window_size=5,
            repair=False,
        )

    assert summary["passed"] == 5
    arc_persists = [c.args[0] for c in persist.call_args_list if c.args]
    assert arc_persists
    assert all(not r.blocking for r in arc_persists[-5:])
    assert all(any(w.startswith("arc:warn:") for w in r.warnings) for r in arc_persists[-5:])


def test_audit_repair_enqueued_once_after_arc_review():
    """Failed chapters in an arc window must get one repair enqueue with merged issues."""
    rows = [
        {
            "chapter_id": f"00000000-0000-0000-0000-00000000000{i}",
            "chapter_number": i,
            "story_id": "story-arc-test",
            "polished_text_content": "Enkrid bước vào thành. " * 20,
            "raw_text_content": "Enkrid entered the city. " * 20,
            "raw_language": "en",
            "source_code": "royalroad",
        }
        for i in range(1, 6)
    ]

    def fake_audit_row(row, **_kwargs):
        return ChapterAuditResult(
            chapter_id=str(row["chapter_id"]),
            chapter_number=int(row["chapter_number"]),
            passed=False,
            blocking=["judge:unnatural"],
        )

    arc_result = ArcReviewResult(
        from_chapter=1,
        to_chapter=5,
        final_verdict="polish",
        deterministic_warnings=["style_fatigue"],
    )
    repairs: list[dict] = []

    def capture_repair(chapter_id, issues, **kwargs):
        repairs.append({"chapter_id": chapter_id, "issues": list(issues), **kwargs})
        return {"ok": True, "action": "repolish", "dry_run": kwargs.get("dry_run", False)}

    story = {
        "id": "story-arc-test",
        "title": "Arc Test",
        "metadata": {"slug": "arc-test"},
        "source_story_id": "arc-test",
        "language": "en",
        "source_code": "royalroad",
        "category": "",
    }

    with patch("quality_audit.repo.get_story_by_id", return_value=story), patch(
        "quality_audit.find_char_map_file", return_value=""
    ), patch("quality_audit.resolve_genre_from_context", return_value="western_fantasy"), patch(
        "quality_audit.resolve_golden_profile", return_value=""
    ), patch("quality_audit.fetch_audit_chapter_rows", return_value=rows), patch(
        "quality_audit.audit_chapter_row", side_effect=fake_audit_row
    ), patch("quality_audit.persist_audit_result"), patch(
        "quality_catchup.persist_quality_learnings", return_value=0
    ), patch("arc_review.run_arc_review", return_value=arc_result), patch(
        "quality_audit.request_chapter_repair", side_effect=capture_repair
    ):
        summary = audit_story_range(
            "story-arc-test",
            tiers=(0,),
            arc_review_mode="deterministic",
            arc_window_size=5,
            repair=True,
            dry_run=True,
        )

    assert summary["repaired"] == 5
    assert len(repairs) == 5
    assert len({r["chapter_id"] for r in repairs}) == 5
    assert all(any(code.startswith("arc:") for code in r["issues"]) for r in repairs)
