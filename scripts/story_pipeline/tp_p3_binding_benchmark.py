#!/usr/bin/env python3
"""TP P1-Beta.1 — P3 offline benchmark (CPU-only, deterministic, no LLM).

Compares three register-mop variants and reports the coverage family SEPARATELY (GPT P3 review:
"clarify the coverage denominator; separate decision coverage, correction recall, final
correctness and abstention"):

  B0  legacy mop            fix_western_register_in_text, flag OFF (blind coarsening)
  B1  preserve-only (P1A2)  POLISH_SAFE_REGISTER_MOP=1 (never coarsens)
  B2  binding-aware (P1B.1) apply_binding_aware_register via the contract-enriched sidecar

Fixture is SYNTHETIC and hand-labeled (independent of the char-map/seed parser — it tests the
decision POLICY, not parser fidelity). It includes GPT's adversarial controls: wrong speaker
despite matrix_locked, reversed roles, hostile-with-non-mày contract pronoun, STATED cannot
enforce, mixed/unaligned, stale binding, duplicate alias.

Writes .agent/TP_P1BETA1_P3_BENCHMARK.json.
"""
from __future__ import annotations

import importlib
import json
import os
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, "scripts/story_pipeline")
sys.path.insert(0, "scripts/story_pipeline/novel_translation")

from binding_aware_register import (  # noqa: E402
    LineBinding,
    apply_binding_aware_register,
)

_ROUGH = re.compile(r"(?<!\w)(?:mày|tao|chúng\s+mày)(?!\w)", re.IGNORECASE)


def _rough(t: str) -> int:
    return len(_ROUGH.findall(t))


def Bd(**kw) -> LineBinding:
    return LineBinding(line_id=kw.pop("line_id", "x"), **kw)


VERIFIED_HOSTILE = dict(kind="dialogue", speaker="A", addressee="B", scene_register="hostile",
                        matrix_locked=True, contract_state="verified", contract_register="hostile")

# Each case: (id, text, binding|None, gold_final, gold_decision, category)
FIXTURE = [
    # ---- legit cases ----
    ("n1", "Ngươi là kẻ cuối cùng hắn còn tin.",
     Bd(kind="narration"), "Ngươi là kẻ cuối cùng hắn còn tin.", "unknown", "narration"),
    ("h1", "Ta sẽ giết ngươi, đồ phản bội!",
     Bd(**VERIFIED_HOSTILE, you_pronoun_vi="mày"),
     "Ta sẽ giết mày, đồ phản bội!", "allow", "hostile_verified_coarse"),
    ("h2", "Ta thề các ngươi chết chắc rồi!",
     Bd(**VERIFIED_HOSTILE, you_pronoun_vi="mày"),
     "Ta thề chúng mày chết chắc rồi!", "allow", "hostile_plural_coarse"),
    ("ne1", "Ngươi có khỏe không?",
     Bd(kind="dialogue", speaker="S", addressee="E", scene_register="neutral",
        matrix_locked=True, contract_state="verified", contract_register="neutral",
        you_pronoun_vi="ngươi"),
     "Ngươi có khỏe không?", "unknown", "neutral_bound"),
    ("nm1", "Ta khinh ngươi.",
     Bd(**VERIFIED_HOSTILE, you_pronoun_vi="ngươi"),
     "Ta khinh ngươi.", "allow", "hostile_non_may_pronoun"),       # hostile but keeps ngươi
    ("nm2", "Ta khinh ngươi và các ngươi.",
     Bd(**VERIFIED_HOSTILE, you_pronoun_vi="ông"),
     "Ta khinh ông và các ông.", "allow", "hostile_formal_pronoun"),  # exact non-coarse form
    ("pm1", "Mày chết chắc!",
     Bd(**VERIFIED_HOSTILE, you_pronoun_vi="mày"),
     "Mày chết chắc!", "allow", "preexisting_may_hostile"),
    # ---- adversarial controls (GPT) ----
    ("adv_ws", "Ngươi ổn chứ?",   # resolver says hostile+locked, but matched pair is intimate
     Bd(kind="dialogue", speaker="A", addressee="B", scene_register="hostile", matrix_locked=True,
        contract_state="verified", contract_register="intimate", you_pronoun_vi="cậu"),
     "Ngươi ổn chứ?", "unknown", "adversarial_wrong_speaker"),       # register_conflict → preserve
    ("adv_rev", "Ta cảm ơn ngươi.",   # reversed roles → matched pair formal, not hostile
     Bd(kind="dialogue", speaker="B", addressee="A", scene_register="hostile", matrix_locked=True,
        contract_state="verified", contract_register="formal", you_pronoun_vi="ngài"),
     "Ta cảm ơn ngươi.", "unknown", "adversarial_reversed_roles"),
    ("adv_stated", "Ta giết ngươi.",   # hostile+locked but contract only STATED
     Bd(kind="dialogue", speaker="A", addressee="B", scene_register="hostile", matrix_locked=True,
        contract_state="stated", contract_register="hostile", you_pronoun_vi="mày"),
     "Ta giết ngươi.", "unknown", "adversarial_stated_no_enforce"),
    ("adv_notarget", "Ta giết ngươi.",   # verified hostile but no contract address pronoun
     Bd(**VERIFIED_HOSTILE, you_pronoun_vi=""),
     "Ta giết ngươi.", "unknown", "adversarial_no_target_pronoun"),
    ("adv_mixed", "Hắn gầm lên: Ta giết ngươi!",   # mixed narration+dialogue → unaligned
     Bd(**VERIFIED_HOSTILE, you_pronoun_vi="mày", aligned=False),
     "Hắn gầm lên: Ta giết ngươi!", "unknown", "adversarial_mixed_unaligned"),
    ("adv_stale", "Ngươi đi trước đi.",   # stale/no binding (resolver skipped)
     None, "Ngươi đi trước đi.", "unknown", "adversarial_stale_no_binding"),
    ("adv_dupalias", "Ta hạ ngươi.",   # duplicate/ambiguous alias → unaligned
     Bd(**VERIFIED_HOSTILE, you_pronoun_vi="mày", aligned=False),
     "Ta hạ ngươi.", "unknown", "adversarial_duplicate_alias"),
    ("adv_may_narr", "Hắn biết mày đã sai.",   # pre-existing mày in narration → REJECT preserve
     Bd(kind="narration"), "Hắn biết mày đã sai.", "reject", "adversarial_may_in_narration"),
]


