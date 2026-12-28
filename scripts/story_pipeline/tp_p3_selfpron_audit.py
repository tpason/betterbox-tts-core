#!/usr/bin/env python3
"""TP P3 data-quality audit — flag impossible self-pronouns in the char-map bootstrap.

GPT P3 task: investigate ``self='mày'`` in the Seo/Jeon bootstrap. Trace raw char-map → parser →
directional relationship; distinguish (a) invalid SOURCE data, (b) parser INVERSION, (c) relationship
DIRECTION bug. This script is READ-ONLY: it flags invalid self-pronoun fields and preserves
provenance. It does NOT auto-correct and does NOT promote anything to verified.

Finding (recorded here for the report):
  Raw char-map line:   "- Xưng hô theo đối tượng: Deputy Manager Seo -> Section Chief Jeon: mày/tên kia"
  Seo's own self line: "- Tự xưng: tôi"
  The char-map's "A -> B: X/Y" is a YOU-ADDRESS pair (X and Y are both 2nd-person forms A uses for B),
  but the bootstrap parser (tp_pilot_contract_bootstrap.py: `self_you = re.split('/', pron);
  self_p = self_you[0]; you_p = self_you[1]`) assigns the FIRST token to self_pronoun. So the coarse
  you-form `mày` lands in self_pronoun. => PARSER INVERSION, not invalid source data, not a direction
  bug (direction A->B is parsed correctly; the character's own self is correctly `tôi`).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

# 2nd-person (address) forms that can never be a self-pronoun
_YOU_ONLY = {"mày", "mi", "ngươi", "các ngươi", "chúng mày", "tên kia", "cậu", "anh", "ông",
             "ngài", "bà", "cô", "em", "ngươi kia"}
# plausible self-pronouns
_SELF_OK = {"tôi", "ta", "tao", "tớ", "mình", "con", "cháu", "thần", "trẫm", "bổn", "lão phu"}

PILOT_CONTRACTS = Path(".agent/pilot_contracts")


def audit_contract(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    char_self = {}
    for c in data.get("characters", []):
        sp = c.get("self_pronoun")
        v = sp.get("value") if isinstance(sp, dict) else sp
        if v:
            char_self[c.get("character_id", "")] = v
    flags = []
    for r in data.get("relationships", []):
        sp = r.get("self_pronoun") or {}
        val = sp.get("value") if isinstance(sp, dict) else sp
        if val and val.lower() in _YOU_ONLY:
            spk = r.get("speaker", "")
            classification = "parser_inversion"
            # if the character's own self-pronoun is a valid self form, the relationship self is
            # definitely a misparse of the you-address, not invalid source
            own = char_self.get(spk, "")
            reason = (f"self='{val}' is a 2nd-person address form; speaker '{spk}' self-pronoun is "
                      f"'{own or '?'}' → first token of a you-address pair misassigned to self")
            flags.append({
                "speaker": spk, "addressee": r.get("addressee", ""),
                "invalid_self_pronoun": val,
                "speaker_own_self": own,
                "you_pronoun": (r.get("you_pronoun") or {}).get("value")
                               if isinstance(r.get("you_pronoun"), dict) else r.get("you_pronoun"),
                "classification": classification,
                "provenance": sp.get("provenance") if isinstance(sp, dict) else None,
                "action": "flag_only (no auto-correct, no promote, stays STATED)",
                "reason": reason,
            })
    return {"contract": path.name, "relationships_total": len(data.get("relationships", [])),
            "invalid_self_pronoun_flags": flags}


def main() -> None:
    out = {"_note": "READ-ONLY audit. Flags impossible self-pronouns; no mutation, no promotion.",
           "contracts": []}
    for p in sorted(PILOT_CONTRACTS.glob("*.pilot_contract.json")):
        out["contracts"].append(audit_contract(p))
    dest = Path(".agent/pilot_realdata/selfpron_audit.json")
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    total = sum(len(c["invalid_self_pronoun_flags"]) for c in out["contracts"])
    print(f"[AUDIT] contracts={len(out['contracts'])} invalid_self_pronoun_flags={total}")
    for c in out["contracts"]:
        for f in c["invalid_self_pronoun_flags"]:
            print(f"  {c['contract']}: {f['speaker']} -> {f['addressee']} "
                  f"self='{f['invalid_self_pronoun']}' (own self='{f['speaker_own_self']}') "
                  f"=> {f['classification']}")
    print(f"[WROTE] {dest}")


if __name__ == "__main__":
    sys.exit(main())
