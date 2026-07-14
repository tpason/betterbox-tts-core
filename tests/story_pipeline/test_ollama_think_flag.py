"""qwen3.5 needs Ollama think:false — /no_think alone is not enough."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "story_pipeline"))

from ollama_context import with_think  # noqa: E402


def test_with_think_sets_false() -> None:
    payload = with_think({"model": "qwen3.5:9b", "messages": []}, False)
    assert payload["think"] is False
    assert payload["model"] == "qwen3.5:9b"


def test_with_think_sets_true() -> None:
    payload = with_think({"model": "qwen3.5:9b"}, True)
    assert payload["think"] is True