def _run_b2(text: str, binding: LineBinding | None) -> tuple[str, str]:
    bmap = {"x": binding} if binding is not None else {}
    out, st = apply_binding_aware_register([{"line_id": "x", "text_vi": text}], bmap)
    dec = "allow" if st.allow > 0 else ("reject" if st.reject > 0 else "unknown")
    return out[0]["text_vi"], dec


def _run_legacy(text: str, safe: bool) -> str:
    os.environ.pop("POLISH_BINDING_AWARE_REGISTER", None)
    if safe:
        os.environ["POLISH_SAFE_REGISTER_MOP"] = "1"
    else:
        os.environ.pop("POLISH_SAFE_REGISTER_MOP", None)
    import genre_prompts
    import check_translation_quality as ctq
    importlib.reload(genre_prompts)
    importlib.reload(ctq)
    out, _ = ctq.fix_western_register_in_text(text)
    return out


def score(variant: str) -> dict:
    total = len(FIXTURE)
    n_need = sum(1 for c in FIXTURE if c[3] != c[1])   # gold_final differs from source
    decision_correct = final_correct = corrected = false_coarse = false_binding = 0
    false_repairs = unknown_ct = 0
    t0 = time.monotonic()
    for lid, text, binding, gold_final, gold_dec, cat in FIXTURE:
        if variant == "B0":
            final = _run_legacy(text, safe=False)
        elif variant == "B1":
            final = _run_legacy(text, safe=True)
        else:
            final, dec = _run_b2(text, binding)
            if dec == gold_dec:
                decision_correct += 1
            if dec == "unknown":
                unknown_ct += 1
            if dec == "allow" and gold_dec != "allow":
                false_binding += 1              # ALLOW fired on an adversarial line
            if final != text and gold_final == text and _rough(final) <= _rough(gold_final):
                false_repairs += 1              # changed a preserve-line (non-coarse)
        if final == gold_final:
            final_correct += 1
            if text != gold_final:
                corrected += 1                  # needed change and got it right
        if _rough(final) > _rough(gold_final):
            false_coarse += 1                   # coarse introduced vs the oracle
    dt = (time.monotonic() - t0) * 1000
    return {
        "variant": variant,
        "total": total,
        # coverage family, reported SEPARATELY (GPT)
        "decision_accuracy": round(decision_correct / total, 3) if variant == "B2" else None,
        "correction_recall": round(corrected / n_need, 3) if n_need else None,
        "final_correctness": round(final_correct / total, 3),
        "abstention_rate": round(unknown_ct / total, 3) if variant == "B2" else None,
        # safety
        "false_coarse": false_coarse,
        "false_binding": false_binding if variant == "B2" else None,
        "false_repairs": false_repairs if variant == "B2" else None,
        "ms": round(dt, 2),
    }


def main() -> None:
    results = [score(v) for v in ("B0", "B1", "B2")]
    os.environ.pop("POLISH_SAFE_REGISTER_MOP", None)
    out = Path(".agent/TP_P1BETA1_P3_BENCHMARK.json")
    n_need = sum(1 for c in FIXTURE if c[3] != c[1])
    n_adv = sum(1 for c in FIXTURE if c[5].startswith("adversarial"))
    out.write_text(json.dumps({
        "fixture_size": len(FIXTURE),
        "lines_needing_correction": n_need,
        "adversarial_controls": n_adv,
        "note": "Synthetic hand-labeled fixture; tests decision POLICY, not parser fidelity. "
                "Coverage family reported separately.",
        "results": results,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    cols = ("variant", "final_correctness", "correction_recall", "decision_accuracy",
            "abstention_rate", "false_coarse", "false_binding", "false_repairs")
    print(" ".join(f"{c:>17}" for c in cols))
    for r in results:
        print(" ".join(f"{str(r.get(c)):>17}" for c in cols))
    print(f"\nfixture={len(FIXTURE)}  needing_correction={n_need}  adversarial={n_adv}")
    print(f"[WROTE] {out}")


if __name__ == "__main__":
    main()
