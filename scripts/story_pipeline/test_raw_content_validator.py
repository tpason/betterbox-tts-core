#!/usr/bin/env python3
"""Regression tests for raw_content_validator (P1-A, re-scoped).

Written BEFORE the validator implementation (TDD / GPT approval requirement:
"Create failing regression fixtures before applying fixes").

Maps to GPT acceptance criteria:
- CAPTCHA page (HTTP 200) must NOT be treated as valid content.
- A legitimate chapter containing the phrase "just a moment" must NOT be rejected.
- A short-but-valid chapter must NOT be classified INVALID (would stop crawler).
- Length alone and a single weak marker are LOW-confidence signals (never INVALID).
- Validation is pure/idempotent: running twice yields the same result, no side effects.

The crux (baseline verification finding): the 2,497 "suspicious" chapters are
legitimate long prose containing "just a moment"/"checking your" and MUST classify
VALID. Real Cloudflare interstitials are short with co-occurring boilerplate.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.story_pipeline.raw_content_validator import (  # noqa: E402
    INVALID,
    MODE_ENFORCE,
    MODE_OFF,
    MODE_SHADOW,
    SUSPICIOUS,
    VALID,
    decide_download_policy,
    looks_like_challenge_title,
    validate_raw_content,
)

# --- Fixtures -----------------------------------------------------------------

# Representative Cloudflare / Royal Road interstitial (short, co-occurring boilerplate).
RR_CHALLENGE = (
    "Just a moment...\n"
    "One moment — Royal Road is checking your connection before you continue.\n"
    "Enable JavaScript and cookies to continue\n"
    "Verify you are human by completing the action below.\n"
    "royalroad.com needs to review the security of your connection before proceeding.\n"
    "Performance & security by Cloudflare\n"
    "Ray ID: 8f2a1c9db0e3a7f1\n"
)

FANMTL_CHALLENGE = (
    "Attention Required! | Cloudflare\n"
    "Please enable cookies.\n"
    "Checking your browser before accessing fanmtl.com.\n"
    "This process is automatic. Your browser will redirect to your requested content shortly.\n"
    "Please allow up to 5 seconds...\n"
    "DDoS protection by Cloudflare\n"
    "Ray ID: 77aabbccddeeff00\n"
)

# Legit long chapter that happens to contain "just a moment" as dialogue.
LEGIT_DIALOGUE = (
    "Chapter 282 — Return to the Seat\n\n"
    "Sylas returned to the banquet hall without announcement. No one stopped him. "
    "The music continued, a slow waltz that seemed to mock the tension in his chest.\n\n"
    "\"Just a moment,\" she said, catching his sleeve. \"You cannot walk in there as if "
    "nothing happened.\"\n\n"
    "He paused, weighing her words. The candlelight caught the edge of her blade, and for "
    "the first time that evening he allowed himself to breathe. The hall stretched before "
    "them, a gauntlet of whispers and watching eyes, and he would cross it on his own terms.\n\n"
    + ("The night wore on, and the dancers turned beneath the chandeliers. " * 40)
)

# Legit chapter mentioning "checking your" in prose.
LEGIT_CHECKING = (
    "Chapter 40 – Orders to Fort Darrow\n\n"
    "By the time evening settled over Stonegate, the clang of steel had faded. "
    "\"I'll be checking your gear at dawn,\" the sergeant growled, \"so don't make me "
    "regret trusting you with a blade.\"\n\n"
    + ("The torches guttered along the rampart as the watch changed. " * 60)
)

# Short but valid prologue (no challenge markers) — must not be INVALID.
SHORT_VALID = "Mở đầu\n\nMưa rơi. Hắn đứng đó, lặng lẽ nhìn con phố vắng."

# Single strong-ish marker embedded in an otherwise long legit chapter.
STRONG_SINGLE_IN_LONG = (
    "Chapter 7: The Archive\n\n"
    "The librarian smiled thinly. \"Enable javascript and cookies to continue,\" she read "
    "aloud from the ancient terminal, frowning at the absurd phrasing of the old-world relic.\n\n"
    + ("Dust drifted through the long shafts of afternoon light between the stacks. " * 50)
)

EMPTY = "   \n  \t  \n"


# --- VALID: legit content must not be rejected ---------------------------------

def test_legit_dialogue_just_a_moment_is_valid():
    r = validate_raw_content(LEGIT_DIALOGUE, source_code="royalroad")
    assert r.status == VALID, r


def test_legit_checking_your_is_valid():
    r = validate_raw_content(LEGIT_CHECKING, source_code="royalroad")
    assert r.status == VALID, r


def test_short_valid_chapter_not_invalid():
    # Short legit prologue: length alone is a weak signal; must never be INVALID.
    r = validate_raw_content(SHORT_VALID, source_code="truyenfull_today", min_chars=80)
    assert r.status != INVALID, r


# --- INVALID: real challenge pages ---------------------------------------------

def test_rr_cloudflare_challenge_is_invalid():
    r = validate_raw_content(RR_CHALLENGE, source_code="royalroad")
    assert r.status == INVALID, r


def test_fanmtl_challenge_is_invalid():
    r = validate_raw_content(FANMTL_CHALLENGE, source_code="fanmtl")
    assert r.status == INVALID, r


def test_empty_is_not_valid():
    r = validate_raw_content(EMPTY, source_code="royalroad")
    assert r.status in (INVALID, SUSPICIOUS), r


# --- SUSPICIOUS: weak/ambiguous signals, never auto-reject ----------------------

def test_single_strong_marker_in_long_prose_is_not_invalid():
    # One boilerplate-like phrase quoted inside a long legit chapter -> review, not reject.
    r = validate_raw_content(STRONG_SINGLE_IN_LONG, source_code="royalroad")
    assert r.status != INVALID, r


# --- The 2,497 baseline must classify VALID (0 false-reject) --------------------

def test_baseline_longform_with_markers_all_valid():
    # Simulates the real DB finding: long prose containing the weak markers.
    samples = [LEGIT_DIALOGUE, LEGIT_CHECKING]
    for s in samples:
        assert validate_raw_content(s).status == VALID


# --- Purity / idempotency ------------------------------------------------------

def test_idempotent_no_side_effects():
    a = validate_raw_content(RR_CHALLENGE, source_code="royalroad")
    b = validate_raw_content(RR_CHALLENGE, source_code="royalroad")
    assert a.status == b.status and a.reason == b.reason


# --- Download policy (enforcement gate) ----------------------------------------

def test_policy_off_is_noop():
    p = decide_download_policy(
        raw_text_content=RR_CHALLENGE, is_downloaded=True, source_code="royalroad", mode=MODE_OFF
    )
    assert p.raw_text_content == RR_CHALLENGE and p.is_downloaded is True and p.enforced is False


def test_policy_shadow_does_not_change_write():
    p = decide_download_policy(
        raw_text_content=RR_CHALLENGE, is_downloaded=True, source_code="royalroad", mode=MODE_SHADOW
    )
    assert p.is_downloaded is True and p.raw_text_content == RR_CHALLENGE
    assert p.enforced is False and p.status == INVALID and p.log_line


def test_policy_enforce_blocks_invalid_and_preserves_last_good():
    # Canary includes royalroad -> INVALID is blocked: raw dropped (COALESCE keeps old),
    # is_downloaded forced False.
    p = decide_download_policy(
        raw_text_content=RR_CHALLENGE,
        is_downloaded=True,
        source_code="royalroad",
        mode=MODE_ENFORCE,
        canary_sources="royalroad",
    )
    assert p.enforced is True and p.status == INVALID
    assert p.raw_text_content is None and p.is_downloaded is False


def test_policy_enforce_canary_excludes_other_sources():
    # Canary is royalroad only -> a different source is NOT blocked (shadow-logged).
    p = decide_download_policy(
        raw_text_content=RR_CHALLENGE,
        is_downloaded=True,
        source_code="docln",
        mode=MODE_ENFORCE,
        canary_sources="royalroad",
    )
    assert p.enforced is False and p.is_downloaded is True


def test_policy_enforce_keeps_valid_content():
    p = decide_download_policy(
        raw_text_content=LEGIT_DIALOGUE,
        is_downloaded=True,
        source_code="royalroad",
        mode=MODE_ENFORCE,
        canary_sources="royalroad",
    )
    assert p.enforced is False and p.status == VALID and p.is_downloaded is True


def test_policy_noop_when_no_new_download():
    # A metadata-only upsert (no raw / not downloaded) is never touched.
    p = decide_download_policy(
        raw_text_content=None, is_downloaded=False, source_code="royalroad", mode=MODE_ENFORCE
    )
    assert p.enforced is False and p.raw_text_content is None


# --- Challenge-title detection (discovery admission) ---------------------------

def test_challenge_titles_flagged():
    for t in [
        "One moment — Royal Road is checking your connection",
        "Just a moment...",
        "Attention Required! | Cloudflare",
        "Checking your browser before accessing royalroad.com",
    ]:
        assert looks_like_challenge_title(t) is True, t


def test_legit_titles_not_flagged():
    # Short / CJK / incidental-word titles must NOT be flagged (GPT: don't reject on
    # length or a single ambiguous word).
    for t in [
        "斗破苍穹",
        "Just a Moment, My Lord",
        "The Beast Tide",
        "Vĩnh Thoái Hiệp Sĩ",
        "A",
        "Return to the Seat",
        "",
    ]:
        assert looks_like_challenge_title(t) is False, t


if __name__ == "__main__":
    import pytest

    raise SystemExit(pytest.main([__file__, "-q"]))
