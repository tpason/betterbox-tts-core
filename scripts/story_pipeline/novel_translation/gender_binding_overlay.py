"""TP G1.2 — Single Entity Binding Pilot (isolated, feature-gated, OFF by default).

Problem (verified in TP G1.1): for legacy text char_map stories (e.g. the Regressor), the char_map is
never parsed into ``CharacterProfile``s, so ``ctx.characters`` is empty. The *gender-carrying* consumer
path is ``format_characters_for_prompt`` (emits ``- <name> (<gender>, <role>): narrator_ref=…``), which
is wired into BOTH translate (``translator.py``) and polish (``polisher.py``) via
``ctx.relevant_characters``. Entity placeholders (``EntityRecord``) carry NO gender — so a
placeholder-only overlay would protect the name but not the gender (GPT's warning).

This overlay therefore injects a **CharacterProfile** (gender-bearing), not an entity placeholder. It is:
- **story-scoped** (only the Regressor) and **character-scoped** (only Manager Kim Yeon),
- **evidence-based** surfaces only — NEVER the bare ambiguous surname "Kim" (two Kims exist),
- **OFF by default** behind ``GENDER_BINDING_OVERLAY``; it does NOT touch the production glossary or DB,
- **non-destructive**: it never overrides an already-present character key, and never maps Director Kim.

It is a prototype to answer one question: when Kim Yeon is bound with gender=female, does the gender
reach the translate/polish prompt? CPU plumbing only — no LLM, no DB, no production enable.
"""
from __future__ import annotations

import os

try:  # package or flat import, matching the rest of novel_translation/
    from .context import CharacterProfile, StoryContext
except ImportError:  # pragma: no cover
    from context import CharacterProfile, StoryContext  # type: ignore

_REGRESSOR_STORY_ID = "1a1af87a-e85e-476f-87b7-1aeac2dadb1d"
_TRUTHY = {"1", "true", "yes", "on"}

# Per-story, per-character overlay specs. Surfaces are the ACTUAL running surfaces verified in ch3
# source/translate (EN "Manager Kim Yeon" she/her ×14; char_map alias "Bà Kim = Kim Yeon"; translate
# surfaces "Quản lý Kim"/"cô Kim"/"Bà Kim"). The bare surname "Kim" is intentionally EXCLUDED because
# it is ambiguous with Director Kim (a distinct seed-glossary entity).
_OVERLAY_SPECS: dict[str, list[dict]] = {
    _REGRESSOR_STORY_ID: [
        {
            "key": "kim_yeon",
            "name_vi": "Kim Yeon",
            "gender": "female",
            "role": "supporting",
            "source_names": [
                "Kim Yeon",
                "Manager Kim Yeon",
                "Quản lý Kim",
                "Manager Kim",
                "Bà Kim",
                "cô Kim",
            ],
            "narrator_reference": {"neutral": "cô ấy"},
            "provenance": "ch3 EN she/her ×14; char_map 'Bà Kim = Kim Yeon'",
        }
    ],
}


def gender_binding_overlay_enabled() -> bool:
    """OFF by default. Enable with GENDER_BINDING_OVERLAY=1 (pilot only)."""
    return os.environ.get("GENDER_BINDING_OVERLAY", "0").strip().lower() in _TRUTHY


def overlay_profiles(story_id: str) -> list[CharacterProfile]:
    """Build the (gender-bearing) CharacterProfile overlay for a story. Empty unless the story has a
    curated, evidence-based spec. Never returns a profile whose surfaces include a bare ambiguous name."""
    out: list[CharacterProfile] = []
    for spec in _OVERLAY_SPECS.get(str(story_id or ""), []):
        surfaces = [s for s in spec["source_names"] if s and s.strip().lower() != "kim"]
        out.append(
            CharacterProfile(
                key=spec["key"],
                source_names=list(dict.fromkeys(surfaces)),
                name_vi=spec["name_vi"],
                gender=spec["gender"],
                role=spec["role"],
                narrator_reference=dict(spec["narrator_reference"]),
                speech_style="",
            )
        )
    return out


def apply_overlay(ctx: "StoryContext") -> int:
    """Append overlay CharacterProfiles to ctx when the flag is ON. Returns #added.

    No-op when the flag is OFF (returns 0). Never overrides an existing character key (so a real
    parsed Kim Yeon always wins over the overlay). Story-scoped via ctx.story_id."""
    if not gender_binding_overlay_enabled():
        return 0
    existing = {c.key for c in ctx.characters}
    added = 0
    for prof in overlay_profiles(ctx.story_id):
        if prof.key not in existing:
            ctx.characters.append(prof)
            added += 1
    return added
