#!/usr/bin/env python3
"""Unit tests for the P1-B chapter-fetch outcome classifier."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.story_pipeline.chapter_fetch_outcome import (  # noqa: E402
    HOST_ERROR,
    LOCKED,
    NOT_FOUND,
    PARSER_ERROR,
    SHORT_VALID,
    STORE,
    TRANSIENT,
    classify_chapter_outcome,
)

LONG_VALID = "Chapter 1 — The Road\n\n" + ("The caravan pressed on through the dusk. " * 80)
CHALLENGE = (
    "Just a moment...\nEnable JavaScript and cookies to continue\nVerify you are human.\n"
    "Performance & security by Cloudflare\nRay ID: 8f2a1c9db0e3a7f1\n"
)


def test_valid_long_content_is_store():
    assert classify_chapter_outcome(content=LONG_VALID) == STORE


def test_short_valid_is_short_valid_not_miss():
    assert classify_chapter_outcome(content="Mở đầu. Mưa rơi.", min_chars=80) == SHORT_VALID


def test_challenge_body_is_not_rejected_here():
    # The classifier must NOT enforce raw validation: a challenge body classifies as STORE.
    # Rejection is the env-gated job of repository.upsert_chapter (CRAWL_RAW_VALIDATION).
    assert classify_chapter_outcome(content=CHALLENGE, source_code="royalroad") == STORE


def test_empty_body_is_transient_not_end():
    assert classify_chapter_outcome(content="") == TRANSIENT
    assert classify_chapter_outcome(content=None) == TRANSIENT


def test_locked_flag():
    assert classify_chapter_outcome(content=LONG_VALID, looks_locked=True) == LOCKED


def test_host_unavailable_is_host_error():
    assert classify_chapter_outcome(content=None, error=Exception("503"), host_unavailable=True) == HOST_ERROR


def test_rate_limit_429_is_host_error():
    # 429 → back off the host (cooldown), do not keep hitting it chapter after chapter.
    assert classify_chapter_outcome(content=None, error=Exception("429 Client Error: Too Many Requests")) == HOST_ERROR


def test_transient_exception():
    assert classify_chapter_outcome(content=None, error=Exception("Read timed out")) == TRANSIENT


def test_parser_error_does_not_stop():
    assert classify_chapter_outcome(content=None, error=Exception("Cannot find VN chapter content")) == PARSER_ERROR


def test_permanent_404_is_not_found_chapter_level():
    # A 404 for ONE chapter must skip it, never stop the story.
    assert classify_chapter_outcome(content=None, error=Exception("404 Client Error: Not Found for url")) == NOT_FOUND


if __name__ == "__main__":
    import pytest

    raise SystemExit(pytest.main([__file__, "-q"]))
