#!/usr/bin/env python3
"""Tests for discovery stable ids and source_story_id dedup grouping."""
from __future__ import annotations

import importlib.util
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qsl, urlparse

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _stable_source_story_id(url: str) -> str:
    """Mirror discover_hot_stories.stable_source_story_id (avoid loading full module)."""
    parsed = urlparse(url)
    query = dict(parse_qsl(parsed.query, keep_blank_values=True))
    for key in ("bookId", "productNo", "novelId"):
        if query.get(key):
            return query[key]
    path = parsed.path.rstrip("/")
    fiction = re.search(r"/fiction/(\d+)", path)
    if fiction:
        return fiction.group(1)
    numeric = re.search(r"/(?:series|novel|book)/(\d+)(?:/|$)", path)
    if numeric:
        return numeric.group(1)
    return path.rsplit("/", 1)[-1] or url


def _load_dedup():
    path = ROOT / "scripts/story_pipeline/deduplicate_stories.py"
    spec = importlib.util.spec_from_file_location("deduplicate_stories", path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_stable_source_story_id_royalroad_uses_fiction_id():
    url_a = "https://www.royalroad.com/fiction/173678/demon-summoner-litrpg-gacha-progression/"
    url_b = "https://www.royalroad.com/fiction/173678/demon-summoner-other-slug/"
    assert _stable_source_story_id(url_a) == "173678"
    assert _stable_source_story_id(url_b) == "173678"
    assert _stable_source_story_id(url_a) == _stable_source_story_id(url_b)


def test_find_source_story_id_duplicates_groups_rr_only():
    dedup = _load_dedup()
    now = datetime.now(timezone.utc)
    stories = [
        {
            "id": "a",
            "title": "Same",
            "source_code": "royalroad",
            "source_story_id": "111",
            "source_url": "https://www.royalroad.com/fiction/111/old/",
            "polished_chapters": 0,
            "translated_chapters": 0,
            "downloaded_chapters": 10,
            "total_chapter_rows": 10,
            "created_at": now,
            "is_active": True,
        },
        {
            "id": "b",
            "title": "Same",
            "source_code": "royalroad",
            "source_story_id": "111",
            "source_url": "https://www.royalroad.com/fiction/111/new/",
            "polished_chapters": 0,
            "translated_chapters": 0,
            "downloaded_chapters": 5,
            "total_chapter_rows": 5,
            "created_at": now,
            "is_active": True,
        },
        {
            "id": "c",
            "title": "TF collide risk",
            "source_code": "truyenfull_today",
            "source_story_id": "111",
            "source_url": "https://truyenfull.live/a/",
            "polished_chapters": 0,
            "translated_chapters": 0,
            "downloaded_chapters": 1,
            "total_chapter_rows": 1,
            "created_at": now,
            "is_active": True,
        },
        {
            "id": "d",
            "title": "TF collide risk 2",
            "source_code": "truyenfull_today",
            "source_story_id": "111",
            "source_url": "https://truyenfull.live/b/",
            "polished_chapters": 0,
            "translated_chapters": 0,
            "downloaded_chapters": 1,
            "total_chapter_rows": 1,
            "created_at": now,
            "is_active": True,
        },
    ]
    groups = dedup.find_source_story_id_duplicates(stories)
    assert len(groups) == 1
    assert {s["id"] for s in groups[0]} == {"a", "b"}
    winner = dedup.pick_winner(groups[0])
    assert winner["id"] == "a"
