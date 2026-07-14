#!/usr/bin/env python3
"""Auto quality audit worker — discover stories from DB, audit, learn, repair."""
from __future__ import annotations

import argparse
import os
import socket
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = Path(__file__).resolve().parent
for p in (str(ROOT), str(SCRIPT_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from quality_audit import (
    DEFAULT_PRIORITY_STORY_IDS,
    audit_story_range,
    list_stories_needing_audit,
    resolve_arc_review_mode,
    resolve_editor_review_mode,
)


def _story_ids_for_cycle(explicit: list[str], *, limit: int) -> list[str]:
    """Union DB-discovered pending audits + configured priority stories."""
    seen: set[str] = set()
    ordered: list[str] = []
    for sid in list_stories_needing_audit(limit=limit):
        if sid not in seen:
            seen.add(sid)
            ordered.append(sid)
    for sid in explicit or DEFAULT_PRIORITY_STORY_IDS:
        if sid and sid not in seen:
            seen.add(sid)
            ordered.append(sid)
    return ordered


def main() -> None:
    parser = argparse.ArgumentParser(description="Auto quality audit worker (learn + repair loop)")
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--story-id", action="append", default=[], help="Extra story ids (optional)")
    parser.add_argument("--from-chapter", type=int, default=0)
    parser.add_argument("--to-chapter", type=int, default=0)
    parser.add_argument("--limit", type=int, default=int(os.environ.get("QUALITY_AUDIT_CHAPTER_LIMIT", "30")))
    parser.add_argument("--story-limit", type=int, default=int(os.environ.get("QUALITY_AUDIT_STORY_LIMIT", "20")))
    parser.add_argument("--judge-sample", type=int, default=int(os.environ.get("QUALITY_JUDGE_SAMPLE", "5")))
    parser.add_argument("--no-repair", action="store_true", help="Audit + learn only")
    parser.add_argument("--no-judge", action="store_true", help="Tier 0+1 only (no LLM judge)")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--idle-sleep", type=float, default=float(os.environ.get("QUALITY_AUDIT_IDLE_SECONDS", "60")))
    parser.add_argument("--ollama-url", default=os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434"))
    parser.add_argument("--judge-model", default=os.environ.get("QUALITY_JUDGE_MODEL", "qwen3:14b"))
    parser.add_argument("--editor-review", choices=("off", "failed", "sample", "always"), default="")
    parser.add_argument("--editor-model", default=os.environ.get("QUALITY_EDITOR_MODEL", ""))
    parser.add_argument("--arc-review", choices=("off", "deterministic", "llm"), default="")
    parser.add_argument("--arc-window", type=int, default=int(os.environ.get("QUALITY_ARC_WINDOW", "5")))
    args = parser.parse_args()

    repair = not args.no_repair
    tiers = (0, 1) if args.no_judge else (0, 1, 2)
    editor_mode = resolve_editor_review_mode(args.editor_review, no_judge=args.no_judge)
    arc_mode = resolve_arc_review_mode(args.arc_review, no_judge=args.no_judge)
    worker_id = f"qa-{socket.gethostname()}"
    print(
        f"[QA_WORKER] {worker_id} auto_discover=on repair={repair} "
        f"judge_sample={args.judge_sample} tiers={tiers} "
        f"editor={editor_mode} arc={arc_mode}",
        flush=True,
    )

    while True:
        story_ids = _story_ids_for_cycle(args.story_id, limit=args.story_limit)
        if not story_ids:
            print(f"[QA_WORKER] no stories needing audit — sleep {args.idle_sleep}s", flush=True)
            if args.once:
                break
            time.sleep(args.idle_sleep)
            continue

        any_work = False
        for sid in story_ids:
            summary = audit_story_range(
                sid,
                from_chapter=args.from_chapter,
                to_chapter=args.to_chapter,
                only_needing_audit=True,
                limit=args.limit,
                tiers=tiers,
                judge_sample=args.judge_sample,
                editor_review_mode=editor_mode,
                arc_review_mode=arc_mode,
                arc_window_size=args.arc_window,
                repair=repair,
                dry_run=args.dry_run,
                ollama_url=args.ollama_url,
                judge_model=args.judge_model,
                editor_model=args.editor_model,
            )
            if summary["audited"] > 0:
                any_work = True
                print(
                    f"[QA_WORKER] {summary.get('story_title', sid)[:40]}: "
                    f"audited={summary['audited']} passed={summary['passed']} "
                    f"failed={summary['failed']} repaired={summary['repaired']}",
                    flush=True,
                )

        if args.once:
            break
        if not any_work:
            print(f"[QA_WORKER] idle — sleep {args.idle_sleep}s", flush=True)
            time.sleep(args.idle_sleep)


if __name__ == "__main__":
    main()
