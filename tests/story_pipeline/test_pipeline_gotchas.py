"""Tests for pipeline_gotchas (Hermes-lite memory)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = ROOT / "scripts" / "story_pipeline"
for p in (str(ROOT), str(SCRIPT_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from pipeline_gotchas import (  # noqa: E402
    append_gotcha,
    build_gotchas_prompt_block,
    consolidate_hints,
    maybe_record_pipeline_gotchas,
    record_blocking_issue,
    search_gotchas,
)


@pytest.fixture()
def gotcha_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    gotchas = tmp_path / "pipeline_gotchas.md"
    gotchas.write_text(
        "# Pipeline Gotchas\n\n"
        "## [test] Sample pronoun rule\n"
        "Added: 2026-01-01 | Source: test | Hits: 0\n\n"
        "Office scene pronoun matrix for Jeon and Seo.\n",
        encoding="utf-8",
    )
    counts = tmp_path / ".pipeline_gotcha_counts.json"
    monkeypatch.setattr("pipeline_gotchas.GOTCHAS_PATH", gotchas)
    monkeypatch.setattr("pipeline_gotchas.COUNTS_PATH", counts)
    return gotchas, counts


def test_search_finds_keyword(gotcha_env):
    hits = search_gotchas("pronoun office")
    assert len(hits) == 1
    assert "pronoun" in hits[0]["body"].lower()


def test_append_skips_duplicate(gotcha_env):
    gotchas_path, _ = gotcha_env
    assert append_gotcha(title="Sample pronoun rule", content="x", tags="test") is False
    assert append_gotcha(title="New unique rule", content="Guidance: do Y.", tags="qa") is True
    text = gotchas_path.read_text(encoding="utf-8")
    assert "New unique rule" in text


def test_record_promotes_at_threshold(gotcha_env):
    gotchas_path, counts_path = gotcha_env
    issue = "term drift: `Foo` → Bar"
    for _ in range(2):
        assert record_blocking_issue(issue, source="test", threshold=3) is False
    assert record_blocking_issue(issue, source="test", threshold=3) is True
    assert "term drift" in gotchas_path.read_text(encoding="utf-8").lower()
    data = json.loads(counts_path.read_text(encoding="utf-8"))
    assert data["patterns"]


def test_consolidate_hints_min_count(gotcha_env):
    record_blocking_issue("a", source="t", threshold=99)
    record_blocking_issue("a", source="t", threshold=99)
    record_blocking_issue("b", source="t", threshold=99)
    hints = consolidate_hints(min_count=2)
    assert any(h["issue"] == "a" and h["count"] == 2 for h in hints)


def test_maybe_record_respects_disable(gotcha_env, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("PIPELINE_GOTCHAS_RECORD", "0")
    monkeypatch.setattr("pipeline_gotchas._RECORD_ENABLED", False)
    assert maybe_record_pipeline_gotchas(["issue x"], source="test") == 0


def test_maybe_record_never_raises(gotcha_env, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr("pipeline_gotchas.record_blocking_issues", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    assert maybe_record_pipeline_gotchas(["issue y"], source="test", log_fn=lambda m: None) == 0


def test_build_gotchas_prompt_block(gotcha_env):
    text = gotcha_env[0].read_text(encoding="utf-8")
    text += (
        "\n---\n\n## [polish,pipeline] Never pass genre flag\n"
        "Added: 2026-07-07 | Source: seed | Hits: 0\n\n"
        "Context: normal runs.\n"
        "Guidance: Do not pass --genre unless debugging.\n"
    )
    gotcha_env[0].write_text(text, encoding="utf-8")
    block = build_gotchas_prompt_block(genre="western_fantasy")
    assert "PIPELINE GOTCHAS" in block
    assert "--genre" in block


def test_build_gotchas_prompt_disabled(gotcha_env, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr("pipeline_gotchas._APPLY_ENABLED", False)
    assert build_gotchas_prompt_block() == ""
