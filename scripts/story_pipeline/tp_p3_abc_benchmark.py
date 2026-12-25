#!/usr/bin/env python3
"""TP P1-Beta.3 (post-review) — A0/A1/A2 attribution benchmark (CPU-only replay, no GPU/DB).

GPT P1-Beta.3 adjustment A: do NOT attribute the combined change to the validator. Score three
distinct profiles on the SAME frozen source + SAME independent oracle labels:

  A0  = original baseline resolver            (frozen resolver_predictions.json / no identity context)
  A1  = resolver + identity context           (frozen c1_predictions.json)
  A2  = A1 predictions + POV/continuity validator (deterministic replay of the OFF-default validator)

Report:
  A1 − A0 = context uplift
  A2 − A1 = validator uplift

All CPU replay on the existing frozen dataset — no Ollama. Speaker / addressee / joint-pair accuracy
use the predefined determinable denominators (skip UNKNOWN/GROUP for speaker; also SELF/NOT_APPLICABLE
for addressee). Writes abc_benchmark.json.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, "scripts/story_pipeline")
from tp_p3_binding_validator import validate_segments  # noqa
from tp_p3_pov_continuity_audit import POV, POV_NAMES, CANDIDATES, _canon_fn  # noqa

RD = Path(".agent/pilot_realdata")
_SKIP_SPK = {"", "UNKNOWN", "GROUP"}
_SKIP_ADR = {"", "UNKNOWN", "GROUP", "SELF", "NOT_APPLICABLE"}


def _score(story, segments, oracle, canon):
    gold = oracle[story]
    by = {s["line_id"]: s for s in segments}
    sh = st = ah = at = jh = jt = 0
    for lid, g in gold.items():
        gs = canon(story, g["speaker"]); ga = canon(story, g["addressee"])
        ps = canon(story, by.get(lid, {}).get("speaker", "")); pa = canon(story, by.get(lid, {}).get("addressee", ""))
        spk_det = gs not in _SKIP_SPK
        adr_det = ga not in _SKIP_ADR
        if spk_det:
            st += 1; sh += (ps == gs)
        if adr_det:
            at += 1; ah += (pa == ga)
        if spk_det and adr_det:            # joint pair = both determinable endpoints correct
            jt += 1; jh += (ps == gs and pa == ga)
    return {"speaker_acc": round(sh / st, 3) if st else None, "speaker_n": st,
            "addressee_acc": round(ah / at, 3) if at else None, "addressee_n": at,
            "joint_acc": round(jh / jt, 3) if jt else None, "joint_n": jt}


def _delta(a, b, key):
    if a[key] is None or b[key] is None:
        return None
    return round(b[key] - a[key], 3)


def run():
    canon = _canon_fn()
    oracle = json.loads((RD / "oracle_labels.json").read_text(encoding="utf-8"))
    c0 = json.loads((RD / "resolver_predictions.json").read_text(encoding="utf-8"))
    c1 = json.loads((RD / "c1_predictions.json").read_text(encoding="utf-8"))
    out = {"_note": "A0/A1/A2 CPU replay on the frozen benchmark. A2 = deterministic validator over A1; "
           "validator OFF by default in runtime. Accuracies are resolver attribution, NOT chapter quality.",
           "stories": {}}
    for story in ("regressor", "soldier"):
        s0 = c0["stories"][story]["segments"]
        s1 = c1["stories"][story]["segments"]
        s2 = validate_segments(s1, POV_NAMES[story], POV[story], CANDIDATES[story], enabled=True)["segments"]
        A0 = _score(story, s0, oracle, canon)
        A1 = _score(story, s1, oracle, canon)
        A2 = _score(story, s2, oracle, canon)
        out["stories"][story] = {
            "A0_baseline": A0, "A1_identity_context": A1, "A2_plus_validator": A2,
            "context_uplift_A1_minus_A0": {k: _delta(A0, A1, k) for k in ("speaker_acc", "addressee_acc", "joint_acc")},
            "validator_uplift_A2_minus_A1": {k: _delta(A1, A2, k) for k in ("speaker_acc", "addressee_acc", "joint_acc")},
        }
    (RD / "abc_benchmark.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    for story, s in out["stories"].items():
        print(f"\n[{story}]")
        for arm in ("A0_baseline", "A1_identity_context", "A2_plus_validator"):
            a = s[arm]
            print(f"   {arm:22s} speaker={a['speaker_acc']}({a['speaker_n']}) "
                  f"addressee={a['addressee_acc']}({a['addressee_n']}) joint={a['joint_acc']}({a['joint_n']})")
        cu = s["context_uplift_A1_minus_A0"]; vu = s["validator_uplift_A2_minus_A1"]
        print(f"   → context uplift (A1−A0): speaker={cu['speaker_acc']} addressee={cu['addressee_acc']} joint={cu['joint_acc']}")
        print(f"   → validator uplift (A2−A1): speaker={vu['speaker_acc']} addressee={vu['addressee_acc']} joint={vu['joint_acc']}")
    print(f"\n[WROTE] {RD/'abc_benchmark.json'}")


if __name__ == "__main__":
    run()
