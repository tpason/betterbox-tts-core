#!/usr/bin/env python3
"""TP P1-Beta.3 Track B — offline POV/continuity audit over FROZEN C0/C1 (CPU-only, no GPU/DB).

Two parts (GPT P3 Track B):
  1. FAILURE-MODE AUDIT: categorize each speaker error in C0/C1 vs the independent oracle labels into
     {vocative_confusion, pov_inner_thought, speaker_continuity, other}.
  2. VALIDATOR EFFECT: apply the OFF-default POV/continuity validator (tp_p3_binding_validator) to the
     frozen C0 and C1 predictions and report speaker-accuracy BEFORE/AFTER plus per-rule
     improvements AND regressions (GPT: report both, separate model error from scoring convention).

No model calls. No DB writes. Reads only on-disk frozen artifacts.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, "scripts/story_pipeline")
from tp_p3_binding_validator import validate_segments, _is_inner_thought, _bare_vocative_target  # noqa

RD = Path(".agent/pilot_realdata")
# POV (verified first-person MC) + canonical candidate surfaces per story
POV = {"regressor": "Seo", "soldier": "Edward"}
CANDIDATES = {
    "regressor": {"deputy manager seo": "Seo", "seo": "Seo", "section chief jeon": "Jeon",
                  "jeon": "Jeon", "chief oh": "Oh", "oh": "Oh", "director kim": "Kim", "kim": "Kim"},
    "soldier": {"edward": "Edward", "ed": "Edward", "ben": "Ben", "sergeant cole": "Cole",
                "cole": "Cole"},
}
POV_NAMES = {"regressor": {"seo", "deputy manager seo", "eun-hyun"},
             "soldier": {"edward", "ed"}}


def _canon_fn():
    import importlib.util
    spec = importlib.util.spec_from_file_location("sc", "scripts/story_pipeline/tp_p3_realdata_score.py")
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m._canon


def _speaker_acc(story, segments, oracle, canon):
    gold = oracle[story]
    by = {s["line_id"]: s for s in segments}
    hit = tot = 0
    correct = {}
    for lid, g in gold.items():
        gs = canon(story, g["speaker"])
        if not gs or gs in {"UNKNOWN", "GROUP"}:
            continue
        ps = canon(story, by.get(lid, {}).get("speaker", ""))
        tot += 1; ok = (ps == gs); hit += ok
        correct[lid] = ok
    return (round(hit / tot, 3) if tot else None), tot, correct


def _classify_errors(story, segments, oracle, canon):
    gold = oracle[story]
    by = {s["line_id"]: s for s in segments}
    buckets = {"vocative_confusion": [], "pov_inner_thought": [], "speaker_continuity": [], "other": []}
    for lid, g in gold.items():
        gs = canon(story, g["speaker"])
        if not gs or gs in {"UNKNOWN", "GROUP"}:
            continue
        seg = by.get(lid, {})
        ps = canon(story, seg.get("speaker", ""))
        if ps == gs:
            continue
        if g["kind"] == "inner_thought":
            buckets["pov_inner_thought"].append(lid)
        elif _bare_vocative_target(seg, CANDIDATES[story]):
            buckets["vocative_confusion"].append(lid)
        else:
            # continuity if the previous labeled dialogue had the same gold speaker
            buckets["speaker_continuity" if _prev_same_speaker(gold, lid, gs) else "other"].append(lid)
    return buckets


def _prev_same_speaker(gold, lid, gs):
    keys = list(gold.keys())
    try:
        idx = keys.index(lid)
    except ValueError:
        return False
    for j in range(idx - 1, -1, -1):
        g2 = gold[keys[j]]
        if g2["kind"] == "dialogue":
            return g2["speaker"] == gs
    return False


def _apply_validator(story, segments):
    return validate_segments(segments, POV_NAMES[story], POV[story], CANDIDATES[story],
                             enabled=True)["segments"]


def audit():
    canon = _canon_fn()
    oracle = json.loads((RD / "oracle_labels.json").read_text(encoding="utf-8"))
    c0 = json.loads((RD / "resolver_predictions.json").read_text(encoding="utf-8"))
    c1 = json.loads((RD / "c1_predictions.json").read_text(encoding="utf-8"))
    out = {"_note": "Offline audit; validator is OFF by default and NOT in the runtime resolver.",
           "stories": {}}
    for story in ("regressor", "soldier"):
        segs0 = c0["stories"][story]["segments"]
        segs1 = c1["stories"][story]["segments"]
        acc0, n0, corr0 = _speaker_acc(story, segs0, oracle, canon)
        acc1, n1, corr1 = _speaker_acc(story, segs1, oracle, canon)
        # validator applied to C1 (and C0 for reference)
        v1 = _apply_validator(story, segs1)
        accv1, _, corrv1 = _speaker_acc(story, v1, oracle, canon)
        v0 = _apply_validator(story, segs0)
        accv0, _, corrv0 = _speaker_acc(story, v0, oracle, canon)
        imp = [l for l in corr1 if not corr1[l] and corrv1.get(l)]
        reg = [l for l in corr1 if corr1[l] and not corrv1.get(l)]
        out["stories"][story] = {
            "speaker_n": n1,
            "C0_speaker_acc": acc0, "C1_speaker_acc": acc1,
            "C1_error_modes": _classify_errors(story, segs1, oracle, canon),
            "C0_error_modes": _classify_errors(story, segs0, oracle, canon),
            "validator_on_C1_speaker_acc": accv1,
            "validator_on_C0_speaker_acc": accv0,
            "validator_C1_improved": imp,
            "validator_C1_regressed": reg,
            "validator_changes_C1": validate_segments(
                segs1, POV_NAMES[story], POV[story], CANDIDATES[story], enabled=True)["changes"],
        }
    (RD / "pov_continuity_audit.json").write_text(json.dumps(out, ensure_ascii=False, indent=2),
                                                  encoding="utf-8")
    for story, s in out["stories"].items():
        print(f"\n[{story}] speaker_n={s['speaker_n']} "
              f"C0={s['C0_speaker_acc']} C1={s['C1_speaker_acc']} "
              f"→ validator(C1)={s['validator_on_C1_speaker_acc']} validator(C0)={s['validator_on_C0_speaker_acc']}")
        em = s["C1_error_modes"]
        print(f"   C1 error modes: vocative={len(em['vocative_confusion'])} "
              f"pov_inner_thought={len(em['pov_inner_thought'])} "
              f"continuity={len(em['speaker_continuity'])} other={len(em['other'])}")
        print(f"   validator on C1: improved={len(s['validator_C1_improved'])} "
              f"regressed={len(s['validator_C1_regressed'])}")
    print(f"\n[WROTE] {RD/'pov_continuity_audit.json'}")


if __name__ == "__main__":
    audit()
