"""Re-crawl and discovery must not wipe stored story data. DB tests run in one transaction and roll back."""
from contextlib import contextmanager
from unittest.mock import patch

import psycopg
import pytest

from scripts.story_pipeline.crawl_stories_from_db import _align_numbers_with_db
from story_db.story_pipeline_db import repository as repo

BASE = "https://docln.net/truyen/1-x"


def _chapters(*ids):
    return [{"number": i, "url": f"{BASE}/c{cid}-chuong"} for i, cid in enumerate(ids, start=1)]


def _numbers(chapters):
    return {c["url"].rsplit("/c", 1)[1].split("-")[0]: c["number"] for c in chapters}


def _stored(*ids):
    return {i: f"{BASE}/c{cid}-old-slug" for i, cid in enumerate(ids, start=1)}


def test_align_new_story_and_plain_append():
    assert _numbers(_align_numbers_with_db(_chapters(1, 2), {}, "t")) == {"1": 1, "2": 2}
    assert _numbers(_align_numbers_with_db(_chapters(1, 2, 3), _stored(1, 2), "t")) == {"1": 1, "2": 2, "3": 3}


def test_align_after_source_removed_early_chapters():
    aligned = _align_numbers_with_db(_chapters(1, 5, 6, 7), _stored(1, 2, 3, 4, 5), "t")
    assert _numbers(aligned) == {"1": 1, "5": 5, "6": 6, "7": 7}


def test_align_insert_in_middle_fills_only_a_real_gap():
    aligned = _align_numbers_with_db(_chapters(1, 9, 2, 3), _stored(1, 2), "t")
    assert _numbers(aligned) == {"1": 1, "2": 2, "3": 3}
    stored = {1: f"{BASE}/c1", 3: f"{BASE}/c3"}
    assert _numbers(_align_numbers_with_db(_chapters(1, 2, 3), stored, "t")) == {"1": 1, "2": 2, "3": 3}


def test_align_leaves_ambiguous_gap_open():
    stored = {1: f"{BASE}/c1", 3: f"{BASE}/c3"}
    assert _numbers(_align_numbers_with_db(_chapters(1, 9, 2, 3), stored, "t")) == {"1": 1, "3": 3}
    stored = {1: f"{BASE}/c1", 4: f"{BASE}/c4"}
    assert _numbers(_align_numbers_with_db(_chapters(1, 2, 3, 4), stored, "t")) == {"1": 1, "2": 2, "3": 3, "4": 4}


def test_align_unrelated_catalog_saves_nothing():
    assert _align_numbers_with_db(_chapters(8, 9), _stored(1, 2), "t") == []


@pytest.fixture
def rolled_back_db():
    try:
        with repo.connect():
            pass
    except psycopg.OperationalError:
        pytest.skip("story database is not running")
    with repo.connect() as conn:

        @contextmanager
        def same_connection():
            yield conn

        with patch.object(repo, "connect", same_connection):
            yield conn
        conn.rollback()


FULL = {
    "title": "Truyện thử zzqx",
    "author": "Tác giả zzqx",
    "category": "Tiên Hiệp",
    "status": "Đang ra",
    "language": "vi",
    "description": "mô tả",
    "source_url": "https://docln.net/truyen/zzqx-1",
    "rank_name": "ai-dich",
    "rank_position": 7,
    "locked_chapters": 3,
    "is_completed": True,
}
KEPT = ("author", "status", "description", "rank_name", "rank_position", "locked_chapters", "is_completed", "primary_category_id")


def _row(conn, story_id):
    return conn.execute("SELECT * FROM stories WHERE id = %s", (story_id,)).fetchone()


@pytest.mark.parametrize("with_id", [True, False])
def test_partial_upsert_keeps_stored_fields(rolled_back_db, with_id):
    story_id = repo.upsert_story("docln", FULL)["id"]
    before = _row(rolled_back_db, story_id)
    partial = {"title": FULL["title"], "language": "vi", "source_url": FULL["source_url"], "category": "Tiên Hiệp"}
    if with_id:
        partial["id"] = story_id
    assert repo.upsert_story("docln", partial)["id"] == story_id
    after = _row(rolled_back_db, story_id)
    assert {k: after[k] for k in KEPT} == {k: before[k] for k in KEPT}


