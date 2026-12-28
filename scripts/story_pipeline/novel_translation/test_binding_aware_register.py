#!/usr/bin/env python3
"""TP P1-Beta.1 — unit tests (layer 1: mapping + fallback correctness, CPU-only).

Covers GPT's 4 pre-implementation conditions:
  1. matrix_locked is necessary, not sufficient (needs speaker evidence).
  2. stable-ID ≠ semantic alignment (merge/synthetic/missing → preserve).
  3. ALLOW only in verified-hostile bound dialogue; narration always preserved.
  4. no false repairs (REJECT preserves, never rewrites).
"""
import os
from dataclasses import dataclass

import pytest

from binding_aware_register import (
    Decision,
    LineBinding,
    ReplayStats,
    apply_binding_aware_register,
    binding_aware_register_enabled,
    build_line_binding_map,
    classify_line_register,
)


@dataclass
class _Seg:
    line_id: str
    kind: str = "dialogue"
    speaker: str = ""
    addressee: str = ""
    self_pronoun_vi: str = ""
    you_pronoun_vi: str = ""
    scene_register: str = ""
    matrix_locked: bool = False
    contract_state: str = "unknown"


@dataclass
class _Chunk:
    segments: list


def _b(**kw) -> LineBinding:
    return LineBinding(line_id=kw.pop("line_id", "p001"), **kw)


# ---- flag ----------------------------------------------------------------------------

def test_flag_off_by_default(monkeypatch):
    monkeypatch.delenv("POLISH_BINDING_AWARE_REGISTER", raising=False)
    assert binding_aware_register_enabled() is False


def test_flag_on(monkeypatch):
    monkeypatch.setenv("POLISH_BINDING_AWARE_REGISTER", "1")
    assert binding_aware_register_enabled() is True


# ---- classify: ALLOW only in verified-hostile bound dialogue -------------------------

def _hostile_bound(**over):
    # a VERIFIED, coarse-pronoun contract pair (the legit coarse case) by default
    base = dict(kind="dialogue", speaker="A", addressee="B",
                scene_register="hostile", matrix_locked=True,
                you_pronoun_vi="mày", contract_state="verified")
    base.update(over)
    return _b(**base)


def test_allow_hostile_bound_dialogue():
    d, r = classify_line_register(_hostile_bound(), "Ta giết ngươi.")
    assert d is Decision.ALLOW
    assert r == "verified_hostile_bound_dialogue"


def test_unknown_narration_even_if_flagged():
    # narration must never coarsen, whatever the other fields say
    d, r = classify_line_register(_hostile_bound(kind="narration"), "Hắn nhìn ngươi.")
    assert d is Decision.UNKNOWN
    assert r == "narration_preserved"


def test_unknown_non_hostile_register():
    for reg in ("neutral", "formal", "intimate", ""):
        d, r = classify_line_register(_hostile_bound(scene_register=reg), "Ta tin ngươi.")
        assert d is Decision.UNKNOWN, reg


def test_cond1_matrix_locked_necessary_not_sufficient():
    # matrix_locked + hostile but addressee missing → no speaker evidence → UNKNOWN
    d, r = classify_line_register(_hostile_bound(addressee=""), "Ta giết ngươi.")
    assert d is Decision.UNKNOWN
    assert r == "no_speaker_evidence"


def test_unknown_not_matrix_locked():
    d, r = classify_line_register(_hostile_bound(matrix_locked=False), "Ta giết ngươi.")
    assert d is Decision.UNKNOWN
    assert r == "not_matrix_locked"


def test_cond2_unaligned_never_allows():
    b = _hostile_bound()
    b.aligned = False
    d, r = classify_line_register(b, "Ta giết ngươi.")
    assert d is Decision.UNKNOWN
    assert r == "unaligned"


def test_no_binding_preserves():
    d, r = classify_line_register(None, "Ta tin ngươi.")
    assert d is Decision.UNKNOWN
    assert r == "no_binding"


# ---- P3 hardening: contract_state + exact pronoun ------------------------------------

def test_stated_contract_shadows_not_enforced():
    # GPT: matrix_locked + roles is NOT sufficient; STATED contract may only shadow.
    d, r = classify_line_register(_hostile_bound(contract_state="stated"), "Ta giết ngươi.")
    assert d is Decision.UNKNOWN
    assert r == "stated_shadow"


def test_inferred_contract_shadows_not_enforced():
    d, r = classify_line_register(_hostile_bound(contract_state="inferred"), "Ta giết ngươi.")
    assert d is Decision.UNKNOWN
    assert r == "stated_shadow"


def test_verified_hostile_but_no_target_pronoun_preserves():
    d, r = classify_line_register(_hostile_bound(you_pronoun_vi=""), "Ta giết ngươi.")
    assert d is Decision.UNKNOWN
    assert r == "no_target_pronoun"


