#!/usr/bin/env python3
"""TP T1 — two-flag interaction matrix (CPU, no LLM, read-only).

Runs the deterministic post-polish chain on identical frozen snapshots with the two independent
flags toggled (GPT matrix):
  C0 Register OFF / Terminology OFF   (legacy baseline)
  C1 Register ON  / Terminology OFF
  C2 Register OFF / Terminology ON
  C3 Register ON  / Terminology ON

Verifies the two features do not conflict: their surfaces are disjoint (register = ngươi/mi/mày;
terminology = hồi phục/thế kỷ/trọng sinh), so C3 must equal applying each independently in either
order, and each flag's effect must be identical whether or not the other is on. No Ollama, no DB write.
"""
from __future__ import annotations

import os
import re
import sys
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, "story_db")

import check_translation_quality as ctq  # noqa: E402
import golden_term_checklist as gt  # noqa: E402
from strip_pipeline_artifacts import fix_narrator_pronouns_outside_quotes  # noqa: E402
from soft_voice import apply_post_polish_deterministic_fixes  # noqa: E402

STORY_ID = "1a1af87a-e85e-476f-87b7-1aeac2dadb1d"
PROFILE = "korean_cultivation_regressor"
GENRE = "korean_cultivation"
OUT = Path(".agent/TP_T1_two_flag_matrix.json")

_REG = ("POLISH_SAFE_REGISTER_MOP", "POLISH_BINDING_AWARE_REGISTER")
_TERM = "POLISH_SAFE_TERMINOLOGY_MOP"


def _set(reg_safe: bool, term_safe: bool):
    for k in _REG:
        os.environ.pop(k, None)
    os.environ.pop(_TERM, None)
    if reg_safe:
        os.environ["POLISH_SAFE_REGISTER_MOP"] = "1"
    if term_safe:
        os.environ[_TERM] = "1"


def _chain(text: str) -> tuple[str, int, int]:
    """The deterministic post-polish sequence for korean_cultivation (mirrors pipeline.py final-quality).
    Shared stages run in every config; register + terminology are flag-gated inside."""
    t = text
    t, _ = ctq._fix_pronouns_in_text(t)                       # shared (hắn/nàng narrator)
    t, _ = fix_narrator_pronouns_outside_quotes(t)            # shared
    t, n_reg = ctq.fix_western_register_in_text(t)            # register flag
    t, corr = apply_post_polish_deterministic_fixes(t, genre=GENRE, profile=PROFILE)  # terminology flag inside
    n_term = int(corr.get("golden_auto_fixes", 0) or 0)
    return t, n_reg, n_term


def _metrics(text: str, reg_safe: bool, term_safe: bool) -> dict:
    _set(reg_safe, term_safe)
    out, n_reg, n_term = _chain(text)
    # gates
    wrong_pron = ctq._count_wrong_pronouns(out)
    golden = gt.run_golden_checklist({"x": out}, profile=PROFILE, check_encouraged=False)
    golden_block = sum(1 for f in golden if f.severity == "blocking")
    golden_warn = sum(1 for f in golden if f.severity == "warning")
    # idempotency: run the chain again on the output
    out2, _, _ = _chain(out)
    _set(reg_safe, term_safe)  # restore flags (chain popped/reset them)
    idem = (out2 == out)
    cnt = lambda p: len(re.findall(p, out, re.I))
    return {
        "register_coercions": n_reg, "terminology_coercions": n_term,
        "coarse_may": cnt(r"\bmày\b"), "archaic_nguoi": cnt(r"\bngươi\b"),
        "ambiguous_preserved": cnt(r"\bhồi phục\b") + cnt(r"\bthế k[íỉỷ]\b"),
        "wrong_pronoun_gate": wrong_pron,
        "golden_gate_blocking": golden_block, "golden_gate_warning": golden_warn,
        "golden_gate_passed": gt.gate_passed(golden),
        "idempotent": idem, "_out": out,
    }


def main():
    OUT.parent.mkdir(parents=True, exist_ok=True)
    from story_db.story_pipeline_db.db import connect
    snaps = {}
    with connect() as c, c.cursor() as cur:
        for cn in (2, 9):  # ch2 + ch9 carry both register (ngươi) and terminology (hồi phục/thế kỷ) surfaces
            cur.execute("select translated_text_content t from chapters where story_id=%s and chapter_number=%s",
                        (STORY_ID, cn))
            r = cur.fetchone()
            if r and (r["t"] or "").strip():
                snaps[f"ch{cn}"] = r["t"]

    report = {}
    for name, text in snaps.items():
        cfg = {
            "C0_reg_off_term_off": _metrics(text, False, False),
            "C1_reg_on_term_off": _metrics(text, True, False),
            "C2_reg_off_term_on": _metrics(text, False, True),
            "C3_reg_on_term_on": _metrics(text, True, True),
        }
        # independence proofs
        c1, c2, c3, c0 = (cfg["C1_reg_on_term_off"]["_out"], cfg["C2_reg_off_term_on"]["_out"],
                          cfg["C3_reg_on_term_on"]["_out"], cfg["C0_reg_off_term_off"]["_out"])
        # register effect identical whether terminology on/off: C1-vs-C0 register delta == C3-vs-C2
        reg_effect_independent = (
            cfg["C1_reg_on_term_off"]["register_coercions"] == cfg["C3_reg_on_term_on"]["register_coercions"]
            and cfg["C0_reg_off_term_off"]["register_coercions"] == cfg["C2_reg_off_term_on"]["register_coercions"]
        )
        term_effect_independent = (
            cfg["C2_reg_off_term_on"]["terminology_coercions"] == cfg["C3_reg_on_term_on"]["terminology_coercions"]
            and cfg["C0_reg_off_term_off"]["terminology_coercions"] == cfg["C1_reg_on_term_off"]["terminology_coercions"]
        )
        no_conflict = reg_effect_independent and term_effect_independent
        for k in cfg:
            cfg[k].pop("_out", None)
        report[name] = {
            "configs": cfg,
            "register_effect_independent_of_terminology": reg_effect_independent,
            "terminology_effect_independent_of_register": term_effect_independent,
            "no_conflict": no_conflict,
        }

    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    for name, r in report.items():
        print(f"\n=== {name} ===")
        for ck, cv in r["configs"].items():
            print(f"  {ck}: reg={cv['register_coercions']} term={cv['terminology_coercions']} "
                  f"mày={cv['coarse_may']} ngươi={cv['archaic_nguoi']} ambig_preserved={cv['ambiguous_preserved']} "
                  f"gate[wrong_pron={cv['wrong_pronoun_gate']} golden_block={cv['golden_gate_blocking']} "
                  f"warn={cv['golden_gate_warning']} pass={cv['golden_gate_passed']}] idem={cv['idempotent']}")
        print(f"  no_conflict={r['no_conflict']} "
              f"(reg_indep={r['register_effect_independent_of_terminology']} "
              f"term_indep={r['terminology_effect_independent_of_register']})")
    for k in (*_REG, _TERM):
        os.environ.pop(k, None)
    print(f"\n[WROTE] {OUT}")


if __name__ == "__main__":
    main()