def test_recrawl_is_not_redirected_to_same_title_on_other_source(rolled_back_db):
    own = repo.upsert_story("docln", {**FULL, "skip_dedup": True})["id"]
    other = repo.upsert_story(
        "truyenfull_today", {**FULL, "source_url": "https://truyenfull.live/zzqx/", "skip_dedup": True}
    )["id"]
    assert own != other
    assert repo.upsert_story("docln", {**FULL, "id": own})["id"] == own


def test_discovery_only_refreshes_rank_of_stored_story(rolled_back_db):
    story_id = repo.upsert_story("docln", FULL)["id"]
    before = _row(rolled_back_db, story_id)
    kwargs = dict(source_story_id="zzqx-1", rank_name="top", rank_position=2)
    assert repo.update_story_source_rank("docln", FULL["source_url"] + "/", **kwargs)["id"] == story_id
    after = _row(rolled_back_db, story_id)
    assert (after["rank_name"], after["rank_position"]) == ("top", 2)
    skip = {"rank_name", "rank_position", "metadata", "updated_at"}
    assert {k: v for k, v in after.items() if k not in skip} == {k: v for k, v in before.items() if k not in skip}
    assert repo.update_story_source_rank("docln", "https://docln.net/truyen/zzqx-none", **kwargs) is None


def test_fanmtl_discovery_url_matches_crawler_identity():
    from scripts.story_pipeline import discover_hot_stories as discover

    url = "https://fanmtl.com/novel/kks39749.html"
    assert discover.canonical_story_url(url + "/") == url
    assert discover.stable_source_story_id(url) == "kks39749"
    assert discover.canonical_story_url("https://docln.net/truyen/1-x") == "https://docln.net/truyen/1-x/"


def test_empty_slash_twin_is_recognised_and_rank_goes_to_filled_row(rolled_back_db):
    empty = repo.upsert_story("docln", {**FULL, "source_url": FULL["source_url"] + "/", "skip_dedup": True})
    filled = repo.upsert_story("docln", {**FULL, "skip_dedup": True})
    assert (repo.find_filled_url_twin(empty) is None) != (repo.find_filled_url_twin(filled) is None)
    repo.upsert_chapter(filled["id"], {"chapter_number": 1, "title": "c", "source_url": BASE + "/c1"})
    assert str(repo.find_filled_url_twin(empty)["id"]) == str(filled["id"])
    assert repo.find_filled_url_twin(filled) is None
    ranked = repo.update_story_source_rank(
        "docln", empty["source_url"], source_story_id="x", rank_name="top", rank_position=1
    )
    assert ranked["id"] == filled["id"]


def test_recrawl_keeps_local_details_once_story_has_chapters(rolled_back_db):
    story_id = repo.upsert_story("docln", {**FULL, "cover_image_url": "/covers/a.webp"})["id"]
    site = {"title": "Tên mới", "author": "Khác", "description": "khác", "cover_image_url": "https://x/y.jpg", "category": "Đô Thị"}
    first = repo.upsert_story("docln", {**FULL, **site, "id": story_id})
    assert (first["title"], first["cover_image_url"]) == ("Tên mới", "/covers/a.webp")
    repo.upsert_chapter(story_id, {"chapter_number": 1, "title": "c", "source_url": BASE + "/c1"})
    before = _row(rolled_back_db, story_id)
    repo.upsert_story("docln", {**FULL, "title": "Lần ba", "description": "z", "id": story_id, "status": "Hoàn thành", "total_chapters": 9})
    after = _row(rolled_back_db, story_id)
    same = ("title", "author", "description", "cover_image_url", "category", "primary_category_id")
    assert {k: after[k] for k in same} == {k: before[k] for k in same}
    assert (after["status"], after["total_chapters"]) == ("Hoàn thành", 9)


