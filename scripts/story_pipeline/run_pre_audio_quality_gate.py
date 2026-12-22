#!/usr/bin/env python3
"""Pre-audio strict quality gate (Codex: one surface before enqueue).

Scans persisted polished chapters after the same reader/TTS text-clean used at SAVE.
Uses QUALITY_GATE_MODE=pre_audio (full style blockers). Does not enqueue audio.

Usage:
  QUALITY_GATE_MODE=pre_audio \\
    viterbox/venv/bin/python scripts/story_pipeline/run_pre_audio_quality_gate.py \\
      --story-id 0f3e3695-cb82-4e51-bc60-9d766c206f4e --from-chapter 1 --to-chapter 50
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts" / "story_pipeline"), str(ROOT / "story_db")]

os.environ.setdefault("QUALITY_GATE_MODE", "pre_audio")


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--story-id", required=True)
    p.add_argument(
        "--genre",
        default="",
        help="Override genre; default = contract genre_hint → stories.metadata.genre",
    )
    p.add_argument("--from-chapter", type=int, default=1)
    p.add_argument("--to-chapter", type=int, default=0)
    p.add_argument("--require-contract", action="store_true", default=True)
    p.add_argument("--json-out", default="")
    args = p.parse_args()

    os.environ["QUALITY_GATE_MODE"] = "pre_audio"

    from check_translation_quality import run_full_quality_check
    from novel_translation.ship_killers import append_ship_killer_codes
    from novel_translation.story_contract import load_story_contract_file
    from polish_chapter_texts_ollama import clean_for_audiobook_tts
    from quality_gate_policy import gate_mode
    from story_db.story_pipeline_db import repository as repo

    sid = args.story_id
    contract = load_story_contract_file(sid) if args.require_contract else None
    if args.require_contract and contract is None:
        print(f"[STOP] missing story contract for {sid}", file=sys.stderr)
        return 2

    genre = (args.genre or "").strip()
    if not genre:
        hint = str(getattr(contract, "genre_hint", "") or "").strip() if contract else ""
        if hint:
            genre = hint
        else:
            story = repo.get_story_by_id(sid) or {}
            md = story.get("metadata") or {}
            if isinstance(md, str):
                md = json.loads(md)
            genre = str((md or {}).get("genre") or "").strip() or "western_fantasy"

    print(f"[pre-audio] mode={gate_mode()} story={sid} genre={genre}")

    with repo.connect() as conn:
        rows = list(
            conn.execute(
                """
                SELECT chapter_number
                FROM chapters
                WHERE story_id=%s AND is_polished
                  AND coalesce(polished_text_content,'') <> ''
                  AND chapter_number >= %s
                  AND (%s = 0 OR chapter_number <= %s)
                ORDER BY chapter_number
                """,
                (sid, args.from_chapter, args.to_chapter, args.to_chapter),
            )
        )
    nums = [int(r["chapter_number"]) for r in rows]
    report = []
    dirty = 0
    for n in nums:
        ch = repo.get_chapter_by_story_number(sid, n) or {}
        text = clean_for_audiobook_tts(ch.get("polished_text_content") or "").strip()
        raw = ch.get("raw_text_content") or ""
        blocking, warnings = run_full_quality_check(
            text,
            genre=genre,
            story_id=sid,
            source_text=raw,
            source_language="en",
        )
        blocking, warnings = append_ship_killer_codes(
            text,
            source=raw,
            story_id=sid,
            genre=genre,
            contract=contract,
            blocking=blocking,
            warnings=warnings,
        )
        ok = not blocking
        if not ok:
            dirty += 1
        report.append(
            {
                "chapter": n,
                "ok": ok,
                "blocking": blocking,
                "warnings": warnings[:8],
                "chars": len(text),
            }
        )
        flag = "PASS" if ok else "FAIL"
        print(f"{flag} ch{n:03d} block={blocking[:4]} warn_n={len(warnings)}")

    summary = {
        "story_id": sid,
        "mode": gate_mode(),
        "checked": len(nums),
        "pass": len(nums) - dirty,
        "fail": dirty,
        "chapters": report,
    }
    if args.json_out:
        Path(args.json_out).write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[pre-audio] wrote {args.json_out}")
    print(f"[pre-audio] summary PASS={len(nums)-dirty} FAIL={dirty} / {len(nums)}")
    return 1 if dirty else 0


if __name__ == "__main__":
    raise SystemExit(main())
