"""Tests for polish_worker auto quality repair."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "story_pipeline"))

from polish_worker import QualityGateError, run_one  # noqa: E402


def test_run_one_auto_repair_on_quality_gate() -> None:
    job = {
        "id": "job-1",
        "chapter_id": "chap-1",
        "story_id": "story-1",
        "payload": {"chapter_number": 5, "story_slug": "test", "genre": "western_fantasy"},
    }
    args = argparse.Namespace(
        story_memory_dir="",
        auto_quality_repair=True,
        retry_delay=60,
    )
    call_order: list[str] = []
    with patch("polish_worker.process_job", side_effect=QualityGateError("gate fail", issues=["wrong_pronoun:3"])):
        with patch("polish_worker.repo.fail_story_job", side_effect=lambda *a, **k: call_order.append("fail") or {}) as fail_mock:
            with patch(
                "quality_remediation.request_chapter_repair",
                side_effect=lambda *a, **k: call_order.append("repair") or {"ok": True, "action": "repolish", "attempts": 1},
            ):
                with patch("quality_catchup.persist_quality_learnings", return_value=1):
                    run_one(job, args)
    # The repair is requested first: a soft_edit closes the job instead of failing it.
    assert call_order == ["repair", "fail"]
    assert fail_mock.call_count == 1


def test_run_one_fails_job_when_auto_repair_disabled() -> None:
    job = {"id": "job-2", "chapter_id": "chap-2", "story_id": "story-2", "payload": {"chapter_number": 1}}
    args = argparse.Namespace(story_memory_dir="", auto_quality_repair=False, retry_delay=60)
    with patch("polish_worker.process_job", side_effect=QualityGateError("gate fail", issues=["cjk_not_translated:9"])):
        with patch("polish_worker.repo.fail_story_job") as fail_mock:
            run_one(job, args)
    fail_mock.assert_called_once()
