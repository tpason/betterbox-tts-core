#!/usr/bin/env python3
"""Classify the outcome of a single chapter fetch (P1-B miss handling).

Pure / side-effect free. Separates CHAPTER-level failures (skip this chapter, keep
going) from HOST-level failures (stop this story's run so we don't storm a blocked or
rate-limited host). A valid-but-short chapter is NOT a miss and never ends a story.

IMPORTANT (enforcement boundary): this classifier does NOT run the raw-content validator
and does NOT reject "challenge" bodies. Challenge/INVALID raw rejection stays entirely
behind the env-gated hook in repository.upsert_chapter (CRAWL_RAW_VALIDATION). So with
validation OFF/SHADOW the crawl loop's behaviour is unchanged except for miss handling —
the classifier never enforces validation through a side path.

Outcomes:
  STORE        — content present → store it.
  SHORT_VALID  — non-empty, short, no fetch error → store (legit prologue/note).
  LOCKED       — gated/locked chapter → record locked, continue.
  TRANSIENT    — timeout / 5xx / empty / unknown error → skip now, retry later, continue.
  PARSER_ERROR — parse failure for THIS chapter → skip, continue.
  NOT_FOUND    — 404 / permanent-missing for THIS chapter → skip, continue.
  HOST_ERROR   — host-level block (403/503 interstitial, DNS) or 429 rate-limit → STOP run.

Reuses the existing crawl-failure classifier for transient/permanent error text.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from story_db.story_pipeline_db.repository import classify_crawl_failure  # noqa: E402

STORE = "store"
SHORT_VALID = "short_valid"
LOCKED = "locked"
TRANSIENT = "transient"
PARSER_ERROR = "parser_error"
NOT_FOUND = "not_found"
HOST_ERROR = "host_error"

# Chapter-level outcomes that mean "skip this chapter but keep processing the rest".
SKIP_CONTINUE = frozenset({TRANSIENT, PARSER_ERROR, NOT_FOUND})
# Outcomes that store content.
STORE_OUTCOMES = frozenset({STORE, SHORT_VALID})

_RATE_LIMIT_MARKERS = ("429", "too many requests")
_NOT_FOUND_MARKERS = (" 404", "404 ", "404:", "not found for url", "404 client error")
_PARSER_MARKERS = (
    "cannot find",
    "no chapter content",
    "not a story page",
    "resolves to search",
    "failed to parse",
    "unable to parse",
)


def classify_chapter_outcome(
    *,
    content: str | None,
    error: BaseException | str | None = None,
    min_chars: int = 80,
    source_code: str = "",  # accepted for call-site compatibility; not used
    host_unavailable: bool = False,
    looks_locked: bool = False,
) -> str:
    """Classify one chapter fetch. `host_unavailable` is the caller's host-level verdict
    (e.g. is_source_unavailable_error(exc)); `looks_locked` flags a gated chapter."""
    if error is not None:
        low = str(error).lower()
        if host_unavailable:
            return HOST_ERROR
        if any(m in low for m in _RATE_LIMIT_MARKERS):
            # Rate-limited: back off the whole host (cooldown) instead of hammering it.
            return HOST_ERROR
        if any(m in low for m in _NOT_FOUND_MARKERS):
            return NOT_FOUND
        if any(m in low for m in _PARSER_MARKERS):
            return PARSER_ERROR
        cls = classify_crawl_failure(str(error))
        if cls == "transient":
            return TRANSIENT
        if cls == "permanent":
            return NOT_FOUND
        return TRANSIENT  # unknown error → retry later, never stop the story

    if looks_locked:
        return LOCKED
    if not content or not content.strip():
        return TRANSIENT  # empty body, no exception → retryable, not end-of-story
    if len(content.strip()) < min_chars:
        return SHORT_VALID
    return STORE
