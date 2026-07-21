"""Unit tests for chapter flag-based polish claim shaping / lock predicate."""
from __future__ import annotations

import inspect

from story_db.story_pipeline_db.repository import (
    _chapter_row_to_polish_job,
    claim_unpolished_chapters,
)


def test_chapter_row_to_polish_job_shape() -> None:
    from datetime import datetime, timezone

    locked_at = datetime(2026, 7, 21, 12, 0, 0, tzinfo=timezone.utc)
    job = _chapter_row_to_polish_job(
        {
            "chapter_id": "11111111-1111-1111-1111-111111111111",
            "story_id": "22222222-2222-2222-2222-222222222222",
            "chapter_number": 7,
            "chapter_title": "Opening",
            "raw_language": "en",
            "polish_attempts": 1,
            "polish_locked_by": "worker-a",
            "polish_locked_at": locked_at,
            "story_title": "Demo",
            "story_original_title": "Demo EN",
            "story_author": "Author",
            "story_description": "Desc",
            "story_language": "en",
            "story_metadata": {"slug": "demo-slug"},
            "source_code": "royalroad",
        },
        max_attempts=3,
    )
    assert job["claim_source"] == "chapter"
    assert job["job_type"] == "polish_chapter"
    assert job["id"].startswith("chapter-claim|11111111-1111-1111-1111-111111111111|worker-a|")
    assert job["payload"]["chapter_number"] == 7
    assert job["payload"]["story_slug"] == "demo-slug"
    assert job["payload"]["raw_language"] == "en"
    assert job["max_attempts"] == 3
    assert job["payload"]["polish_locked_by"] == "worker-a"


def test_claim_predicate_distinguishes_active_lock_from_backoff() -> None:
    src = inspect.getsource(claim_unpolished_chapters)
    assert "polish_locked_by IS NULL" in src
    assert "polish_locked_by IS NOT NULL" in src
    assert "make_interval(mins => %s)" in src
    # Must not treat active locks as free solely via polish_locked_at < now()
    assert "OR c.polish_locked_at < now()\n" not in src
    assert "OR (\n                c.polish_locked_at IS NULL" not in src
