"""Tests for refresh_story_analytics helpers."""

from __future__ import annotations

from datetime import date, timedelta

from scripts.story_pipeline.refresh_story_analytics import period_start


def test_period_start_includes_today():
    start = period_start(7)
    assert start == date.today() - timedelta(days=6)


def test_period_start_minimum_one_day():
    start = period_start(1)
    assert start == date.today()
