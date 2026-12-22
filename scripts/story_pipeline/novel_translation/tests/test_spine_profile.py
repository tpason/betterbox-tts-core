"""Tests for Regressor spine / bulk skip profile (no Ollama)."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts" / "story_pipeline"))

from scripts.story_pipeline.novel_translation.pipeline import PipelineConfig, PipelineResult
from scripts.story_pipeline.novel_translation.spine_profile import (
    apply_spine_env_to_config,
    describe_profile,
    env_flag,
    spine_profile_enabled,
)
from scripts.story_pipeline.novel_translation_adapter import build_pipeline_config
from scripts.story_pipeline.pilot_soft_save import chapter_passes_pilot_save


def test_defaults_unchanged_without_env(monkeypatch):
    for k in (
        "NOVEL_SPINE_PROFILE",
        "NOVEL_SKIP_POLISH",
        "NOVEL_SKIP_FINAL_QA",
        "NOVEL_SKIP_LLM_QA",
        "NOVEL_TAR_MAX_ITER",
        "NOVEL_RESOLVER_RISKS",
    ):
        monkeypatch.delenv(k, raising=False)
    cfg = PipelineConfig()
    apply_spine_env_to_config(cfg)
    assert cfg.skip_polish is False
    assert cfg.skip_final_qa is False
    assert cfg.llm_qa_risks == {"high"}
    assert cfg.tar_max_iterations == 2
    assert cfg.resolver_risks == {"medium", "high"}
    assert spine_profile_enabled() is False


def test_spine_env_skips_redundant_passes(monkeypatch):
    monkeypatch.setenv("NOVEL_SPINE_PROFILE", "1")
    monkeypatch.setenv("NOVEL_SKIP_POLISH", "1")
    monkeypatch.setenv("NOVEL_SKIP_FINAL_QA", "1")
    monkeypatch.setenv("NOVEL_SKIP_LLM_QA", "1")
    monkeypatch.setenv("NOVEL_TAR_MAX_ITER", "1")
    monkeypatch.setenv("NOVEL_RESOLVER_RISKS", "high")
    cfg = PipelineConfig()
    apply_spine_env_to_config(cfg)
    assert cfg.skip_polish is True
    assert cfg.skip_final_qa is True
    assert cfg.llm_qa_risks == set()
    assert cfg.tar_max_iterations == 1
    assert cfg.resolver_risks == {"high"}
    assert spine_profile_enabled() is True
    assert "polish=skip" in describe_profile(cfg)
    assert "final_qa=skip" in describe_profile(cfg)


def test_skip_polish_does_not_disable_voice_rewrite_flag(monkeypatch):
    """Voice rewrite is env-gated separately; spine must not set skip_voice_rewrite."""
    monkeypatch.setenv("NOVEL_SKIP_POLISH", "1")
    monkeypatch.setenv("NOVEL_VOICE_REWRITE", "1")
    cfg = PipelineConfig()
    apply_spine_env_to_config(cfg)
    assert cfg.skip_polish is True
    assert cfg.skip_voice_rewrite is False


def test_build_pipeline_config_reads_spine_env(monkeypatch):
    monkeypatch.setenv("NOVEL_SKIP_POLISH", "1")
    monkeypatch.setenv("NOVEL_SKIP_FINAL_QA", "1")
    monkeypatch.setenv("NOVEL_SKIP_LLM_QA", "1")
    monkeypatch.setenv("NOVEL_TAR_MAX_ITER", "1")
    args = argparse.Namespace(
        vi_model="qwen3:14b",
        translate_model="qwen3:14b",
        timeout=600,
        num_ctx=8192,
        ollama_url="http://127.0.0.1:11434",
        novel_chunk_size=1800,
        novel_skip_final_qa=False,
        novel_skip_polish=False,
        chapter_repair_hints="",
        ctx_tracker=None,
    )
    cfg = build_pipeline_config(args, source_language="en")
    assert cfg.skip_polish is True
    assert cfg.skip_final_qa is True
    assert cfg.llm_qa_risks == set()
    assert cfg.tar_max_iterations == 1


def test_skip_final_qa_soft_save_still_blocked_by_large_en(monkeypatch):
    """Skipping FinalQA must not bypass deterministic blockers."""
    monkeypatch.setenv("REGRESSOR_PILOT_SOFT_SAVE", "1")
    # Keep chapter length ratio above EN floor (~0.55–0.70).
    text = ("Đây là bản Việt đủ dài để vượt ngưỡng soft-save. " * 30).strip()
    source = ("Source English paragraph for ratio. " * 20).strip()
    assert chapter_passes_pilot_save(
        text,
        source_text=source,
        source_language="en",
        final_quality_blocking=[],
        final_qa_verdict=None,  # skipped FinalQA
    )
    assert not chapter_passes_pilot_save(
        text,
        source_text=source,
        source_language="en",
        final_quality_blocking=["large_en_block:1"],
        final_qa_verdict=None,
    )
    result = PipelineResult(
        story_id="s",
        chapter_id="c",
        polished_text=text,
        final_quality_blocking=["large_en_block:1"],
        final_qa=None,
        source_text_for_quality=source,
        source_language="en",
    )
    assert result.save_eligible is False


def test_env_flag_helper(monkeypatch):
    monkeypatch.delenv("NOVEL_SKIP_POLISH", raising=False)
    assert env_flag("NOVEL_SKIP_POLISH", default=False) is False
    monkeypatch.setenv("NOVEL_SKIP_POLISH", "yes")
    assert env_flag("NOVEL_SKIP_POLISH") is True
