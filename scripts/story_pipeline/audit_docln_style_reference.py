#!/usr/bin/env python3
"""Audit DocLN-style reference coverage vs soft_voice + korean_cultivation seed.

Does NOT download DocLN chapter text. Uses curated local pack:
  story_data/seed_glossaries/regressor_docln_style_reference.json

Usage:
  viterbox/venv/bin/python scripts/story_pipeline/audit_docln_style_reference.py
  viterbox/venv/bin/python scripts/story_pipeline/audit_docln_style_reference.py --sample-text /tmp/x.txt
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = Path(__file__).resolve().parent
for path in (ROOT, SCRIPT_DIR):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from soft_voice import (  # noqa: E402
    apply_post_polish_deterministic_fixes,
    load_docln_style_reference,
    load_soft_voice_pack,
    soft_prompt_rules_block,
    soft_voice_quality_issues,
)

GLOSSARY_PATH = ROOT / "story_data" / "seed_glossaries" / "korean_cultivation.json"


def _glossary_surfaces() -> set[str]:
    if not GLOSSARY_PATH.is_file():
        return set()
    data = json.loads(GLOSSARY_PATH.read_text(encoding="utf-8"))
    out: set[str] = set()
    for entry in data:
        can = str(entry.get("canonical_vi") or "").strip()
        if can:
            out.add(can.casefold())
        for v in entry.get("variants") or []:
            if str(v).strip():
                out.add(str(v).strip().casefold())
        for w in entry.get("wrong_translations") or []:
            if str(w).strip():
                out.add(str(w).strip().casefold())
        for s in entry.get("source_terms") or []:
            if str(s).strip():
                out.add(str(s).strip().casefold())
    return out


def _soft_from_surfaces() -> set[str]:
    pack = load_soft_voice_pack()
    out: set[str] = set()
    for item in pack.get("surface_fixes") or []:
        for key in ("from", "to"):
            val = str(item.get(key) or "").strip()
            if val:
                out.add(val.casefold())
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--sample-text",
        default="",
        help="Optional polished sample to mop + soft-voice issue report.",
    )
    args = parser.parse_args(argv)

    load_soft_voice_pack.cache_clear()
    load_docln_style_reference.cache_clear()

    ref = load_docln_style_reference()
    if not ref:
        print("[FAIL] missing regressor_docln_style_reference.json")
        return 1

    gloss = _glossary_surfaces()
    soft = _soft_from_surfaces()
    print(f"DocLN reference v{ref.get('version')}  soft_voice pack v{load_soft_voice_pack().get('version')}")
    print(f"arcs={len(ref.get('arcs') or [])} immortal_realms={len(ref.get('cultivation_realms_immortal') or [])} martial={len(ref.get('martial_realms') or [])}")
    print(f"conflicts documented={len(ref.get('conflicts_with_betterbox') or [])}")

    missing: list[str] = []
    covered: list[str] = []
    for row in (ref.get("cultivation_realms_immortal") or []) + (ref.get("martial_realms") or []):
        vi = str(row.get("vi") or "").strip()
        if not vi:
            continue
        aliases = [vi] + [str(a) for a in (row.get("alias_vi") or []) if str(a).strip()]
        hit = any(a.casefold() in gloss or a.casefold() in soft for a in aliases)
        if hit:
            covered.append(vi)
        else:
            missing.append(vi)

    print(f"\nRealm/term coverage: {len(covered)} covered, {len(missing)} missing in seed/soft")
    if missing:
        print("  Missing (add to korean_cultivation.json or soft_voice when needed):")
        for m in missing:
            print(f"    - {m}")

    rules = soft_prompt_rules_block("korean_cultivation")
    print(f"\nPrompt rules chars={len(rules)} (includes DocLN merge: {'DocLN-style' in rules})")

    if args.sample_text:
        text = Path(args.sample_text).expanduser().read_text(encoding="utf-8")
        mopped, corr = apply_post_polish_deterministic_fixes(text, genre="korean_cultivation")
        issues = soft_voice_quality_issues(mopped, genre="korean_cultivation")
        print(f"\nSample mop corrections={len(corr)} leftover_issues={issues[:8]}")

    # Style principles reminder
    print("\nStyle principles (reference only):")
    for p in (ref.get("style_principles") or [])[:4]:
        print(f"  • {p}")

    # Exit 0 even with missing — audit is informational; missing high-arc realms expected.
    if missing:
        print("\n[WARN] some realms not in seed yet — OK for late-arc terms")
    else:
        print("\n[OK] all reference realms have a seed/soft surface")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
