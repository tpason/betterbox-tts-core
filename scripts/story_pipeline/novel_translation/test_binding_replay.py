#!/usr/bin/env python3
"""TP P1-Beta.1 — integration replay (layer 2, CPU-only, no LLM).

Proves the resolver's per-segment binding is carried THROUGH the runtime path (real Segment /
Chunk dataclasses → binding map → per-line normalization) to the register consumer, and
compares three variants on one labeled fixture:

  B0  legacy mop              fix_western_register_in_text, flag OFF (coarsens blindly)
  B1  preserve-only (P1A2)    fix_western_register_in_text, POLISH_SAFE_REGISTER_MOP=1
  B2  binding-aware (P1B.1)   apply_binding_aware_register via the sidecar

Acceptance for the pilot: B2 introduces ZERO coarse "mày" in narration (fixes the P1-Alpha
regression) AND still coarsens the verified-hostile bound dialogue (which B1 leaves archaic).
"""
import importlib

import pytest

from segmenter import Segment, Chunk
from binding_aware_register import (
    apply_binding_aware_register,
    apply_contract_to_bindings,
    build_line_binding_map,
)


def _rough_count(text: str) -> int:
    import re
    return len(re.findall(r"(?<!\w)(?:mày|tao)(?!\w)", text, re.IGNORECASE))


# A minimal VERIFIED contract for the fixture's speakers (as a P1 bootstrap would emit).
_CONTRACT = {
    "relationships": [
        {"speaker": "Kẻ địch", "addressee": "Enkrid",
         "register": {"value": "hostile", "state": "verified"},
         "you_pronoun": {"value": "mày", "state": "verified"}},
        {"speaker": "Shinar", "addressee": "Enkrid",
         "register": {"value": "neutral", "state": "verified"},
         "you_pronoun": {"value": "ngươi", "state": "verified"}},
    ],
    "aliases": [],
}


def _fixture_chunk() -> Chunk:
    """One labeled chunk: narration + hostile-bound dialogue + neutral-bound dialogue +
    unbound (low-risk) dialogue — each with an archaic 'ngươi'."""
    segs = [
        # narration — must never coarsen
        Segment(line_id="p001", text="Ngươi là kẻ cuối cùng hắn còn tin.", kind="narration"),
        # hostile bound dialogue — coarse address is correct here
        Segment(line_id="p002", text="Ta sẽ giết ngươi, đồ phản bội!", kind="dialogue",
                speaker="Kẻ địch", addressee="Enkrid", scene_register="hostile",
                matrix_locked=True),
        # neutral bound dialogue — must NOT coarsen
        Segment(line_id="p003", text="Ngươi có khỏe không?", kind="dialogue",
                speaker="Shinar", addressee="Enkrid", scene_register="neutral",
                matrix_locked=True),
        # unbound dialogue (resolver skipped, low-risk) — preserve
        Segment(line_id="p004", text="Ngươi đi trước đi.", kind="dialogue"),
    ]
    return Chunk(chunk_id="chapter_0001_c000", chapter_id="chapter_0001", segments=segs)


def _polished_lines(chunk: Chunk) -> list[dict]:
    return [{"line_id": s.line_id, "text_vi": s.text} for s in chunk.segments]


def test_runtime_binding_alone_does_not_enforce():
    """P3 hardening: a real resolver Segment has NO contract_state, so runtime binding alone —
    even hostile + matrix_locked — must NOT coarsen. This is the safe default without the adapter."""
    chunk = _fixture_chunk()
    binding_map = build_line_binding_map([chunk])
    out, stats = apply_binding_aware_register(_polished_lines(chunk), binding_map)
    by_id = {l["line_id"]: l["text_vi"] for l in out}
    assert by_id["p002"] == "Ta sẽ giết ngươi, đồ phản bội!"   # preserved — no contract yet
    assert stats.allow == 0 and stats.coarsened_lines == 0
    assert stats.reasons.get("stated_shadow", 0) >= 1          # hostile+locked but unverified


