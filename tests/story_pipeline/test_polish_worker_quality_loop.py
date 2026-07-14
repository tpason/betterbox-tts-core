"""polish_worker closed-loop: learn on fail, inline retry, then auto-repair."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "story_pipeline"))

from polish_worker import QualityGateError, run_one  # noqa: E402


def _args(**overrides) -> argparse.Namespace:
    base = dict(
        auto_quality_loop=True,
        auto_quality_repair=True,
        quality_inline_retries=1,
        overwrite=False,
        chapter_repair_hints="",
        retry_delay=0,
        story_memory_dir="",
    )
    base.update(overrides)
    return argparse.Namespace(**base)


def _job() -> dict:
    return {
        "id": "job-1",
        "chapter_id": "ch-uuid-1",
        "story_id": "story-uuid-1",
        "payload": {
            "story_slug": "regressor",
            "chapter_number": 3,
            "genre": "korean_cultivation",
        },
    }


@patch("polish_worker.repo.fail_story_job")
@patch("polish_worker.process_job", side_effect=[QualityGateError("gate", issues=["term_alignment:hand_seal"]), None])
@patch("polish_worker._maybe_record_pipeline_gotchas")
@patch("polish_worker._maybe_record_quality_catchup")
def test_run_one_inline_retry_after_learn(mock_learn, mock_gotcha, mock_process, mock_fail):
    args = _args()
    run_one(_job(), args)
    assert mock_process.call_count == 2
    mock_learn.assert_called()
    mock_gotcha.assert_called()
    # C1: shared CLI/worker args must not keep overwrite=True after a gated retry.
    assert args.overwrite is False
    assert not (args.chapter_repair_hints or "").strip()
    retry_ns = mock_process.call_args_list[1].args[1]
    assert retry_ns.overwrite is True
    assert "hand_seal" in (retry_ns.chapter_repair_hints or "") or retry_ns.chapter_repair_hints
    mock_fail.assert_not_called()


@patch("polish_worker.repo.fail_story_job")
@patch("polish_worker.process_job", side_effect=QualityGateError("gate", issues=["golden:forbidden"]))
@patch("polish_worker._maybe_record_quality_catchup")
@patch("quality_remediation.request_chapter_repair", return_value={"ok": True, "action": "repolish", "attempts": 1, "max_attempts": 3})
def test_run_one_auto_repair_after_inline_exhausted(mock_repair, mock_learn, mock_process, mock_fail):
    run_one(_job(), _args(quality_inline_retries=0))
    assert mock_process.call_count == 1
    mock_fail.assert_called_once()
    mock_repair.assert_called_once()


@patch("polish_job_enqueue.connect")
@patch("polish_worker.repo.get_story_by_id", return_value={"metadata": {"quality_pilot_from": 1, "quality_pilot_to": 10}})
def test_auto_enqueue_respects_pilot_metadata(mock_story, mock_connect):
    from polish_worker import _auto_enqueue_pending_polish_jobs

    conn = MagicMock()
    mock_connect.return_value.__enter__.return_value = conn
    conn.execute.return_value.fetchall.return_value = []

    args = argparse.Namespace(
        auto_enqueue_pending=True,
        story_id=["1a1af87a-e85e-476f-87b7-1aeac2dadb1d"],
        enqueue_from_chapter=0,
        enqueue_to_chapter=0,
        auto_enqueue_limit=5,
        char_map_file="",
        max_attempts=3,
        translate_model="qwen3:14b",
        post_translate="polish",
        dry_run=True,
    )
    _auto_enqueue_pending_polish_jobs(args)
    params = conn.execute.call_args[0][1]
    assert params["from_ch"] == 1
    assert params["to_ch"] == 10
