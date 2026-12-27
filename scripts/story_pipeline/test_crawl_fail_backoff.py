#!/usr/bin/env python3
"""Tests for crawl failure classification and backoff hours."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from story_db.story_pipeline_db.repository import (
    classify_crawl_failure,
    crawl_fail_backoff_hours,
)


def test_classify_transient_503():
    err = (
        "RuntimeError: Cannot fetch TruyenFull Today URL after 5 attempts: "
        "https://truyenfull.live/de-ba/trang-99/ | 503 Server Error: Service Unavailable"
    )
    assert classify_crawl_failure(err) == "transient"


def test_classify_permanent_404():
    err = (
        "RuntimeError: Cannot fetch URL after 5 attempts: "
        "https://www.royalroad.com/fiction/168379/null/ | "
        "404 Client Error: Not Found for url: https://www.royalroad.com/fiction/168379/null/"
    )
    assert classify_crawl_failure(err) == "permanent"


def test_classify_permanent_search_page():
    err = "ValueError: TruyenFull URL resolves to search, not a story page: https://truyenfull.live/tien-nghich/"
    assert classify_crawl_failure(err) == "permanent"


def test_classify_unknown_empty():
    assert classify_crawl_failure(None) == "unknown"
    assert classify_crawl_failure("") == "unknown"


def test_backoff_exponential_capped():
    assert crawl_fail_backoff_hours(1, base_hours=2, max_hours=48) == 2
    assert crawl_fail_backoff_hours(2, base_hours=2, max_hours=48) == 4
    assert crawl_fail_backoff_hours(3, base_hours=2, max_hours=48) == 8
    assert crawl_fail_backoff_hours(5, base_hours=2, max_hours=48) == 32
    assert crawl_fail_backoff_hours(6, base_hours=2, max_hours=48) == 48
    assert crawl_fail_backoff_hours(10, base_hours=2, max_hours=48) == 48


def test_missing_catalog_page_does_not_hide_the_story():
    error = "RuntimeError: Cannot fetch {0} | 404 Client Error: Not Found for url: {0}"
    assert classify_crawl_failure(error.format("https://truyenfull.live/x/trang-18/")) == "unknown"
    assert classify_crawl_failure(error.format("https://a.com/novel/x/chapters/?page=3")) == "unknown"
    assert classify_crawl_failure(error.format("https://truyenfull.live/x/")) == "permanent"
