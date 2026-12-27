#!/usr/bin/env python3
from __future__ import annotations

import argparse
from pathlib import Path
from unittest.mock import MagicMock

from scripts.story_pipeline.crawl_stories_from_db import (
    _chapter_fetch_eligible,
    _chapter_state_skip,
    _first_missing_chapter,
    _max_downloaded_chapter,
    _prefetch_chapters,
    _truyenfull_catalog_anchor,
    _truyenfull_tail_min_page,
)
from scripts.story_pipeline.crawl_truyenfull_today_chapters import (
    _catalog_page_number,
    parse_status,
)


def test_chapter_state_skip_downloaded():
    states = {5: {"is_downloaded": True, "has_raw": True, "is_locked": False}}
    assert _chapter_state_skip(states, {}, 5, overwrite=False) == "downloaded"
    assert _chapter_state_skip(states, {}, 5, overwrite=True) is None
    assert _chapter_state_skip(states, {}, 6, overwrite=False) is None


def test_chapter_state_skip_locked():
    states = {3: {"is_downloaded": False, "has_raw": False, "is_locked": True}}
    assert _chapter_state_skip(states, {}, 3, overwrite=False) == "locked"


def test_max_downloaded_chapter():
    states = {
        1: {"is_downloaded": True, "has_raw": True},
        9: {"is_downloaded": False, "has_raw": True},
        4: {"is_downloaded": False, "has_raw": False},
    }
    assert _max_downloaded_chapter(states) == 9


def test_truyenfull_tail_min_page():
    assert _truyenfull_tail_min_page(0) == 1
    assert _truyenfull_tail_min_page(25) == 1
    assert _truyenfull_tail_min_page(40) == 1
    assert _truyenfull_tail_min_page(151) == 2
    assert _truyenfull_tail_min_page(6973) == 138


def test_truyenfull_catalog_anchor_gap_pulls_earlier_page():
    states = {
        **{n: {"is_downloaded": True, "has_raw": True} for n in range(1, 50)},
        50: {"is_downloaded": False, "has_raw": False},
        **{n: {"is_downloaded": True, "has_raw": True} for n in range(51, 101)},
    }
    assert _first_missing_chapter(states, through=100) == 50
    assert _truyenfull_catalog_anchor(states) == 50
    assert _truyenfull_tail_min_page(50) == 1


def test_truyenfull_catalog_anchor_contiguous_uses_tail():
    states = {n: {"is_downloaded": True, "has_raw": True} for n in range(1, 101)}
    assert _first_missing_chapter(states, through=100) is None
    assert _truyenfull_catalog_anchor(states) == 100
    assert _truyenfull_tail_min_page(200) == 2


def test_parse_status_ignores_site_menu():
    menu = "Truyện - Đọc Truyện Full | TruyenFull Truyện Full Dưới 100 chương "
    assert parse_status(menu + "Trạng thái: Đang ra") == "Đang ra"
    assert parse_status(menu + "Trạng thái: Full Ngày đăng") == "Hoàn thành"
    assert parse_status(menu) == ""


def test_catalog_page_number():
    story = "https://truyenfull.live/foo/"
    assert _catalog_page_number(story, story) == 1
    assert _catalog_page_number(story, "https://truyenfull.live/foo/trang-12/") == 12


def test_prefetch_skips_db_downloaded():
    args = argparse.Namespace(
        chapter_workers=2,
        timeout=5,
        retries=1,
        retry_sleep=0.0,
        overwrite=False,
    )
    chapters = [
        {"number": 1, "url": "https://example.com/1"},
        {"number": 2, "url": "https://example.com/2"},
    ]
    states = {1: {"is_downloaded": True, "has_raw": True, "is_locked": False}}
    fetch_fn = MagicMock(return_value="text")
    prefetched = _prefetch_chapters(
        chapters,
        raw_path_fn=lambda n: Path(f"/tmp/nope/chapter{n:04d}.txt"),
        fetch_fn=fetch_fn,
        args=args,
        states=states,
    )
    assert len(prefetched) == 1
    assert "https://example.com/2" in prefetched
    fetch_fn.assert_called_once()


