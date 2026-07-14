"""Tests for ranked polish job enqueue (no LLM)."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "story_pipeline"))

from polish_job_enqueue import enqueue_pending_polish_jobs  # noqa: E402
from story_db.story_pipeline_db import repository as repo  # noqa: E402


def test_enqueue_query_uses_reader_rank_priority():
    args = argparse.Namespace(
        story_id=[],
        non_vi_only=True,
        limit=3,
        auto_enqueue_limit=3,
        max_attempts=3,
        translate_model="qwen3:14b",
        post_translate="polish",
        char_map_file="",
        dry_run=True,
        enqueue_from_chapter=0,
        enqueue_to_chapter=0,
        from_chapter=0,
        to_chapter=0,
    )
    conn = MagicMock()
    conn.execute.return_value.fetchall.return_value = []

    with patch("polish_job_enqueue.connect") as mock_connect:
        mock_connect.return_value.__enter__.return_value = conn
        enqueue_pending_polish_jobs(args)

    sql = conn.execute.call_args[0][0]
    assert "reader_rank" in sql
    assert repo.STORY_PRIORITY_ORDER_SQL.split(",")[0].strip() in sql


def test_enqueue_scoped_story_skips_non_vi_filter():
    args = argparse.Namespace(
        story_id=["1a1af87a-e85e-476f-87b7-1aeac2dadb1d"],
        non_vi_only=True,
        limit=5,
        auto_enqueue_limit=5,
        max_attempts=3,
        translate_model="qwen3:14b",
        post_translate="polish",
        char_map_file="",
        dry_run=True,
        enqueue_from_chapter=0,
        enqueue_to_chapter=0,
        from_chapter=0,
        to_chapter=0,
    )
    conn = MagicMock()
    conn.execute.return_value.fetchall.return_value = []

    with patch("polish_job_enqueue.connect") as mock_connect, patch(
        "polish_job_enqueue.repo.get_story_by_id",
        return_value={"metadata": {"quality_pilot_from": 2, "quality_pilot_to": 8}},
    ):
        mock_connect.return_value.__enter__.return_value = conn
        enqueue_pending_polish_jobs(args)

    sql = conn.execute.call_args[0][0]
    params = conn.execute.call_args[0][1]
    assert "story_id = ANY" in sql
    assert "AND (\n            src.code IN" not in sql
    assert params["from_ch"] == 2
    assert params["to_ch"] == 8
