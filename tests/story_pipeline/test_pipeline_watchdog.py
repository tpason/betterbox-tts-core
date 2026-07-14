"""Tests for pipeline_watchdog."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "story_pipeline"))

from pipeline_watchdog import _last_chunk_from_log  # noqa: E402


def test_last_chunk_from_log(tmp_path: Path):
    log = tmp_path / "worker.log"
    log.write_text(
        "line\n[CHUNK] chapter_0005_c011 risk=high\n[CHUNK] chapter_0005_c012 risk=high\n",
        encoding="utf-8",
    )
    chunk, age = _last_chunk_from_log(log)
    assert chunk == "chapter_0005_c012"
    assert age is not None
    assert age < 1.0
