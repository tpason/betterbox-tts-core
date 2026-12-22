"""Named pipeline profiles (fast fleet / sbp ship) — no Ollama."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts" / "story_pipeline"))

from novel_translation.pipeline import PipelineConfig
from novel_translation.spine_profile import (
    DEFAULT_FLEET_PROFILE,
    SHIP_PROFILE,
    apply_named_profile_env,
    apply_spine_env_to_config,
    named_profile_env,
    normalize_profile_name,
)


def test_normalize_aliases():
    assert normalize_profile_name("") == DEFAULT_FLEET_PROFILE
    assert normalize_profile_name("ship") == "sbp"
    assert normalize_profile_name("E1") == "fast"
    assert SHIP_PROFILE == "sbp"


def test_fast_env_skips_polish_keeps_tar_det(monkeypatch):
    for k in named_profile_env("fast"):
        monkeypatch.delenv(k, raising=False)
    apply_named_profile_env("fast", clear_first=True)
    cfg = PipelineConfig()
    apply_spine_env_to_config(cfg)
    assert cfg.skip_polish is True
    assert cfg.skip_final_qa is True
    assert cfg.llm_qa_risks == set()
    # Det TAR stays on; only LLM iter capped
    assert cfg.skip_tar_revise is False
    assert cfg.tar_max_iterations == 1
    assert cfg.resolver_risks == {"medium", "high"}


def test_sbp_keeps_polish_and_tar(monkeypatch):
    apply_named_profile_env("sbp", clear_first=True)
    cfg = PipelineConfig()
    apply_spine_env_to_config(cfg)
    assert cfg.skip_polish is False
    assert cfg.skip_tar_revise is False
    assert cfg.tar_max_iterations == 1


def test_voidwalker_post_dict_loads():
    from novel_translation.conditional_post_dict import load_post_dict_rules

    rules = load_post_dict_rules("a83931af-5b51-42bb-a2d0-08d64898898c")
    assert rules
    finds = {r.find for r in rules}
    assert "ngươi" in finds
