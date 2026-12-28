#!/usr/bin/env python3
"""Regression tests for honest-UA config and blocked-response handling.

No network: the catalog parser and the status probe are monkeypatched.
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from scripts.story_pipeline import crawl_utils
from scripts.story_pipeline import catalog_inspection as ci


# --- honest-UA configuration -------------------------------------------------

def test_inspection_ua_is_declared_bot_not_browser():
    ua = crawl_utils.INSPECTION_USER_AGENT
    assert "BetterBox-TTS" in ua              # honestly names the client
    assert "compatible" in ua                 # declared-bot convention
    assert "Chrome/" not in ua                # does not impersonate Chrome
    # Must differ from the production browser-spoofing UA.
    assert ua != crawl_utils.DEFAULT_HEADERS["User-Agent"]


def test_inspection_session_uses_honest_ua():
    sess = crawl_utils.make_inspection_session()
    try:
        assert sess.headers["User-Agent"] == crawl_utils.INSPECTION_USER_AGENT
        assert "Chrome/" not in sess.headers["User-Agent"]
    finally:
        sess.close()
    # Production session is unchanged (still the browser UA).
    prod = crawl_utils.make_session()
    try:
        assert prod.headers["User-Agent"] == crawl_utils.DEFAULT_HEADERS["User-Agent"]
    finally:
        prod.close()


# --- policy short-circuit (no network) --------------------------------------

def test_blocked_source_skipped_by_policy(monkeypatch=None):
    called = {"fetched": False}

    def _boom(*a, **k):
        called["fetched"] = True
        raise AssertionError("must not fetch a policy-blocked source")

    orig = ci._parse_catalog
    ci._parse_catalog = _boom
    try:
        r = ci.inspect("royalroad", "https://www.royalroad.com/fiction/1/x", {1, 2, 3})
    finally:
        ci._parse_catalog = orig
    assert r.status == "SKIPPED_POLICY"
    assert called["fetched"] is False
    assert r.db_have == 3


# --- blocked-response handling (honest 403 -> BLOCKED, no browser retry) -----

def _patch(parse_fn, probe_fn):
    orig_parse, orig_probe = ci._parse_catalog, ci._probe_status
    ci._parse_catalog, ci._probe_status = parse_fn, probe_fn
    return (orig_parse, orig_probe)


def _restore(saved):
    ci._parse_catalog, ci._probe_status = saved


def test_honest_403_returns_blocked():
    def parse_raises(*a, **k):
        raise RuntimeError("Cannot fetch URL after 1 attempts")

    saved = _patch(parse_raises, lambda url, session, timeout=20: 403)
    try:
        r = ci.inspect("docln", "https://docln.net/truyen/26619-x", {1, 2})
    finally:
        _restore(saved)
    assert r.status == "BLOCKED"
    assert r.http_status == 403


def test_transient_failure_is_fetch_error_not_blocked():
    def parse_raises(*a, **k):
        raise RuntimeError("timeout")

    saved = _patch(parse_raises, lambda url, session, timeout=20: 503)
    try:
        r = ci.inspect("docln", "https://docln.net/truyen/26619-x", {1})
    finally:
        _restore(saved)
    assert r.status == "FETCH_ERROR"
    assert r.http_status == 503


# --- inspected path: verified gap vs DB (no network) ------------------------

def test_inspected_computes_new_chapters_vs_db():
    catalog = {
        "title": "Demo",
        "chapters": [{"number": i, "source_chapter_id": f"c{i}"} for i in range(1, 11)],
    }
    saved = _patch(lambda *a, **k: catalog, lambda *a, **k: 200)
    try:
        # DB has chapters 1..7 -> catalog 1..10 -> 3 new (8,9,10).
        r = ci.inspect("docln", "https://docln.net/truyen/1-x", set(range(1, 8)))
    finally:
        _restore(saved)
    assert r.status == "INSPECTED"
    assert r.catalog_chapter_count == 10
    assert r.catalog_max_number == 10
    assert r.db_have == 7
    assert r.new_chapters == 3
    assert r.new_chapter_ids == ["c8", "c9", "c10"]


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    for fn in fns:
        fn(); print(f"PASS {fn.__name__}")
    print(f"\nALL {len(fns)} PASS")
