#!/usr/bin/env python3
"""Regression tests for the per-source access policy table."""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from scripts.story_pipeline import source_access_policy as policy
from scripts.story_pipeline.source_access_policy import AccessStatus


def test_royalroad_blocked_everywhere():
    p = policy.get_policy("royalroad")
    assert p.discovery == AccessStatus.BLOCKED
    assert p.catalog_inspection == AccessStatus.BLOCKED
    assert p.chapter_download == AccessStatus.BLOCKED
    assert policy.catalog_inspection_allowed("royalroad") is False
    assert policy.chapter_download_allowed("royalroad") is False


def test_docln_catalog_available_chapter_manual():
    p = policy.get_policy("docln")
    assert p.catalog_inspection == AccessStatus.AVAILABLE
    assert p.chapter_download == AccessStatus.MANUAL_ONLY
    assert policy.catalog_inspection_allowed("docln") is True
    assert policy.chapter_download_allowed("docln") is False  # MANUAL_ONLY != AVAILABLE


def test_truyenfull_catalog_available_chapter_unverified():
    p = policy.get_policy("truyenfull_today")
    assert p.catalog_inspection == AccessStatus.AVAILABLE
    assert p.chapter_download == AccessStatus.UNVERIFIED
    assert policy.catalog_inspection_allowed("truyenfull_today") is True
    assert policy.chapter_download_allowed("truyenfull_today") is False


def test_unknown_source_defaults_unverified():
    p = policy.get_policy("some_new_source")
    assert p.discovery == AccessStatus.UNVERIFIED
    assert p.catalog_inspection == AccessStatus.UNVERIFIED
    assert policy.catalog_inspection_allowed("some_new_source") is False


def test_blocked_status_codes():
    assert policy.is_blocked_status_code(403) is True
    assert policy.is_blocked_status_code(401) is True
    assert policy.is_blocked_status_code(451) is True
    # Throttling / transient must NOT flip a source to BLOCKED.
    assert policy.is_blocked_status_code(429) is False
    assert policy.is_blocked_status_code(503) is False
    assert policy.is_blocked_status_code(200) is False
    assert policy.is_blocked_status_code(None) is False


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    for fn in fns:
        fn(); print(f"PASS {fn.__name__}")
    print(f"\nALL {len(fns)} PASS")