def test_hostile_with_non_may_contract_pronoun_uses_that_pronoun():
    # GPT: a hostile relationship may use a NON-mày pronoun; ALLOW must apply the exact form.
    b = _hostile_bound(you_pronoun_vi="ngươi")       # hostile but contract keeps archaic "ngươi"
    d, r = classify_line_register(b, "Ta giết ngươi và các ngươi.")
    assert d is Decision.ALLOW
    lines = [{"line_id": "p001", "text_vi": "Ta giết ngươi và các ngươi."}]
    out, st = apply_binding_aware_register(lines, {"p001": b})
    assert out[0]["text_vi"] == "Ta giết ngươi và các ngươi."  # NO mày introduced
    assert st.coarsened_lines == 0                              # exact form = no change


def test_hostile_with_formal_contract_pronoun_rewrites_to_it():
    b = _hostile_bound(you_pronoun_vi="ông")
    lines = [{"line_id": "p001", "text_vi": "Ta khinh ngươi."}]
    out, st = apply_binding_aware_register(lines, {"p001": b})
    assert out[0]["text_vi"] == "Ta khinh ông."               # ngươi → the exact contract form
    assert "mày" not in out[0]["text_vi"]


# ---- REJECT: verified violation, preserved (no repair) ------------------------------

def test_reject_coarse_in_narration():
    d, r = classify_line_register(_hostile_bound(kind="narration"), "Hắn quay sang, mày biết đấy.")
    assert d is Decision.REJECT
    assert r == "coarse_in_narration"


def test_reject_unbound_has_coarse():
    d, r = classify_line_register(None, "Mày im đi.")
    assert d is Decision.REJECT
    assert r == "unbound_has_coarse"


# ---- apply: coarsening only on ALLOW, preserve elsewhere ----------------------------

def test_apply_allow_coarsens():
    lines = [{"line_id": "p001", "text_vi": "Ta giết ngươi và các ngươi."}]
    bm = {"p001": _hostile_bound()}
    out, st = apply_binding_aware_register(lines, bm)
    assert out[0]["text_vi"] == "Ta giết mày và chúng mày."
    assert st.allow == 1 and st.coarsened_lines == 1


def test_apply_narration_preserved():
    lines = [{"line_id": "p002", "text_vi": "Ngươi là kẻ duy nhất còn lại."}]
    bm = {"p002": _hostile_bound(kind="narration")}
    out, st = apply_binding_aware_register(lines, bm)
    assert out[0]["text_vi"] == "Ngươi là kẻ duy nhất còn lại."
    assert st.unknown == 1 and st.coarsened_lines == 0


def test_apply_reject_preserves_no_repair():
    lines = [{"line_id": "p003", "text_vi": "Hắn cười, mày thật ngốc."}]
    bm = {"p003": _hostile_bound(kind="narration")}
    out, st = apply_binding_aware_register(lines, bm)
    assert out[0]["text_vi"] == "Hắn cười, mày thật ngốc."  # unchanged, no false repair
    assert st.reject == 1 and "p003" in st.violations


def test_apply_preexisting_rough_in_allowed_line_untouched_count():
    # ALLOW line that already uses mày stays correct and counts as preserved (no change)
    lines = [{"line_id": "p004", "text_vi": "Mày chết chắc!"}]
    bm = {"p004": _hostile_bound()}
    out, st = apply_binding_aware_register(lines, bm)
    assert out[0]["text_vi"] == "Mày chết chắc!"
    assert st.allow == 1 and st.coarsened_lines == 0


def test_idempotent():
    lines = [{"line_id": "p001", "text_vi": "Ta giết ngươi."}]
    bm = {"p001": _hostile_bound()}
    once, _ = apply_binding_aware_register(lines, bm)
    twice, _ = apply_binding_aware_register(once, bm)
    assert once == twice


def test_original_lines_not_mutated():
    lines = [{"line_id": "p001", "text_vi": "Ta giết ngươi."}]
    bm = {"p001": _hostile_bound()}
    apply_binding_aware_register(lines, bm)
    assert lines[0]["text_vi"] == "Ta giết ngươi."  # caller's list untouched


# ---- build_line_binding_map ----------------------------------------------------------

def test_build_map_copies_fields():
    ch = _Chunk([_Seg("p001", kind="dialogue", speaker="A", addressee="B",
                       scene_register="hostile", matrix_locked=True)])
    m = build_line_binding_map([ch])
    assert m["p001"].speaker == "A" and m["p001"].matrix_locked is True
    assert m["p001"].aligned is True


def test_build_map_duplicate_line_id_marked_unaligned():
    ch = _Chunk([_Seg("p001", speaker="A", addressee="B"),
                 _Seg("p001", speaker="C", addressee="D")])  # merge/ambiguous
    m = build_line_binding_map([ch])
    assert m["p001"].aligned is False
