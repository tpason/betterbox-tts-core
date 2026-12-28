#!/usr/bin/env python3
"""TP P1-Alpha.2 — register-mop integrity tests.

The deterministic register mop `fix_western_register_in_text` was the root cause of the
regressor "mày" regression: it coarsened archaic 2nd-person `ngươi`/`mi` → `mày` chapter-wide
with no speaker/addressee/register binding, corrupting narration (23/24 narration on the
regressor anchor).

`POLISH_SAFE_REGISTER_MOP` (OFF by default) switches the mop to the safe policy: preserve the
unbound 2nd-person forms (UNKNOWN) instead of coarsening them; keep lexical self-reference and
in-quote softening. OFF must reproduce the historical behavior exactly.
"""
import os
import importlib

import pytest


@pytest.fixture
def q(monkeypatch):
    """Reload the module under a given POLISH_SAFE_REGISTER_MOP state."""
    def _load(safe: bool):
        if safe:
            monkeypatch.setenv("POLISH_SAFE_REGISTER_MOP", "1")
        else:
            monkeypatch.delenv("POLISH_SAFE_REGISTER_MOP", raising=False)
        import genre_prompts
        import check_translation_quality as ctq
        importlib.reload(genre_prompts)
        importlib.reload(ctq)
        return ctq
    yield _load
    # restore clean module state for other test files
    monkeypatch.delenv("POLISH_SAFE_REGISTER_MOP", raising=False)
    import genre_prompts
    import check_translation_quality as ctq
    importlib.reload(genre_prompts)
    importlib.reload(ctq)


# ---- OFF (default) must reproduce historical behavior ---------------------------------

def test_off_coarsens_nguoi_to_may(q):
    ctq = q(False)
    out, n = ctq.fix_western_register_in_text("Ta sẽ giết ngươi.")
    assert out == "Ta sẽ giết mày."
    assert n == 1


def test_off_plural_cac_nguoi(q):
    ctq = q(False)
    out, _ = ctq.fix_western_register_in_text("Các ngươi lui ra.")
    assert out == "chúng mày lui ra."


def test_off_mi_to_may(q):
    ctq = q(False)
    out, _ = ctq.fix_western_register_in_text("Ta biết mi.")
    assert out == "Ta biết mày."


# ---- ON (safe) preserves unbound 2nd-person address ----------------------------------

def test_on_preserves_nguoi_in_narration(q):
    ctq = q(True)
    src = "Hắn nhìn ngươi, rồi quay đi. Ngươi không biết điều đó."
    out, n = ctq.fix_western_register_in_text(src)
    assert "mày" not in out.lower()
    assert out.count("ngươi") + out.count("Ngươi") == 2
    assert n == 0


def test_on_preserves_plural_cac_nguoi(q):
    ctq = q(True)
    out, _ = ctq.fix_western_register_in_text("Các ngươi lui ra.")
    assert "mày" not in out.lower()
    assert "các ngươi" in out.lower()


def test_on_preserves_mi(q):
    ctq = q(True)
    out, _ = ctq.fix_western_register_in_text("Ta biết mi rõ.")
    assert "mày" not in out.lower()
    assert "mi" in out


# ---- both modes: lexical self-reference always normalized -----------------------------

@pytest.mark.parametrize("safe", [False, True])
def test_lexical_self_reference_always_fixed(q, safe):
    ctq = q(safe)
    out, _ = ctq.fix_western_register_in_text("Bổn tọa và lão tử đã quyết.")
    assert "bổn tọa" not in out.lower()
    assert "lão tử" not in out.lower()
    assert out.count("ta") >= 2


# ---- legitimate pre-existing mày/tao is never removed --------------------------------

@pytest.mark.parametrize("safe", [False, True])
def test_preexisting_may_tao_preserved(q, safe):
    ctq = q(safe)
    src = '"Mày im đi!" hắn quát. Tao không nhịn nữa.'
    out, _ = ctq.fix_western_register_in_text(src)
    assert "Mày im đi" in out
    assert "Tao không nhịn" in out


# ---- word boundaries: "người" (person) must not match "ngươi" ------------------------

@pytest.mark.parametrize("safe", [False, True])
def test_word_boundary_nguoi_vs_nguoi_person(q, safe):
    ctq = q(safe)
    out, _ = ctq.fix_western_register_in_text("Người kia là một con người tốt.")
    assert out == "Người kia là một con người tốt."  # unchanged in both modes


# ---- idempotency ---------------------------------------------------------------------

@pytest.mark.parametrize("safe", [False, True])
def test_idempotent(q, safe):
    ctq = q(safe)
    src = "Ngươi và các ngươi, bổn tọa đã biết."
    once, _ = ctq.fix_western_register_in_text(src)
    twice, _ = ctq.fix_western_register_in_text(once)
    assert once == twice


# ---- in-quote bạn→cậu softening unchanged in both modes (not a coarsening) -------------

@pytest.mark.parametrize("safe", [False, True])
def test_in_quote_ban_softening(q, safe):
    ctq = q(safe)
    out, _ = ctq.fix_western_register_in_text('"Bạn ổn chứ?" cô hỏi.')
    assert '"cậu ổn chứ?"' in out


# ---- flag OFF produces byte-identical output to the historical table -------------------

def test_off_equivalent_to_full_table(q):
    ctq = q(False)
    src = "Các ngươi, ngươi và mi; bổn tọa, lão tử."
    out, _ = ctq.fix_western_register_in_text(src)
    # historical: các ngươi→chúng mày, ngươi→mày, mi→mày, bổn tọa→ta, lão tử→ta
    assert out == "chúng mày, mày và mày; ta, ta."
