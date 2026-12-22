#!/usr/bin/env python3
"""Monitor Regressor chapter quality after the A–E quality stack.

Scans recently polished chapters for:
  - residual __ENT_ placeholders
  - rough pronoun overuse + relation-matrix hits
  - soft-voice issues
  - optional compare window (before vs after restart timestamp)

Does **not** retranslate. Suggests mop / term-fix when needed.

Usage:
  PYTHONPATH=. viterbox/venv/bin/python scripts/story_pipeline/monitor_regressor_quality.py
  PYTHONPATH=. viterbox/venv/bin/python scripts/story_pipeline/monitor_regressor_quality.py \\
    --from-chapter 30 --to-chapter 60 --since-hours 24
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = Path(__file__).resolve().parent
for p in (str(ROOT), str(SCRIPT_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

STORY_ID = "1a1af87a-e85e-476f-87b7-1aeac2dadb1d"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--story-id", default=STORY_ID)
    ap.add_argument("--from-chapter", type=int, default=1)
    ap.add_argument("--to-chapter", type=int, default=100)
    ap.add_argument("--since-hours", type=float, default=0, help="0 = all in range")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    from soft_voice import count_rough_pronouns, soft_voice_quality_issues
    from relation_pronoun_matrix import (
        find_forbidden_pronoun_violations,
        merge_seed_and_override,
        relevant_relations,
    )
    from entity_placeholders import save_blocking_placeholder_issues
    from chapter_quality_verifier import verify_chapter_text
    from story_db.story_pipeline_db.db import connect

    matrix = merge_seed_and_override(genre="korean_cultivation", story_id=args.story_id)
    threshold = int(os.environ.get("ROUGH_PRONOUN_OVERUSE", "12") or "12")
    since = None
    if args.since_hours and args.since_hours > 0:
        since = datetime.now(timezone.utc) - timedelta(hours=args.since_hours)

    with connect() as conn:
        params: list = [args.story_id, args.from_chapter, args.to_chapter]
        sql = """
            SELECT chapter_number, quality_status, updated_at,
                   polished_text_content, raw_text_content
            FROM chapters
            WHERE story_id = %s::uuid
              AND chapter_number BETWEEN %s AND %s
              AND is_polished = TRUE
              AND polished_text_content IS NOT NULL
        """
        if since is not None:
            sql += " AND updated_at >= %s"
            params.append(since)
        sql += " ORDER BY chapter_number"
        rows = conn.execute(sql, tuple(params)).fetchall()

    report = {
        "scanned": len(rows),
        "passed": 0,
        "residual_ent": [],
        "rough_overuse": [],
        "relation_rough": [],
        "soft_voice": [],
        "verifier_blocking": [],
        "suggestions": [],
    }

    for row in rows:
        ch = int(row["chapter_number"])
        text = row["polished_text_content"] or ""
        if row["quality_status"] == "passed":
            report["passed"] += 1

        if save_blocking_placeholder_issues(text):
            report["residual_ent"].append(ch)

        may_n, tao_n = count_rough_pronouns(text)
        if may_n + tao_n >= threshold:
            report["rough_overuse"].append({"ch": ch, "may": may_n, "tao": tao_n})

        active = relevant_relations(matrix, text)
        viol = [
            v for v in find_forbidden_pronoun_violations(text, active)
            if v.startswith("relation_rough_pronoun:")
        ]
        if viol and (may_n + tao_n) >= 1:
            report["relation_rough"].append({"ch": ch, "may": may_n, "tao": tao_n})

        soft = soft_voice_quality_issues(text, genre="korean_cultivation")
        if soft:
            report["soft_voice"].append({"ch": ch, "issues": soft[:6]})

        v = verify_chapter_text(
            text,
            source_text=str(row.get("raw_text_content") or ""),
            genre="korean_cultivation",
            story_id=args.story_id,
        )
        if v.blocking:
            report["verifier_blocking"].append({"ch": ch, "blocking": v.blocking})

    if report["residual_ent"]:
        report["suggestions"].append(
            "CRITICAL: residual __ENT_ in DB — investigate save-guard bypass; do not serve audio"
        )
    if report["rough_overuse"] or report["relation_rough"]:
        chs = sorted({
            *(x["ch"] for x in report["rough_overuse"]),
            *(x["ch"] for x in report["relation_rough"]),
        })
        lo, hi = min(chs), max(chs)
        report["suggestions"].append(
            f"Mop pronouns: APPLY=1 LLM=1 ... mop_rough_pronouns.py --from-chapter {lo} --to-chapter {hi}"
        )
    if report["soft_voice"]:
        report["suggestions"].append(
            "Soft-voice: supervisor SOFT_EDIT_IMPROVE should catch; or run soft_edit_improve_loop"
        )
    if not report["suggestions"]:
        report["suggestions"].append("OK — no mop/critical actions suggested for this window")

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    else:
        print(f"[MONITOR] scanned={report['scanned']} passed={report['passed']}")
        print(f"  residual_ENT={report['residual_ent']}")
        print(f"  rough_overuse={report['rough_overuse']}")
        print(f"  relation_rough={report['relation_rough']}")
        print(f"  soft_voice_chapters={len(report['soft_voice'])}")
        print(f"  verifier_blocking={report['verifier_blocking']}")
        for s in report["suggestions"]:
            print(f"  → {s}")
    return 1 if report["residual_ent"] or report["verifier_blocking"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
