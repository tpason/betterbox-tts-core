#!/usr/bin/env python3
"""Repository integration tests for the P1-A raw-validation gate (GPT P1-A.1 #2).

Proves, against a real DB, that an INVALID incoming raw update:
  - does NOT overwrite an existing valid raw_text_content,
  - does NOT flip an existing is_downloaded=TRUE to FALSE,
  - surfaces _raw_validation so callers can suppress success broadcasts,
  - stores a brand-new challenge chapter as NOT downloaded (no junk raw),
  - is idempotent across repeated attempts,
  - still accepts a genuinely-new VALID update.

SAFETY: creates a throwaway story and deletes it (and its chapters) in teardown.
Gated behind RUN_DB_INTEGRATION=1 so a normal `pytest` run never touches the DB.
Run:  RUN_DB_INTEGRATION=1 STORY_DATABASE_URL=... pytest <this file> -q
"""
from __future__ import annotations

import os
import sys
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

if not os.environ.get("RUN_DB_INTEGRATION"):
    pytest.skip("set RUN_DB_INTEGRATION=1 to run DB integration tests", allow_module_level=True)

from story_db.story_pipeline_db import repository as repo  # noqa: E402
from story_db.story_pipeline_db.db import connect  # noqa: E402

VALID_A = "Chapter One. " + ("The road wound north through the pass. " * 80)
VALID_B = "Chapter One (revised). " + ("A colder wind came down from the peaks. " * 80)
RR_CHALLENGE = (
    "Just a moment...\nEnable JavaScript and cookies to continue\n"
    "Verify you are human by completing the action below.\n"
    "Performance & security by Cloudflare\nRay ID: 8f2a1c9db0e3a7f1\n"
)


@pytest.fixture()
def test_story():
    uid = uuid.uuid4().hex[:12]
    story = repo.upsert_story(
        "royalroad",
        {
            "title": f"P1A Integration Test {uid}",
            "source_url": f"https://example.invalid/p1a-itest/{uid}",
            "source_story_id": f"p1a-itest-{uid}",
            "language": "en",
            "skip_dedup": True,
        },
    )
    sid = story["id"]
    try:
        yield sid
    finally:
        with connect() as conn:
            conn.execute("DELETE FROM chapters WHERE story_id = %s", (sid,))
            conn.execute("DELETE FROM stories WHERE id = %s", (sid,))


def _put(sid, number, raw, downloaded, *, mode=None, sources="royalroad"):
    prev_mode = os.environ.get("CRAWL_RAW_VALIDATION")
    prev_src = os.environ.get("CRAWL_RAW_VALIDATION_SOURCES")
    if mode is not None:
        os.environ["CRAWL_RAW_VALIDATION"] = mode
        os.environ["CRAWL_RAW_VALIDATION_SOURCES"] = sources
    try:
        return repo.upsert_chapter(
            sid,
            {
                "chapter_number": number,
                "title": f"Chapter {number}",
                "source_url": f"https://example.invalid/p1a-itest/ch/{number}",
                "raw_language": "en",
                "raw_text_content": raw,
                "is_downloaded": downloaded,
                "source_code": "royalroad",
            },
        )
    finally:
        for k, v in (("CRAWL_RAW_VALIDATION", prev_mode), ("CRAWL_RAW_VALIDATION_SOURCES", prev_src)):
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def test_invalid_update_preserves_existing_valid_raw_and_downloaded(test_story):
    sid = test_story
    first = _put(sid, 1, VALID_A, True)  # validation off → normal store
    assert first["is_downloaded"] is True
    assert first["raw_text_content"] == VALID_A

    blocked = _put(sid, 1, RR_CHALLENGE, True, mode="enforce")
    # raw preserved, downloaded preserved (OR), decision surfaced as rejected.
    assert blocked["raw_text_content"] == VALID_A, "existing valid raw must NOT be overwritten"
    assert blocked["is_downloaded"] is True, "existing is_downloaded TRUE must NOT flip to FALSE"
    rv = blocked.get("_raw_validation") or {}
    assert rv.get("enforced") is True and rv.get("accepted_new_raw") is False


