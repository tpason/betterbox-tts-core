"""Translator JSON retry tests — no Ollama."""
from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[4]
PKG = Path(__file__).resolve().parents[1]
for p in (str(PKG), str(ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)

from novel_translation.context import StoryContext
from novel_translation.segmenter import Chunk, Segment
from novel_translation.translator import run_translator


def _chunk() -> Chunk:
    return Chunk(
        chunk_id="c1",
        chapter_id="ch1",
        segments=[Segment(line_id="p1", text="Hello.", kind="narration")],
        risk="low",
    )


def test_run_translator_retries_on_json_error():
    ctx = StoryContext(story_id="s", slug="s", genre="western_fantasy")
    bad = MagicMock()
    bad.raise_for_status.return_value = None
    bad.json.return_value = {"message": {"content": "not json at all"}}

    good = MagicMock()
    good.raise_for_status.return_value = None
    good.json.return_value = {
        "message": {"content": '{"chunk_id":"c1","lines":[{"line_id":"p1","text_vi":"Xin chào."}]}'}
    }

    with patch("requests.post", side_effect=[bad, good]):
        with patch(
            "novel_translation.translator._extract_json",
            side_effect=[ValueError("Expecting ',' delimiter"), {"lines": [{"line_id": "p1", "text_vi": "Xin chào."}]}],
        ):
            out = run_translator(
                chunk=_chunk(),
                ctx=ctx,
                resolution={},
                ollama_url="http://127.0.0.1:11434",
                timeout=5,
            )

    assert "_translator_error" not in out
    assert out["lines"][0]["text_vi"] == "Xin chào."
    assert any(f.get("issue") == "json_retry_ok" for f in out.get("translator_flags", []))
