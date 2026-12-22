"""Regressor bulk “spine” profile — skip redundant LLM passes via env.

ponytail: profile is opt-in (bulk script sets flags). Global defaults stay full stack.
Upgrade: merge polish into voice_rewrite (Phase C) if pronoun protect regresses.
"""
from __future__ import annotations

import logging
import os
from typing import Any

log = logging.getLogger(__name__)

_TRUE = frozenset({"1", "true", "yes", "on"})


def env_flag(name: str, *, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None or not str(raw).strip():
        return default
    return str(raw).strip().lower() in _TRUE


def spine_profile_enabled() -> bool:
    """Explicit master switch (bulk sets this) OR any skip flag for logging."""
    if env_flag("NOVEL_SPINE_PROFILE", default=False):
        return True
    return any(
        env_flag(k, default=False)
        for k in (
            "NOVEL_SKIP_POLISH",
            "NOVEL_SKIP_FINAL_QA",
            "NOVEL_SKIP_LLM_QA",
        )
    )


def parse_risk_set(raw: str | None, *, default: set[str]) -> set[str]:
    if raw is None or not str(raw).strip():
        return set(default)
    parts = {p.strip().lower() for p in str(raw).split(",") if p.strip()}
    return parts or set(default)


def tar_max_iterations_from_env(*, default: int = 2) -> int:
    raw = os.environ.get("NOVEL_TAR_MAX_ITER", "").strip()
    if not raw:
        return default
    try:
        return max(1, min(5, int(raw)))
    except ValueError:
        return default


def apply_spine_env_to_config(cfg: Any) -> Any:
    """Mutate PipelineConfig from env. Does not enable skips unless env set.

    CLI/args should already be applied; env ORs into skip flags (explicit opt-in).
    """
    if env_flag("NOVEL_SKIP_POLISH", default=False):
        cfg.skip_polish = True
    if env_flag("NOVEL_SKIP_FINAL_QA", default=False):
        cfg.skip_final_qa = True
    if env_flag("NOVEL_SKIP_LLM_QA", default=False):
        cfg.llm_qa_risks = set()
    if env_flag("NOVEL_SKIP_TAR", default=False):
        cfg.skip_tar_revise = True

    risks = os.environ.get("NOVEL_RESOLVER_RISKS")
    if risks is not None and str(risks).strip():
        cfg.resolver_risks = parse_risk_set(risks, default=cfg.resolver_risks)

    # TAR iter: only override when env explicitly set (bulk sets 1)
    if os.environ.get("NOVEL_TAR_MAX_ITER", "").strip():
        cfg.tar_max_iterations = tar_max_iterations_from_env(
            default=cfg.tar_max_iterations
        )
    return cfg


def describe_profile(cfg: Any) -> str:
    try:
        from relation_pronoun_matrix import relation_register_block_enabled
    except ImportError:
        from scripts.story_pipeline.relation_pronoun_matrix import (  # type: ignore
            relation_register_block_enabled,
        )
    from .voice_rewriter import voice_rewrite_mode

    parts = [
        f"polish={'skip' if cfg.skip_polish else 'on'}",
        f"final_qa={'skip' if cfg.skip_final_qa else 'on'}",
        f"llm_qa={'skip' if not cfg.llm_qa_risks else ','.join(sorted(cfg.llm_qa_risks))}",
        f"tar={'skip' if cfg.skip_tar_revise else f'iter={cfg.tar_max_iterations}'}",
        f"resolver={','.join(sorted(cfg.resolver_risks)) or 'none'}",
        f"voice_rewrite={'skip' if getattr(cfg, 'skip_voice_rewrite', False) else voice_rewrite_mode()}",
        f"relation_block={'on' if relation_register_block_enabled() else 'off'}",
    ]
    return " ".join(parts)


def log_active_profile(cfg: Any) -> None:
    if env_flag("NOVEL_FAST_PROFILE", default=False):
        label = "fast"
    elif env_flag("NOVEL_RLP_PROFILE", default=False):
        label = "rlp"
    elif not getattr(cfg, "skip_polish", False) and getattr(cfg, "skip_final_qa", False):
        # Ship / SBP: polish on, FinalQA off — do not mislabel as spine
        label = "sbp"
    elif spine_profile_enabled() or getattr(cfg, "skip_polish", False):
        label = "spine"
    else:
        label = "full"
    log.info("[PIPELINE_PROFILE] %s %s", label, describe_profile(cfg))


# Named profile → env contract (fleet default = fast; ship = sbp).
NAMED_PROFILE_ENV: dict[str, dict[str, str]] = {
    "fast": {
        "NOVEL_FAST_PROFILE": "1",
        "NOVEL_VOICE_REWRITE": "1",
        "NOVEL_VOICE_REWRITE_MODE": "stiff_only",
        "NOVEL_TRANSLATE_MODE": "voice_draft",
        "NOVEL_SPINE_PROFILE": "1",
        "NOVEL_SKIP_POLISH": "1",
        "NOVEL_SKIP_FINAL_QA": "1",
        "NOVEL_SKIP_LLM_QA": "1",
        # Keep TAR det scan/fix; LLM revise capped at 1 (do not SKIP_TAR —
        # that disables deterministic constraint fixes too).
        "NOVEL_TAR_MAX_ITER": "1",
        "NOVEL_SKIP_TAR": "0",
        "NOVEL_RESOLVER_RISKS": "medium,high",
        "QUALITY_BLOCK_RELATION_REGISTER": "1",
        "NOVEL_RELATION_FORBIDDEN_MOP": "1",
        "VOICE_REWRITE_MAX_EDIT_RATIO": "0.42",
    },
    "spine": {
        "NOVEL_VOICE_REWRITE": "1",
        "NOVEL_VOICE_REWRITE_MODE": "stiff_only",
        "NOVEL_TRANSLATE_MODE": "voice_draft",
        "NOVEL_SPINE_PROFILE": "1",
        "NOVEL_SKIP_POLISH": "1",
        "NOVEL_SKIP_FINAL_QA": "1",
        "NOVEL_SKIP_LLM_QA": "1",
        "NOVEL_TAR_MAX_ITER": "1",
        "NOVEL_SKIP_TAR": "0",
        "NOVEL_RESOLVER_RISKS": "high",
        "VOICE_REWRITE_MAX_EDIT_RATIO": "0.42",
    },
    "rlp": {
        "NOVEL_RLP_PROFILE": "1",
        "QUALITY_BLOCK_RELATION_REGISTER": "1",
        "NOVEL_VOICE_REWRITE": "1",
        "NOVEL_VOICE_REWRITE_MODE": "stiff_only",
        "NOVEL_TRANSLATE_MODE": "voice_draft",
        "NOVEL_SPINE_PROFILE": "1",
        "NOVEL_SKIP_POLISH": "1",
        "NOVEL_SKIP_FINAL_QA": "1",
        "NOVEL_SKIP_LLM_QA": "1",
        "NOVEL_TAR_MAX_ITER": "1",
        "NOVEL_SKIP_TAR": "0",
        "NOVEL_RESOLVER_RISKS": "medium,high",
        "NOVEL_RELATION_FORBIDDEN_MOP": "1",
        "VOICE_REWRITE_MAX_EDIT_RATIO": "0.42",
    },
    "sbp": {
        "NOVEL_VOICE_REWRITE": "1",
        "NOVEL_VOICE_REWRITE_MODE": "stiff_only",
        "NOVEL_TRANSLATE_MODE": "voice_draft",
        "QUALITY_BLOCK_RELATION_REGISTER": "1",
        "NOVEL_RELATION_FORBIDDEN_MOP": "1",
        "VOICE_REWRITE_MAX_EDIT_RATIO": "0.60",
        "NOVEL_SPINE_PROFILE": "0",
        "NOVEL_SKIP_POLISH": "0",
        "NOVEL_SKIP_FINAL_QA": "1",
        "NOVEL_SKIP_LLM_QA": "1",
        "NOVEL_TAR_MAX_ITER": "1",
        "NOVEL_SKIP_TAR": "0",
        "NOVEL_RESOLVER_RISKS": "medium,high",
        "NOVEL_FAST_PROFILE": "0",
    },
    "full": {
        "NOVEL_VOICE_REWRITE": "1",
        "NOVEL_VOICE_REWRITE_MODE": "always",
        "NOVEL_TRANSLATE_MODE": "voice_draft",
        "NOVEL_SPINE_PROFILE": "0",
        "NOVEL_SKIP_POLISH": "0",
        "NOVEL_SKIP_FINAL_QA": "0",
        "NOVEL_TAR_MAX_ITER": "2",
        "NOVEL_SKIP_TAR": "0",
        "NOVEL_RESOLVER_RISKS": "medium,high",
        "NOVEL_FAST_PROFILE": "0",
        "VOICE_REWRITE_MAX_EDIT_RATIO": "0.42",
    },
}

PROFILE_ENV_KEYS: tuple[str, ...] = (
    "NOVEL_SKIP_POLISH",
    "NOVEL_SKIP_FINAL_QA",
    "NOVEL_SKIP_LLM_QA",
    "NOVEL_SPINE_PROFILE",
    "NOVEL_RLP_PROFILE",
    "NOVEL_FAST_PROFILE",
    "NOVEL_TAR_MAX_ITER",
    "NOVEL_SKIP_TAR",
    "NOVEL_RESOLVER_RISKS",
    "QUALITY_BLOCK_RELATION_REGISTER",
    "NOVEL_VOICE_REWRITE",
    "NOVEL_VOICE_REWRITE_MODE",
    "NOVEL_TRANSLATE_MODE",
    "NOVEL_RELATION_FORBIDDEN_MOP",
    "VOICE_REWRITE_MAX_EDIT_RATIO",
)

# Gated EN fleet default when caller does not pass --profile / NOVEL_PIPELINE_PROFILE.
DEFAULT_FLEET_PROFILE = "fast"
SHIP_PROFILE = "sbp"


def normalize_profile_name(name: str | None) -> str:
    raw = (name or "").strip().lower()
    if not raw:
        return DEFAULT_FLEET_PROFILE
    aliases = {
        "latency": "fast",
        "e1": "fast",
        "ship": "sbp",
        "quality": "sbp",
        "bulk": "spine",
    }
    key = aliases.get(raw, raw)
    if key not in NAMED_PROFILE_ENV:
        raise ValueError(
            f"unknown pipeline profile {name!r}; "
            f"choose: {', '.join(sorted(NAMED_PROFILE_ENV))}"
        )
    return key


def named_profile_env(name: str) -> dict[str, str]:
    return dict(NAMED_PROFILE_ENV[normalize_profile_name(name)])


def apply_named_profile_env(name: str, *, clear_first: bool = True) -> str:
    """Apply named profile env. Returns normalized name. Caller owns restore if needed."""
    key = normalize_profile_name(name)
    if clear_first:
        for k in PROFILE_ENV_KEYS:
            os.environ.pop(k, None)
    for k, v in NAMED_PROFILE_ENV[key].items():
        os.environ[k] = v
    log.info("[PIPELINE_PROFILE] named=%s applied", key)
    return key


def apply_fast_profile_env() -> None:
    """Bulk latency pack (Codex E1). Caller owns restore. Opt-in via NOVEL_FAST_PROFILE=1.

    Uses setdefault for most keys so an explicit caller override wins; forces
    rewrite mode + SKIP_TAR like the original Latency E1 pack.
    """
    os.environ.setdefault("NOVEL_FAST_PROFILE", "1")
    os.environ.setdefault("NOVEL_SPINE_PROFILE", "1")
    os.environ["NOVEL_VOICE_REWRITE"] = "1"
    os.environ["NOVEL_VOICE_REWRITE_MODE"] = "stiff_only"
    os.environ.setdefault("NOVEL_TRANSLATE_MODE", "voice_draft")
    os.environ.setdefault("NOVEL_SKIP_POLISH", "1")
    os.environ.setdefault("NOVEL_SKIP_FINAL_QA", "1")
    os.environ.setdefault("NOVEL_SKIP_LLM_QA", "1")
    # Keep det TAR; only cap LLM revise iterations (SKIP_TAR would drop det fixes).
    os.environ["NOVEL_SKIP_TAR"] = "0"
    os.environ.setdefault("NOVEL_TAR_MAX_ITER", "1")
    os.environ.setdefault("NOVEL_RESOLVER_RISKS", "medium,high")
    os.environ.setdefault("QUALITY_BLOCK_RELATION_REGISTER", "1")
    os.environ.setdefault("NOVEL_RELATION_FORBIDDEN_MOP", "1")
    os.environ.setdefault("VOICE_REWRITE_MAX_EDIT_RATIO", "0.42")
    log.info(
        "[PIPELINE_PROFILE] fast env pack applied "
        "REWRITE_MODE=%s SKIP_TAR=%s RESOLVER_RISKS=%s relation_block=%s",
        os.environ.get("NOVEL_VOICE_REWRITE_MODE"),
        os.environ.get("NOVEL_SKIP_TAR"),
        os.environ.get("NOVEL_RESOLVER_RISKS"),
        os.environ.get("QUALITY_BLOCK_RELATION_REGISTER"),
    )


def apply_rlp_profile_env() -> None:
    """Set eval-only RLP env pack (caller owns restore). Does not enable bulk skips alone."""
    os.environ.setdefault("NOVEL_RLP_PROFILE", "1")
    os.environ["QUALITY_BLOCK_RELATION_REGISTER"] = "1"
    os.environ["NOVEL_VOICE_REWRITE"] = "1"
    os.environ["NOVEL_VOICE_REWRITE_MODE"] = "stiff_only"
    os.environ.setdefault("NOVEL_TRANSLATE_MODE", "voice_draft")
    os.environ.setdefault("NOVEL_SPINE_PROFILE", "1")
    os.environ.setdefault("NOVEL_SKIP_POLISH", "1")
    os.environ.setdefault("NOVEL_SKIP_FINAL_QA", "1")
    os.environ.setdefault("NOVEL_SKIP_LLM_QA", "1")
    os.environ.setdefault("NOVEL_TAR_MAX_ITER", "1")
    os.environ.setdefault("NOVEL_RESOLVER_RISKS", "medium,high")
    os.environ.setdefault("NOVEL_RELATION_FORBIDDEN_MOP", "1")
    log.info(
        "[PIPELINE_PROFILE] rlp env pack applied "
        "QUALITY_BLOCK_RELATION_REGISTER=%s NOVEL_VOICE_REWRITE=%s "
        "NOVEL_VOICE_REWRITE_MODE=%s NOVEL_TRANSLATE_MODE=%s "
        "NOVEL_RESOLVER_RISKS=%s NOVEL_RELATION_FORBIDDEN_MOP=%s",
        os.environ.get("QUALITY_BLOCK_RELATION_REGISTER"),
        os.environ.get("NOVEL_VOICE_REWRITE"),
        os.environ.get("NOVEL_VOICE_REWRITE_MODE"),
        os.environ.get("NOVEL_TRANSLATE_MODE"),
        os.environ.get("NOVEL_RESOLVER_RISKS"),
        os.environ.get("NOVEL_RELATION_FORBIDDEN_MOP"),
    )
