#!/usr/bin/env python3
"""P1-B loop regression tests: a bad chapter must not hide later chapters.

Drives crawl_generic_vn_story with mocked catalog/fetch/upsert (no network, no DB) and
asserts which chapter numbers get stored. Covers front-gap, middle-gap, valid-short,
host-level stop, and idempotency.
"""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import scripts.story_pipeline.crawl_stories_from_db as m  # noqa: E402

LONG_VALID = "The caravan pressed on through the dusk and did not stop. " * 60


def _args():
    return SimpleNamespace(
        timeout=5, retries=0, retry_sleep=0, max_chapters=0,
        text_output_root="/tmp/p1b-nope", catalog_output_root="/tmp/p1b-nope",
        overwrite=False, overwrite_catalog=False, min_text_chars=80,
        chapter_delay=0, no_persist_files=True,
    )


def _install(monkeypatch, fetch_fn, *, n=5, host_detect=None):
    catalog = {"slug": "s", "title": "T",
               "chapters": [{"number": i, "url": f"http://x/{i}", "title": f"c{i}"} for i in range(1, n + 1)]}
    monkeypatch.setattr(m, "crawl_generic_vn_catalog", lambda *a, **k: catalog)
    monkeypatch.setattr(m.repo, "upsert_source", lambda *a, **k: None)
    monkeypatch.setattr(m.repo, "upsert_story", lambda *a, **k: {"id": "sid"})
    # merged code consults crawl states to skip already-fetched chapters; no DB here.
    monkeypatch.setattr(m.repo, "list_story_chapter_crawl_states", lambda *a, **k: {})
    monkeypatch.setattr(m, "write_if_needed", lambda *a, **k: True)
    monkeypatch.setattr(m, "_prefetch_chapters", lambda *a, **k: {})
    monkeypatch.setattr(m, "enqueue_polish_for_args", lambda *a, **k: None)
    if host_detect is not None:
        monkeypatch.setattr(m, "is_source_unavailable_error", host_detect)
    stored: list[int] = []

    def _capture(story, **kw):
        if kw.get("raw_text_content"):
            stored.append(kw["chapter_number"])
        return {"is_downloaded": bool(kw.get("raw_text_content")), "id": "c"}

    monkeypatch.setattr(m, "upsert_downloaded_chapter", _capture)
    monkeypatch.setattr(m, "fetch_generic_vn_text", fetch_fn)
    return stored


def _run():
    m.crawl_generic_vn_story(
        {"source_url": "http://x/story", "title": "T"},
        _args(), source_code="truyenfull_today", source_name="x", base_url="http://x",
    )


def test_middle_gap_does_not_hide_later_chapters(monkeypatch):
    def fetch(url, **kw):
        if url.endswith("/2"):
            raise Exception("Cannot find VN chapter content")
        return LONG_VALID
    stored = _install(monkeypatch, fetch)
    _run()
    assert stored == [1, 3, 4, 5], stored  # ch2 skipped, 3-5 still processed


def test_front_gap_does_not_hide_later_chapters(monkeypatch):
    def fetch(url, **kw):
        if url.endswith("/1"):
            raise Exception("Cannot find VN chapter content")
        return LONG_VALID
    stored = _install(monkeypatch, fetch)
    _run()
    assert stored == [2, 3, 4, 5], stored


def test_valid_short_chapter_is_stored_and_not_terminal(monkeypatch):
    def fetch(url, **kw):
        if url.endswith("/2"):
            return "Mở đầu. Mưa rơi lặng lẽ."  # short but legit
        return LONG_VALID
    stored = _install(monkeypatch, fetch)
    _run()
    assert stored == [1, 2, 3, 4, 5], stored


def test_host_level_failure_stops_run(monkeypatch):
    def fetch(url, **kw):
        if url.endswith("/3"):
            raise RuntimeError("HOSTDOWN 503")
        return LONG_VALID
    stored = _install(monkeypatch, fetch, host_detect=lambda e: "HOSTDOWN" in str(e))
    _run()
    assert stored == [1, 2], stored  # stop at the host failure, do not storm


def test_idempotent_across_runs(monkeypatch):
    def fetch(url, **kw):
        if url.endswith("/2"):
            raise Exception("Cannot find VN chapter content")
        return LONG_VALID
    stored = _install(monkeypatch, fetch)
    _run()
    first = list(stored)
    stored.clear()
    _run()
    assert stored == first == [1, 3, 4, 5]


if __name__ == "__main__":
    import pytest

    raise SystemExit(pytest.main([__file__, "-q"]))
