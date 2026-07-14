#!/usr/bin/env python3
"""Capture ch1 state for before/after Phase-1 comparison."""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts" / "story_pipeline"))

from story_db.story_pipeline_db.db import connect

STORY_ID = "1a1af87a-e85e-476f-87b7-1aeac2dadb1d"
DEFAULT_LOG = Path("/tmp/betterbox-regressor/polish-worker.log")


def _chunk_progress(log_path: Path) -> dict:
    if not log_path.exists():
        return {"chunks_done": 0, "chunks_total": 12, "last_chunk": ""}
    text = log_path.read_text(encoding="utf-8", errors="replace")
    chunks = re.findall(r"\[CHUNK\] (chapter_0001_c\d+)", text)
    total_match = re.search(r"ch=1 → (\d+) chunks", text)
    return {
        "chunks_done": len(chunks),
        "chunks_total": int(total_match.group(1)) if total_match else 12,
        "last_chunk": chunks[-1] if chunks else "",
        "qa_violations": [
            int(m) for m in re.findall(r"chapter_0001_c\d+ risk=\w+ qa_violations=(\d+)", text)
        ],
    }


def capture(*, label: str, log_path: Path) -> dict:
    with connect() as conn:
        ch = conn.execute(
            """
            SELECT id, chapter_number, is_polished, is_translated,
                   length(polished_text_content) AS pol_len,
                   length(translated_text_content) AS tr_len,
                   quality_status, quality_issues, quality_repair_attempts,
                   quality_last_action,
                   left(polished_text_content, 600) AS pol_sample,
                   left(translated_text_content, 400) AS tr_sample
            FROM chapters
            WHERE story_id = %s::uuid AND chapter_number = 1
            """,
            (STORY_ID,),
        ).fetchone()
        job = conn.execute(
            """
            SELECT j.id, j.status, j.attempts, j.last_error,
                   j.payload->>'repair_action' AS repair_action,
                   j.payload->>'repair_hints' AS repair_hints,
                   j.finished_at
            FROM story_jobs j
            JOIN chapters c ON c.id = j.chapter_id
            WHERE j.story_id = %s::uuid
              AND j.job_type = 'polish_chapter'
              AND c.chapter_number = 1
            """,
            (STORY_ID,),
        ).fetchone()

    snap = {
        "label": label,
        "at": datetime.now(timezone.utc).isoformat(),
        "phase": label,
        "chapter": dict(ch) if ch else {},
        "job": dict(job) if job else {},
        "log_progress": _chunk_progress(log_path),
        "worker_log": str(log_path),
    }
    if snap["chapter"].get("pol_sample"):
        snap["chapter"]["pol_sample"] = (snap["chapter"]["pol_sample"] or "").replace("\n", " ")[:500]
    if snap["chapter"].get("tr_sample"):
        snap["chapter"]["tr_sample"] = (snap["chapter"]["tr_sample"] or "").replace("\n", " ")[:300]
    return snap


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--label", required=True, help="before-phase1 | after-phase1")
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--log", type=Path, default=DEFAULT_LOG)
    args = p.parse_args()
    snap = capture(label=args.label, log_path=args.log)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(snap, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    ch = snap["chapter"]
    prog = snap["log_progress"]
    print(
        f"[SNAPSHOT] {args.label}: polished={ch.get('is_polished')} "
        f"pol_len={ch.get('pol_len')} job={snap['job'].get('status')} "
        f"chunks={prog['chunks_done']}/{prog['chunks_total']} → {args.out}",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
