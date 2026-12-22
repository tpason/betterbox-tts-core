#!/usr/bin/env python3
"""Phase D — audit series dictionary pack coverage for one story/genre.

Lists seed glossary + soft_voice + relation matrix entry counts and samples
missing priority surfaces. Does not write DB.

Usage:
  viterbox/venv/bin/python scripts/story_pipeline/audit_series_dictionary.py \\
    --genre korean_cultivation --story-id 1a1af87a-e85e-476f-87b7-1aeac2dadb1d
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = Path(__file__).resolve().parent
for p in (str(ROOT), str(SCRIPT_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--genre", default="korean_cultivation")
    ap.add_argument("--story-id", default="")
    ap.add_argument("--memory-dir", default="")
    args = ap.parse_args()

    from soft_voice import load_soft_voice_pack
    from story_memory import load_seed_glossary
    from relation_pronoun_matrix import merge_seed_and_override
    from entity_placeholders import load_entities

    seed = load_seed_glossary(args.genre)
    priority = [i for i in seed if i.get("priority")]
    soft = load_soft_voice_pack()
    matrix = merge_seed_and_override(
        genre=args.genre,
        story_id=args.story_id,
        memory_dir=args.memory_dir or None,
    )
    ents = load_entities(genre=args.genre, story_id=args.story_id)

    report = {
        "genre": args.genre,
        "story_id": args.story_id,
        "seed_glossary_total": len(seed),
        "seed_glossary_priority": len(priority),
        "soft_voice_keys": sorted(soft.keys()) if isinstance(soft, dict) else [],
        "relation_entries": len(matrix.entries),
        "gpt_dict_entries": len(matrix.gpt_dict),
        "entity_placeholder_candidates": len(ents),
        "sample_priority": [
            {
                "canonical": i.get("canonical_vi") or i.get("vi"),
                "sources": (i.get("source_terms") or [])[:4],
            }
            for i in priority[:12]
        ],
        "sample_relations": [
            f"{e.speaker}->{e.addressee}: you={e.you_pronoun} forbidden={e.forbidden_you}"
            for e in matrix.entries[:8]
        ],
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    print(
        f"[SUMMARY] seed={len(seed)} priority={len(priority)} "
        f"relations={len(matrix.entries)} entities={len(ents)} "
        f"gpt_dict={len(matrix.gpt_dict)}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
