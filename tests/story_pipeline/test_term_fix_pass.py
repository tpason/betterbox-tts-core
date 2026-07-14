"""Tests for term-fix pass (Codex: worker log signature)."""
from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = ROOT / "scripts" / "story_pipeline"
for p in (str(ROOT), str(SCRIPT_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from term_fix_pass import (  # noqa: E402
    call_term_fix_ollama,
    collect_term_fix_issues,
    is_term_fixable_issue,
    issues_need_term_fix,
)


def test_is_term_fixable_issue() -> None:
    assert is_term_fixable_issue("term/name drift: `Phép Thuật` (nên là Ma Thuật)")
    assert is_term_fixable_issue("untranslated_slang:MC")
    assert is_term_fixable_issue("register drift: `Ông/Bà + tên` với nhân vật trẻ")
    assert not is_term_fixable_issue("structure_drift:paragraphs:64/218")


def test_collect_term_fix_issues_detects_young_ong_ba(monkeypatch) -> None:
    mem = MagicMock()
    monkeypatch.setattr(
        "term_fix_pass.find_story_memory_quality_issues",
        lambda *_a, **_k: [],
    )
    monkeypatch.setattr(
        "check_translation_quality.run_full_quality_check",
        lambda *_a, **_k: ([], []),
    )
    issues = collect_term_fix_issues(
        "Tôi lạy Ông Kim rồi xin lỗi Bà Kim Yeon.",
        story_memory=mem,
        genre="korean_cultivation",
    )
    assert issues_need_term_fix(issues)
    assert any("Ông/Bà" in i or "register drift" in i for i in issues)


def test_deterministic_honorific_replacements() -> None:
    from story_memory import apply_seed_glossary_replacements, apply_story_memory_replacements, load_story_memory

    mem = apply_seed_glossary_replacements(load_story_memory(), "korean_cultivation")
    sample = "Tôi lạy Ông Kim. Bà Kim nhìn tôi. Vương Hải Long cười. Tiến sĩ Kim nói."
    fixed = apply_story_memory_replacements(sample, mem)
    assert "Ông Kim" not in fixed
    assert "Bà Kim" not in fixed
    assert "Vương Hải Long" not in fixed
    assert "Tiến sĩ Kim" not in fixed
    assert "Giám đốc Kim" in fixed
    assert "Kim Yeon" in fixed or "Giám đốc Kim" in fixed
    assert "Vua Hải Long" in fixed


def test_run_term_fix_deterministic_only(monkeypatch) -> None:
    import argparse

    from term_fix_pass import run_term_fix_pass

    called = {"llm": False}

    def _boom(*_a, **_k):
        called["llm"] = True
        raise AssertionError("LLM should not run")

    monkeypatch.setattr("term_fix_pass.call_term_fix_ollama", _boom)
    args = argparse.Namespace(
        story_memory_dir="",
        deterministic_only=True,
        ollama_url="http://127.0.0.1:11434",
        num_ctx=8192,
        timeout=10,
        retries=1,
        keep_alive="1m",
        vi_model="qwen3:14b",
        min_output_ratio=0.7,
        term_fix_max_chars=3200,
        term_fix_story_memory_max_chars=800,
    )
    out = run_term_fix_pass(
        "Ông Seo Eun-hyun nhìn Ông Kim.",
        args,
        genre="korean_cultivation",
        log=lambda *_: None,
    )
    assert not called["llm"]
    assert "Ông Seo" not in out
    assert "Ông Kim" not in out


def test_collect_term_fix_issues_includes_quality_warnings(monkeypatch) -> None:
    mem = MagicMock()
    monkeypatch.setattr(
        "term_fix_pass.find_story_memory_quality_issues",
        lambda *_a, **_k: [],
    )
    monkeypatch.setattr(
        "check_translation_quality.run_full_quality_check",
        lambda *_a, **_k: ([], ["term/name drift: `Phép Thuật` (nên là Ma Thuật)"]),
    )
    issues = collect_term_fix_issues(
        "Anh ta dùng Phép Thuật.",
        story_memory=mem,
        genre="western_fantasy",
    )
    assert issues_need_term_fix(issues)
    assert any("Phép Thuật" in i for i in issues)


def test_call_term_fix_ollama_worker_style_logger(monkeypatch) -> None:
    """polish_worker.log accepts only (message: str) — no flush= kwarg."""
    logs: list[str] = []

    def worker_log(message: str) -> None:
        logs.append(message)

    fake_response = MagicMock()
    fake_response.status_code = 200
    fake_response.json.return_value = {
        "message": {"content": "Anh ta đi vào phòng."},
        "prompt_eval_count": 512,
    }
    monkeypatch.setattr("term_fix_pass.requests.post", lambda *a, **k: fake_response)

    messages = [{"role": "user", "content": "Hắn đi vào phòng."}]
    out = call_term_fix_ollama(
        base_url="http://127.0.0.1:11434",
        model="qwen3:14b",
        messages=messages,
        num_ctx=8192,
        timeout=10,
        retries=1,
        keep_alive="1m",
        label="test-chunk",
        log=worker_log,
    )
    assert "phòng" in out
    assert any("[TERM_FIX]" in line for line in logs)