def test_new_challenge_chapter_not_marked_downloaded(test_story):
    sid = test_story
    row = _put(sid, 2, RR_CHALLENGE, True, mode="enforce")
    assert row["is_downloaded"] is False
    assert not row["raw_text_content"]
    assert (row.get("_raw_validation") or {}).get("enforced") is True


def test_repeated_invalid_attempts_are_idempotent(test_story):
    sid = test_story
    _put(sid, 1, VALID_A, True)
    for _ in range(3):
        row = _put(sid, 1, RR_CHALLENGE, True, mode="enforce")
        assert row["raw_text_content"] == VALID_A
        assert row["is_downloaded"] is True


def test_valid_update_still_accepted_under_enforce(test_story):
    sid = test_story
    _put(sid, 1, VALID_A, True)
    row = _put(sid, 1, VALID_B, True, mode="enforce")
    assert row["raw_text_content"] == VALID_B, "genuine valid update must be stored"
    assert row["is_downloaded"] is True
    assert (row.get("_raw_validation") or {}).get("accepted_new_raw") is True


def test_validator_exception_fails_closed_under_enforce(test_story, monkeypatch):
    sid = test_story
    first = _put(sid, 1, VALID_A, True)
    assert first["raw_text_content"] == VALID_A

    import scripts.story_pipeline.raw_content_validator as rcv

    def boom(**_kw):
        raise RuntimeError("validator exploded")

    monkeypatch.setattr(rcv, "decide_download_policy", boom)
    row = _put(sid, 1, RR_CHALLENGE, True, mode="enforce")
    # Fail CLOSED: unverified raw not promoted, existing valid raw/state preserved.
    assert row["raw_text_content"] == VALID_A
    assert row["is_downloaded"] is True
    rv = row.get("_raw_validation") or {}
    assert rv.get("status") == "error" and rv.get("accepted_new_raw") is False


def _upsert_challenge_story(uid, *, admission):
    prev = os.environ.get("DISCOVERY_ADMISSION")
    prev_src = os.environ.get("DISCOVERY_ADMISSION_SOURCES")
    if admission is not None:
        os.environ["DISCOVERY_ADMISSION"] = admission
        os.environ["DISCOVERY_ADMISSION_SOURCES"] = "royalroad"
    try:
        return repo.upsert_story(
            "royalroad",
            {
                "title": "One moment — Royal Road is checking your connection",
                "source_url": f"https://example.invalid/p1a-chal/{uid}",
                "source_story_id": f"p1a-chal-{uid}",
                "language": "en",
                "skip_dedup": True,
            },
        )
    finally:
        for k, v in (("DISCOVERY_ADMISSION", prev), ("DISCOVERY_ADMISSION_SOURCES", prev_src)):
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def test_direct_new_challenge_title_insert_not_active_under_enforce():
    uid = uuid.uuid4().hex[:12]
    story = _upsert_challenge_story(uid, admission="enforce")
    try:
        assert story.get("is_active") is False, "a direct new challenge-title insert must not be active"
    finally:
        with connect() as conn:
            conn.execute("DELETE FROM chapters WHERE story_id = %s", (story["id"],))
            conn.execute("DELETE FROM stories WHERE id = %s", (story["id"],))


def test_new_challenge_title_unaffected_when_admission_off():
    uid = uuid.uuid4().hex[:12]
    story = _upsert_challenge_story(uid, admission=None)  # OFF → no behavior change
    try:
        assert story.get("is_active") is True
    finally:
        with connect() as conn:
            conn.execute("DELETE FROM chapters WHERE story_id = %s", (story["id"],))
            conn.execute("DELETE FROM stories WHERE id = %s", (story["id"],))


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
