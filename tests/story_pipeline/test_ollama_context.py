"""Tests for Ollama context budget helpers."""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = ROOT / "scripts" / "story_pipeline"
for p in (str(ROOT), str(SCRIPT_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from ollama_context import (  # noqa: E402
    OllamaContextMetrics,
    pre_call_over_budget,
    resolve_num_ctx,
    should_retry_compact_context,
    warn_pre_call_budget,
)


def test_resolve_num_ctx_cli_default(monkeypatch) -> None:
    monkeypatch.delenv("OLLAMA_CONTEXT_LENGTH", raising=False)
    assert resolve_num_ctx(8192, default=16384) == 8192
    assert resolve_num_ctx(0, default=16384) == 16384


def test_resolve_num_ctx_env_raises_floor(monkeypatch) -> None:
    monkeypatch.setenv("OLLAMA_CONTEXT_LENGTH", "32768")
    assert resolve_num_ctx(8192) == 32768
    assert resolve_num_ctx(65536) == 65536


def test_pre_call_over_budget() -> None:
    messages = [{"role": "system", "content": "x" * 30000}]
    assert pre_call_over_budget(messages, num_ctx=8192)
    assert not pre_call_over_budget(messages, num_ctx=65536)


def test_should_retry_compact_context() -> None:
    m = OllamaContextMetrics(prompt_eval_count=7000, num_ctx=8192, estimated_chars=1000)
    assert should_retry_compact_context(m)
    m_ok = OllamaContextMetrics(prompt_eval_count=4000, num_ctx=8192, estimated_chars=1000)
    assert not should_retry_compact_context(m_ok)


def test_warn_pre_call_budget_logs(capsys) -> None:
    messages = [{"role": "user", "content": "a" * 25000}]
    warn_pre_call_budget(messages, 8192, "test-chunk")
    out = capsys.readouterr().out
    assert "[CTX_WARN]" in out


def test_context_tracker_to_payload() -> None:
    from ollama_context import OllamaContextTracker, OllamaContextMetrics

    tracker = OllamaContextTracker(num_ctx=16384)
    tracker.record(OllamaContextMetrics(prompt_eval_count=6000, num_ctx=16384, estimated_chars=1000))
    tracker.record_compact()
    payload = tracker.to_payload()
    assert payload["prompt_eval_max"] == 6000
    assert payload["ctx_pct_max"] == 36
    assert payload["compact_retries"] == 1
    assert payload["ollama_calls"] == 1


def test_cap_repair_hints() -> None:
    from ollama_context import cap_repair_hints

    long = "\n".join(f"- hint line {i} " + "x" * 80 for i in range(20))
    capped = cap_repair_hints(long, max_chars=400)
    assert len(capped) <= 450
    assert "omitted" in capped or len(capped) <= 400


def test_scale_novel_num_ctx() -> None:
    from ollama_context import scale_novel_num_ctx

    layers = scale_novel_num_ctx(16384)
    assert layers["translator"] == 16384
    assert layers["resolver"] == 8192
    small = scale_novel_num_ctx(8192)
    assert small["translator"] == 8192
    assert small["qa"] == 8192