def test_chapter_fetch_eligible_respects_states():
    args = argparse.Namespace(overwrite=False)
    states = {7: {"is_downloaded": True, "has_raw": True, "is_locked": False}}
    assert not _chapter_fetch_eligible(
        {"number": 7},
        7,
        Path("/tmp/missing.txt"),
        args,
        states=states,
    )


def test_truyenfull_catalog_tolerates_only_missing_pages_at_the_end(monkeypatch):
    import pytest
    import requests

    from scripts.story_pipeline import crawl_truyenfull_today_chapters as tf

    base = "https://truyenfull.live/x/"
    pages = "".join(f'<a href="{base}trang-{n}/">{n}</a>' for n in (2, 3, 4))

    def fake_fetch(url, *args, missing, **kwargs):
        if url.endswith(tuple(f"trang-{n}/" for n in missing)):
            response = requests.Response()
            response.status_code = 404
            raise RuntimeError("404") from requests.HTTPError(response=response)
        number = url.rstrip("/")[-1].replace("x", "1")
        return f'<h1>X</h1>{pages}<ul class="list-chapter"><a href="{base}chuong-{number}/">Chương {number}</a></ul>'

    monkeypatch.setattr(tf, "fetch_html", lambda *a, **k: fake_fetch(*a, missing=(4,), **k))
    assert [c["number"] for c in tf.parse_catalog(base, retry_sleep=0)["chapters"]] == [1, 2, 3]
    monkeypatch.setattr(tf, "fetch_html", lambda *a, **k: fake_fetch(*a, missing=(2, 4), **k))
    with pytest.raises(RuntimeError):
        tf.parse_catalog(base, retry_sleep=0)
    monkeypatch.setattr(tf, "fetch_html", lambda *a, **k: fake_fetch(*a, missing=(2, 3, 4), **k))
    assert [c["number"] for c in tf.parse_catalog(base, retry_sleep=0)["chapters"]] == [1]


def test_wetriedtls_finds_the_last_chapter_at_any_count():
    from scripts.story_pipeline.crawl_wetriedtls_chapters import last_existing_chapter

    for count in (0, 1, 7, 700, 950):
        assert last_existing_chapter(lambda n: n <= count) == count


def test_freewebnovel_sees_chapters_newer_than_the_stored_total(monkeypatch):
    from scripts.story_pipeline import crawl_stories_from_db as crawl

    page = '<h1>X</h1><a href="/novel/x/chapter-101">new</a><a href="/novel/other/chapter-900">other</a>'
    monkeypatch.setattr(crawl, "fetch_public_en_html", lambda *a, **k: page)
    row = {"source_url": "https://freewebnovel.com/novel/x", "total_chapters": 100}
    args = argparse.Namespace(timeout=1, retries=1, retry_sleep=0)
    assert crawl.parse_freewebnovel_catalog(row, args)["total_chapters"] == 101


def test_wetriedtls_does_not_take_a_fetch_failure_for_the_last_chapter(monkeypatch):
    import pytest
    import requests

    from scripts.story_pipeline import crawl_wetriedtls_chapters as wt

    def answer(status):
        def get(*args, **kwargs):
            response = requests.Response()
            response.status_code = status
            response._content = b'<html></html>'
            return response

        return type("FakeSession", (), {"get": staticmethod(get)})()

    assert wt.chapter_exists("x", 5, answer(404), 1, 0) is False
    for status in (200, 403, 429, 503):
        with pytest.raises(RuntimeError):
            wt.chapter_exists("x", 5, answer(status), 1, 0)


def test_wetriedtls_takes_the_chapter_text_not_the_page_code():
    import json

    from scripts.story_pipeline.crawl_wetriedtls_chapters import extract_chapter_content

    def push(text):
        return f"self.__next_f.push([1,{json.dumps(text)}])"

    code = '0:{"P":null,"x":"<p>' + "z" * 400 + '"}'
    body = "<p>" + "Real text. " * 40 + "</p>"
    assert extract_chapter_content(push(code) + push(body)).startswith("Real text.")
    assert extract_chapter_content(push(code)) == ""