def _reload_legacy(safe: bool, monkeypatch):
    if safe:
        monkeypatch.setenv("POLISH_SAFE_REGISTER_MOP", "1")
    else:
        monkeypatch.delenv("POLISH_SAFE_REGISTER_MOP", raising=False)
    import genre_prompts
    import check_translation_quality as ctq
    importlib.reload(genre_prompts)
    importlib.reload(ctq)
    return ctq


def test_binding_carried_through_runtime_path(monkeypatch):
    chunk = _fixture_chunk()
    lines = _polished_lines(chunk)
    binding_map = build_line_binding_map([chunk])
    # every original line_id resolved into the map
    assert set(binding_map) == {"p001", "p002", "p003", "p004"}

    # adapter enriches runtime bindings with the verified contract (loader/adapter layer)
    enriched = apply_contract_to_bindings(binding_map, _CONTRACT)
    assert enriched == 2  # p002 (hostile) + p003 (neutral); p001 narration & p004 unbound skip

    out, stats = apply_binding_aware_register(lines, binding_map)
    by_id = {l["line_id"]: l["text_vi"] for l in out}

    # narration preserved
    assert by_id["p001"] == "Ngươi là kẻ cuối cùng hắn còn tin."
    # hostile bound dialogue coarsened (ALLOW)
    assert by_id["p002"] == "Ta sẽ giết mày, đồ phản bội!"
    # neutral bound dialogue preserved
    assert by_id["p003"] == "Ngươi có khỏe không?"
    # unbound dialogue preserved
    assert by_id["p004"] == "Ngươi đi trước đi."

    assert stats.allow == 1 and stats.coarsened_lines == 1
    # exactly one ALLOW (the hostile line); three preserved
    assert stats.preserved_lines == 3


def test_b0_vs_b1_vs_b2(monkeypatch):
    chunk = _fixture_chunk()
    lines = _polished_lines(chunk)
    binding_map = build_line_binding_map([chunk])
    apply_contract_to_bindings(binding_map, _CONTRACT)  # verified contract → B2 can enforce
    narration_text = lines[0]["text_vi"]
    hostile_text = lines[1]["text_vi"]

    # B0 legacy (flag OFF): coarsens blindly, including narration
    ctq = _reload_legacy(safe=False, monkeypatch=monkeypatch)
    b0_narr, _ = ctq.fix_western_register_in_text(narration_text)
    b0_host, _ = ctq.fix_western_register_in_text(hostile_text)
    assert _rough_count(b0_narr) == 1   # BAD: narration coarsened
    assert _rough_count(b0_host) == 1

    # B1 preserve-only (P1A2): preserves everything, even legit hostile
    ctq = _reload_legacy(safe=True, monkeypatch=monkeypatch)
    b1_narr, _ = ctq.fix_western_register_in_text(narration_text)
    b1_host, _ = ctq.fix_western_register_in_text(hostile_text)
    assert _rough_count(b1_narr) == 0   # good
    assert _rough_count(b1_host) == 0   # over-conservative: hostile stays archaic

    # B2 binding-aware: narration preserved AND hostile coarsened
    out, stats = apply_binding_aware_register(lines, binding_map)
    by_id = {l["line_id"]: l["text_vi"] for l in out}
    assert _rough_count(by_id["p001"]) == 0   # narration preserved ✓
    assert _rough_count(by_id["p002"]) == 1   # hostile coarsened ✓
    # B2 introduces zero narration coarsening across the whole fixture
    narration_rough = sum(
        _rough_count(by_id[s.line_id]) for s in chunk.segments if s.kind == "narration"
    )
    assert narration_rough == 0

    # cleanup
    monkeypatch.delenv("POLISH_SAFE_REGISTER_MOP", raising=False)
    importlib.reload(importlib.import_module("genre_prompts"))
    importlib.reload(importlib.import_module("check_translation_quality"))
