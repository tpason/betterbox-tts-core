"""Tests for story_analytics helpers."""

from __future__ import annotations


def test_record_source_rank_snapshot_rejects_invalid_rank():
    from story_db.story_pipeline_db.story_analytics import record_source_rank_snapshot

    class FakeConn:
        def execute(self, *args, **kwargs):
            raise AssertionError("should not query when rank invalid")

    assert (
        record_source_rank_snapshot(
            FakeConn(),
            story_id="00000000-0000-0000-0000-000000000001",
            source_code="royalroad",
            rank_name="hot",
            rank_position=0,
        )
        is False
    )
