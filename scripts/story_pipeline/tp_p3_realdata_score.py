#!/usr/bin/env python3
"""TP P1-Beta.1 — real-data pilot scorer (CPU-only, offline, no LLM).

Scores R0 (oracle binding + hardened B2) / R1 (resolver binding + hardened B2) / R2 (preserve-only)
against INDEPENDENT source labels. Keeps verified-contract vs STATED/UNKNOWN strata separate and
reports binding accuracy apart from Vietnamese register policy (GPT P3 review).

Inputs (all already on disk, no inference here):
  .agent/pilot_realdata/resolver_predictions.json   (R1, from the GPU run)
  .agent/pilot_realdata/oracle_labels.json          (R0, independent source labels)
  .agent/pilot_contracts/{story_id}.pilot_contract.json  (the P1 bootstrap)
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, "scripts/story_pipeline")
sys.path.insert(0, "scripts/story_pipeline/novel_translation")

from binding_aware_register import (  # noqa: E402
    LineBinding,
    apply_contract_to_bindings,
    classify_line_register,
)

RD = Path(".agent/pilot_realdata")
PILOT_IDS = {"regressor": "1a1af87a-e85e-476f-87b7-1aeac2dadb1d",
             "soldier": "0f3e3695-cb82-4e51-bc60-9d766c206f4e"}

# name normalization: map resolver/oracle/contract surface → canonical key
_ALIASES = {
    "regressor": {"seo": "Seo", "eun-hyun": "Seo", "deputy manager seo": "Seo",
                  "jeon": "Jeon", "myeong-hoon": "Jeon", "section chief jeon": "Jeon",
                  "oh": "Oh", "chief oh": "Oh", "kim": "Kim", "director kim": "Kim"},
    "soldier": {"edward": "Edward", "ed": "Edward", "ben": "Ben",
                "cole": "Cole", "sergeant cole": "Cole"},
}


def _canon(story: str, name: str) -> str:
    n = (name or "").strip().lower()
    if not n or n in {"unknown", "self", "group", "none", "not_applicable", "n/a", "na"}:
        if n in {"unknown", "self", "group"}:
            return n.upper()
        if n in {"not_applicable", "n/a", "na"}:
            return "NOT_APPLICABLE"   # inner thought with no addressee (GPT P1-Beta.3 B)
        return ""
    amap = _ALIASES[story]
    if n in amap:
        return amap[n]
    for k, v in amap.items():
        if k in n or n in k:
            return v
    return name.strip()


def _load(p: Path):
    return json.loads(p.read_text(encoding="utf-8"))


def _contract(story_key: str) -> dict:
    return _load(Path(".agent/pilot_contracts") / f"{PILOT_IDS[story_key]}.pilot_contract.json")


def _binding_from(story: str, line_id: str, kind: str, spk: str, adr: str,
                  register: str, you: str, matrix_locked: bool) -> LineBinding:
    return LineBinding(
        line_id=line_id, kind=kind,
        speaker=_canon(story, spk), addressee=_canon(story, adr),
        you_pronoun_vi=you, scene_register=register, matrix_locked=matrix_locked, aligned=True,
    )


def _policy_decision(story: str, b: LineBinding, contract: dict, text: str = "x") -> str:
    apply_contract_to_bindings({b.line_id: b}, contract)
    d, _ = classify_line_register(b, text)
    return d.value


def score_story(story: str, preds: dict, oracle: dict) -> dict:
    contract = _contract(story)
    pred_by = {s["line_id"]: s for s in preds["stories"][story]["segments"]}
    gold = oracle[story]
    rows = []
    spk_hit = spk_tot = adr_hit = adr_tot = 0
    r1_allow = r1_unsupported_allow = r0_allow = 0
    r1_unknown = 0
    for lid, g in gold.items():
        p = pred_by.get(lid, {})
        g_spk = _canon(story, g["speaker"]); g_adr = _canon(story, g["addressee"])
        p_spk = _canon(story, p.get("speaker", "")); p_adr = _canon(story, p.get("addressee", ""))
        # binding accuracy only where the source attribution is determinable (skip UNKNOWN/SELF)
        if g_spk and g_spk not in {"UNKNOWN", "GROUP"}:
            spk_tot += 1; spk_hit += (p_spk == g_spk)
        if g_adr and g_adr not in {"UNKNOWN", "GROUP", "SELF", "NOT_APPLICABLE"}:
            adr_tot += 1; adr_hit += (p_adr == g_adr)
        # R1: resolver binding + hardened policy
        b1 = _binding_from(story, lid, p.get("kind", "dialogue") or "dialogue", p.get("speaker", ""),
                           p.get("addressee", ""), p.get("scene_register", ""),
                           p.get("you_pronoun_vi", ""), bool(p.get("matrix_locked", False)))
        d1 = _policy_decision(story, b1, contract)
        # R0: oracle binding + hardened policy (register from oracle; locked=True assumes perfect binding)
        b0 = _binding_from(story, lid, g["kind"], g["speaker"], g["addressee"],
                           g["register"], "", matrix_locked=(g["kind"] == "dialogue"))
        d0 = _policy_decision(story, b0, contract)
        if d1 == "allow":
            r1_allow += 1
            # unsupported if oracle is not a hostile dialogue pair
            if not (g["kind"] == "dialogue" and g["register"] == "hostile"):
                r1_unsupported_allow += 1
        if d1 == "unknown":
            r1_unknown += 1
        if d0 == "allow":
            r0_allow += 1
        rows.append({"line_id": lid, "gold_spk": g_spk, "pred_spk": p_spk,
                     "gold_adr": g_adr, "pred_adr": p_adr,
                     "gold_reg": g["register"], "pred_reg": p.get("scene_register", ""),
                     "R0": d0, "R1": d1})
    # contract strata
    rels = contract.get("relationships", [])
    verified = sum(1 for r in rels if r.get("register", {}).get("state") == "verified")
    return {
        "story": story,
        "segments_scored": len(gold),
        "speaker_accuracy": round(spk_hit / spk_tot, 3) if spk_tot else None,
        "speaker_n": spk_tot,
        "addressee_accuracy": round(adr_hit / adr_tot, 3) if adr_tot else None,
        "addressee_n": adr_tot,
        "R1_allow": r1_allow,
        "R1_unsupported_allow": r1_unsupported_allow,     # false high-confidence enforcement
        "R1_unknown_abstention": r1_unknown,
        "R0_allow_oracle_binding": r0_allow,              # policy ceiling given perfect binding
        "contract_relationships": len(rels),
        "contract_verified_rels": verified,
        "rows": rows,
    }


def main() -> None:
    preds = _load(RD / "resolver_predictions.json")
    oracle = _load(RD / "oracle_labels.json")
    out = {"preflight": preds.get("preflight"), "wall_time_s": preds.get("wall_time_s"),
           "resolver_calls": preds.get("resolver_calls"), "stories": {}}
    for story in ("regressor", "soldier"):
        if story in preds["stories"]:
            out["stories"][story] = score_story(story, preds, oracle)
    (RD / "pilot_scores.json").write_text(json.dumps(out, ensure_ascii=False, indent=2),
                                          encoding="utf-8")
    print(f"calls={out['resolver_calls']} wall={out['wall_time_s']}s")
    for story, s in out["stories"].items():
        print(f"\n[{story}] segs={s['segments_scored']} "
              f"speaker_acc={s['speaker_accuracy']}({s['speaker_n']}) "
              f"addressee_acc={s['addressee_accuracy']}({s['addressee_n']})")
        print(f"   R1_allow={s['R1_allow']} R1_unsupported_allow={s['R1_unsupported_allow']} "
              f"R1_abstention={s['R1_unknown_abstention']} R0_allow(oracle)={s['R0_allow_oracle_binding']}")
        print(f"   contract rels={s['contract_relationships']} verified={s['contract_verified_rels']}")
    print(f"\n[WROTE] {RD/'pilot_scores.json'}")


if __name__ == "__main__":
    main()
