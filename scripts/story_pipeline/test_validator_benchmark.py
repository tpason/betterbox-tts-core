#!/usr/bin/env python3
"""Labeled ground-truth benchmark for the raw-content validator (GPT P1-A.1 #1).

These fixtures are MANUALLY AUTHORED ground truth (not unlabeled validator output), so
they can prove false-positive / false-negative behaviour rather than assume it. Each
entry: (label, text). Labels:
  challenge   — real interstitial/bot-check page  → expected INVALID
  legit_*     — genuine chapter content            → expected NOT INVALID (ideally VALID)
  short_valid — legitimate short chapter           → expected NOT INVALID

The validator is CHALLENGE-focused by design. Generic error/login/paywall/truncated
pages are NOT its target; the benchmark MEASURES and prints that coverage as a known
gap rather than asserting on it (documented limitation, candidate for a later milestone).
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.story_pipeline.raw_content_validator import (  # noqa: E402
    INVALID,
    validate_raw_content,
)

_PROSE = "The lanterns swayed over the quiet street as the watch changed. "

LABELED: list[tuple[str, str]] = [
    # --- challenge / bot-check pages (expected INVALID) ---
    ("challenge", "Just a moment...\nEnable JavaScript and cookies to continue\nVerify you are "
                  "human by completing the action below.\nPerformance & security by Cloudflare\n"
                  "Ray ID: 8f2a1c9db0e3a7f1\n"),
    ("challenge", "Attention Required! | Cloudflare\nPlease enable cookies.\nChecking your browser "
                  "before accessing the site.\nDDoS protection by Cloudflare\nRay ID: 77aabbcc0011\n"),
    ("challenge", "One moment — the site is checking your connection before you continue.\n"
                  "Enable JavaScript and cookies to continue\nray id: 1234abcd5678\n"),
    ("challenge", "Verifying you are human. This may take a few seconds.\nyour browser will redirect "
                  "to your requested content shortly.\nPerformance & security by Cloudflare\n"),
    # --- legitimate content containing CAPTCHA-like phrases (expected NOT INVALID) ---
    ("legit_marker", "\"Just a moment,\" she said, catching his sleeve. " + _PROSE * 40),
    ("legit_marker", "\"I'll be checking your gear at dawn,\" the sergeant growled. " + _PROSE * 50),
    ("legit_marker", "The relic's screen blinked: 'enable javascript'. He frowned at the "
                     "old-world nonsense and moved on. " + _PROSE * 45),
    # --- normal chapters (expected VALID) ---
    ("legit_normal", "Chapter 12 — The Siege\n\n" + _PROSE * 120),
    ("legit_normal", "Chương 5: Trở về\n\nMưa rơi suốt đêm. " + ("Hắn bước đi trong im lặng. " * 90)),
    # --- short but valid (expected NOT INVALID) ---
    ("short_valid", "Mở đầu\n\nMưa rơi. Hắn đứng đó, lặng lẽ."),
    ("short_valid", "Prologue\n\nThe end began quietly."),
    # --- non-target invalid pages (MEASURED, not asserted) ---
    ("other_invalid_errorpage", "404 Not Found\nThe requested URL was not found on this server."),
    ("other_invalid_login", "Sign in to continue\nEmail\nPassword\nForgot your password?"),
    ("other_invalid_paywall", "This chapter is for premium members only. Subscribe to unlock."),
    ("other_invalid_truncated", "Chapter 3\n\nThe"),
]


def _classify_all():
    return [(label, text, validate_raw_content(text).status) for label, text in LABELED]


def test_all_challenge_pages_are_invalid():
    for label, text, status in _classify_all():
        if label == "challenge":
            assert status == INVALID, f"false-negative on challenge: {text[:60]!r} -> {status}"


def test_no_legit_content_is_invalid():
    for label, text, status in _classify_all():
        if label.startswith("legit") or label == "short_valid":
            assert status != INVALID, f"false-positive on {label}: {text[:60]!r} -> {status}"


def test_report_confusion_matrix(capsys):
    rows = _classify_all()
    print("\n=== validator benchmark (label -> status) ===")
    for label, text, status in rows:
        print(f"  {label:26s} {status:10s} | {text[:48]!r}")
    # Targeted metrics
    chal = [r for r in rows if r[0] == "challenge"]
    legit = [r for r in rows if r[0].startswith("legit") or r[0] == "short_valid"]
    other = [r for r in rows if r[0].startswith("other_invalid")]
    fn = sum(1 for _, _, s in chal if s != INVALID)
    fp = sum(1 for _, _, s in legit if s == INVALID)
    other_caught = sum(1 for _, _, s in other if s == INVALID)
    print(f"challenge false-negatives: {fn}/{len(chal)}")
    print(f"legit false-positives:     {fp}/{len(legit)}")
    print(f"non-target invalid caught: {other_caught}/{len(other)} (coverage gap, not a target)")
    assert fn == 0 and fp == 0


if __name__ == "__main__":
    import pytest

    raise SystemExit(pytest.main([__file__, "-q", "-s"]))