@pytest.mark.parametrize("source", ["scribblehub", "hostednovel"])
def test_standalone_crawler_does_not_fetch_stored_chapter(rolled_back_db, monkeypatch, source):
    import importlib
    from types import SimpleNamespace

    module = importlib.import_module(f"scripts.story_pipeline.crawl_{source}_chapters")
    story = repo.upsert_story("docln", FULL)
    repo.upsert_chapter(
        story["id"],
        {"chapter_number": 1, "title": "c", "source_url": BASE + "/c1", "raw_text_content": "bản gốc", "is_downloaded": True},
    )
    monkeypatch.setattr(module, "fetch_chapter_text", lambda *a, **k: pytest.fail("fetched a stored chapter"))
    args = SimpleNamespace(
        from_chapter=0, to_chapter=0, max_chapters=0, write_files=False, no_write_files=True, overwrite=False,
        min_text_chars=1, chapter_delay=0, enqueue_polish=False, stop_on_error=True, raw_en_output_root="x",
    )
    catalog = {"slug": "x", "chapters": [{"number": 1, "url": BASE + "/c1"}]}
    assert module.download_chapters_to_db(None, story, catalog, args)["skipped"] == 1


def test_recrawl_request_makes_stored_chapter_fetchable(rolled_back_db):
    story = repo.upsert_story("docln", FULL)
    repo.upsert_chapter(
        story["id"],
        {"chapter_number": 1, "title": "c", "source_url": BASE + "/c1", "raw_text_content": "bản gốc", "is_downloaded": True},
    )
    assert repo.downloaded_chapter_numbers(story["id"]) == {1}
    repo.request_chapter_recrawl(story["id"], chapter_numbers=[1], touch_story_catalog=False)
    assert repo.downloaded_chapter_numbers(story["id"]) == set()


def test_empty_status_from_source_keeps_stored_status(rolled_back_db):
    repo.upsert_story("docln", {**FULL, "status": "Ongoing"})
    assert repo.upsert_story("docln", {**FULL, "status": ""})["status"] == "Ongoing"


@pytest.mark.parametrize(
    ("status", "expected"),
    [("Đã hoàn thành", True), ("Hoàn thành", True), ("Completed", True), ("已完结", True),
     ("Đang tiến hành", False), ("Tạm ngưng", False), ("", None), (None, None)],
)
def test_completed_from_status(status, expected):
    from scripts.story_pipeline.crawl_utils import completed_from_status

    assert completed_from_status(status) is expected


def test_completed_story_with_missing_chapters_is_still_crawled(rolled_back_db):
    story_id = str(repo.upsert_story("docln", {**FULL, "total_chapters": 2})["id"])

    def listed():
        return story_id in {str(s["id"]) for s in repo.list_active_stories(source_codes=["docln"], only_incomplete=True)}

    def add(number):
        chapter = {"chapter_number": number, "title": "c", "source_url": f"{BASE}/c{number}"}
        repo.upsert_chapter(story_id, chapter)
        rolled_back_db.execute("UPDATE chapters SET is_downloaded = TRUE, raw_text_content = 'x' WHERE story_id = %s", (story_id,))

    add(1)
    assert listed() is False  # its catalog was read just now
    rolled_back_db.execute("UPDATE stories SET last_catalog_checked_at = now() - interval '8 days' WHERE id = %s", (story_id,))
    assert listed()
    add(2)
    assert not listed()


@pytest.mark.parametrize(("anchor", "page"), [(1, 1), (201, 3), (351, 6), (901, 17)])
def test_truyenfull_tail_starts_before_first_missing_chapter(anchor, page):
    from scripts.story_pipeline.crawl_stories_from_db import _truyenfull_tail_min_page

    assert _truyenfull_tail_min_page(anchor) == page
    assert (page - 1) * 50 < anchor


def test_max_chapters_counts_only_chapters_to_fetch():
    from argparse import Namespace

    from scripts.story_pipeline import crawl_stories_from_db as crawl

    done = {"has_raw": True, "is_downloaded": True, "is_locked": False}
    states = {n: done for n in range(1, 201)} | {10: {**done, "is_downloaded": False}, 50: {"is_locked": True}}
    catalog = [{"number": n} for n in range(1, 301)]
    args = Namespace(max_chapters=3, overwrite=False)
    assert [c["number"] for c in crawl._chapters_to_fetch(catalog, states, args)] == [10, 50, 201]
    paid = [{"number": 1, "need_pay": True}]
    assert crawl._chapters_to_fetch(paid, {}, args) == paid
    assert crawl._truyenfull_catalog_anchor(states) == 10
    assert crawl._missing_ranges({1: done, 2: done, 5: done, 7: done}) == [(3, 4), (6, 6)]
