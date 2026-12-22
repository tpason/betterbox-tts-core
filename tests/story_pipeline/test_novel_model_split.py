"""Tests for novel pipeline translate vs polish model split."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "story_pipeline"))

from novel_translation.pipeline import PipelineConfig, _model_for_polish, _model_for_translate  # noqa: E402
from novel_translation_adapter import build_pipeline_config  # noqa: E402


def test_pipeline_config_split_models() -> None:
    cfg = PipelineConfig(model="qwen3:14b", translate_model="qwen3:14b", polish_model="qwen3.5:9b")
    assert cfg.uses_split_models
    assert _model_for_translate(cfg) == "qwen3:14b"
    assert _model_for_polish(cfg) == "qwen3.5:9b"


def test_model_wants_think_false() -> None:
    from ollama_context import model_wants_think_false

    assert model_wants_think_false("qwen3.5:9b")
    assert not model_wants_think_false("qwen3:14b")


def test_pipeline_config_defaults_polish_from_model() -> None:
    cfg = PipelineConfig(model="qwen3:14b")
    assert not cfg.uses_split_models
    assert _model_for_translate(cfg) == "qwen3:14b"
    assert _model_for_polish(cfg) == "qwen3:14b"


def test_build_pipeline_config_from_worker_args() -> None:
    args = argparse.Namespace(
        ollama_url="http://127.0.0.1:11434",
        translate_model="qwen3:14b",
        vi_model="qwen3.5:9b",
        timeout=300,
        num_ctx=16384,
        novel_chunk_size=1800,
        novel_skip_final_qa=False,
        novel_skip_polish=False,
        chapter_repair_hints="",
        ctx_tracker=None,
    )
    cfg = build_pipeline_config(args, source_language="en")
    assert cfg.translate_model == "qwen3:14b"
    assert cfg.polish_model == "qwen3.5:9b"
    assert cfg.uses_split_models
