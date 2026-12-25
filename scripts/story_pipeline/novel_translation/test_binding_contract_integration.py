#!/usr/bin/env python3
"""TP P1-Beta.1 — P3b end-to-end contract→binding integration (CPU-only, no DB, no LLM).

GPT P3 review asked to prove P1 and P2 are ACTUALLY connected, tracing the full chain and
showing provenance/state/directional mapping survive:

    seed contract  →  P1 bootstrap parser  →  contract dict  →  adapter  →  binding  →  consumer

This test runs the REAL soldier seed contract through the real bootstrap parser (``parse_seed_
contract`` + ``_encode``), feeds the emitted contract into the adapter, and checks the consumer's
output per directional relationship. No file/DB dependency: the seed JSON ships in the repo.
"""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, "scripts/story_pipeline")

from tp_pilot_contract_bootstrap import PILOT, SEED_DIR, _encode, parse_seed_contract  # noqa: E402
from segmenter import Segment, Chunk  # noqa: E402
from binding_aware_register import (  # noqa: E402
    apply_binding_aware_register,
    apply_contract_to_bindings,
    build_line_binding_map,
)

SOLDIER = PILOT["soldier"]


def _bootstrapped_contract() -> dict:
    """P1 bootstrap output for the soldier seed (same shape the pilot contract file holds)."""
    seed_path = SEED_DIR / f"{SOLDIER}.contract.json"
    if not seed_path.exists():
        pytest.skip(f"seed contract not present: {seed_path}")
    seed = json.loads(seed_path.read_text(encoding="utf-8"))
    parsed = parse_seed_contract(seed)
    return {
        "relationships": [_encode(r) for r in parsed["relationships"]],
        "forbidden_narrator": parsed["forbidden_narrator"],
        "aliases": [],
    }


def _chunk() -> Chunk:
    # resolver output: each a dialogue line with archaic 'ngươi', plus a narration control.
    segs = [
        Segment(line_id="s001", text="Hắn nhìn ngươi từ xa.", kind="narration"),
        # Cole → Edward: the seed's VERIFIED hostile coarse pair (you = mày)
        Segment(line_id="s002", text="Ta sẽ dạy cho ngươi một bài học!", kind="dialogue",
                speaker="Sergeant Cole", addressee="Edward", scene_register="hostile",
                matrix_locked=True),
        # Ben → Edward: VERIFIED but intimate (you = cậu) → must NOT coarsen
        Segment(line_id="s003", text="Ngươi muốn gia nhập không?", kind="dialogue",
                speaker="Ben", addressee="Edward", scene_register="intimate",
                matrix_locked=True),
    ]
    return Chunk(chunk_id="sol_c000", chapter_id="sol", segments=segs)


def test_contract_enriches_bindings_with_state_and_pronoun():
    contract = _bootstrapped_contract()
    chunk = _chunk()
    bmap = build_line_binding_map([chunk])
    n = apply_contract_to_bindings(bmap, contract)
    assert n == 2  # s002 (Cole→Edward) + s003 (Ben→Edward); narration has no roles

    # provenance/state survived the adapter, directional and distinct
    cole = bmap["s002"]
    assert cole.contract_state == "verified"           # human seed = verified
    assert cole.contract_register == "hostile"
    assert cole.you_pronoun_vi == "mày"                # exact contract address

    ben = bmap["s003"]
    assert ben.contract_state == "verified"
    assert ben.contract_register == "intimate"
    assert ben.you_pronoun_vi == "cậu"                 # NOT coarse


def test_end_to_end_consumer_coarsens_only_verified_hostile():
    contract = _bootstrapped_contract()
    chunk = _chunk()
    bmap = build_line_binding_map([chunk])
    apply_contract_to_bindings(bmap, contract)
    lines = [{"line_id": s.line_id, "text_vi": s.text} for s in chunk.segments]
    out, stats = apply_binding_aware_register(lines, bmap)
    by_id = {l["line_id"]: l["text_vi"] for l in out}

    # narration preserved
    assert by_id["s001"] == "Hắn nhìn ngươi từ xa."
    # Cole→Edward hostile-verified-coarse → ngươi becomes mày
    assert by_id["s002"] == "Ta sẽ dạy cho mày một bài học!"
    # Ben→Edward intimate → preserved, NEVER mày (register not coarse-eligible)
    assert by_id["s003"] == "Ngươi muốn gia nhập không?"
    assert "mày" not in by_id["s003"]

    assert stats.allow == 1 and stats.coarsened_lines == 1
    assert stats.preserved_lines == 2


def test_stated_never_promoted_to_verified_through_adapter():
    """A STATED relationship in the contract must not enforce after the adapter."""
    contract = {
        "relationships": [{
            "speaker": "X", "addressee": "Y",
            "register": {"value": "hostile", "state": "stated"},   # STATED, not verified
            "you_pronoun": {"value": "mày", "state": "stated"},
        }],
        "aliases": [],
    }
    chunk = Chunk(chunk_id="c", chapter_id="c", segments=[
        Segment(line_id="t1", text="Ta giết ngươi.", kind="dialogue",
                speaker="X", addressee="Y", scene_register="hostile", matrix_locked=True),
    ])
    bmap = build_line_binding_map([chunk])
    apply_contract_to_bindings(bmap, contract)
    assert bmap["t1"].contract_state == "stated"       # preserved as stated, not promoted
    out, stats = apply_binding_aware_register(
        [{"line_id": "t1", "text_vi": "Ta giết ngươi."}], bmap)
    assert out[0]["text_vi"] == "Ta giết ngươi."        # shadow only → preserved
    assert stats.allow == 0 and stats.reasons.get("stated_shadow", 0) == 1
