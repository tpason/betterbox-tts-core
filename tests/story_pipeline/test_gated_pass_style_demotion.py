"""Phase 2: soft_edit_chapter enqueue + gated style demotion."""
from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "story_pipeline"))

from polish_worker import (  # noqa: E402
    QualityGateError,
    _is_style_surface_issue,
    _rewrite_trigger_issues,
)


def test_style_surface_detection():
    assert _is_style_surface_issue("en_title_leak:Chief")
    assert _is_style_surface_issue("stiff_calque:các mày")
    assert _is_style_surface_issue("stiff_style:một cách")
    assert not _is_style_surface_issue("repeated_content")
    assert not _is_style_surface_issue("golden:forbidden:'hồi phục'")


def test_rewrite_trigger_filters_style_only():
    assert _rewrite_trigger_issues(["en_title_leak:Manager", "stiff_calque:x"]) == []
    assert _rewrite_trigger_issues(["repeated_content", "stiff_calque:x"]) == ["repeated_content"]


def test_request_soft_edit_enqueues(monkeypatch):
    from quality_remediation import request_chapter_repair

    monkeypatch.setattr(
        "quality_remediation.enqueue_soft_edit_chapter",
        lambda chapter_id, issues, dry_run=False, overwrite=False: {
            "ok": True,
            "action": "soft_edit",
            "job_id": "job-soft-1",
            "fingerprint": "abc",
            "overwrite": False,
            "message": "soft_edit_chapter_enqueued",
        },
    )
    out = request_chapter_repair("fake-id", ["stiff_calque:x", "en_title_leak:Manager"])
    assert out["ok"] is True
    assert out["action"] == "soft_edit"
    assert out.get("job_id") == "job-soft-1"
    assert out.get("overwrite") is False


@patch("polish_worker.repo.fail_story_job")
@patch("polish_worker.repo.complete_story_job")
@patch("polish_worker.process_job", side_effect=QualityGateError("gate", issues=["stiff_calque:các mày"]))
@patch("polish_worker._maybe_record_quality_catchup")
@patch(
    "quality_remediation.request_chapter_repair",
    return_value={"ok": True, "action": "soft_edit", "job_id": "j1", "overwrite": False},
)
def test_run_one_style_only_skips_inline_and_enqueues_soft(
    mock_repair, mock_learn, mock_process, mock_complete, mock_fail
):
    import argparse

    from polish_worker import run_one

    args = argparse.Namespace(
        auto_quality_loop=True,
        auto_quality_repair=True,
        quality_inline_retries=2,
        overwrite=False,
        chapter_repair_hints="",
        retry_delay=0,
        story_memory_dir="",
    )
    job = {
        "id": "job-1",
        "job_type": "polish_chapter",
        "chapter_id": "ch-uuid-1",
        "story_id": "story-uuid-1",
        "payload": {"story_slug": "regressor", "chapter_number": 3, "genre": "korean_cultivation"},
    }
    run_one(job, args)
    assert mock_process.call_count == 1  # no inline full rewrite
    mock_repair.assert_called_once()
    assert args.overwrite is False
    # Polish job must be closed as done/pending-human-gate — not fail→pending reclaim.
    mock_complete.assert_called_once()
    payload = mock_complete.call_args.kwargs.get("result_payload") or mock_complete.call_args[1].get(
        "result_payload"
    )
    if payload is None and mock_complete.call_args.args:
        # complete_story_job(job_id, result_payload=...)
        payload = mock_complete.call_args.kwargs.get("result_payload")
    assert mock_complete.call_args.kwargs["result_payload"]["soft_edit_enqueued"] is True
    assert mock_complete.call_args.kwargs["result_payload"]["quality_passed"] is False
    assert mock_complete.call_args.kwargs["result_payload"]["pending_human_gate"] is True
    mock_fail.assert_not_called()
