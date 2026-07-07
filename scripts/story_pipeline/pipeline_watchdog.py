#!/usr/bin/env python3
"""Detect stalled or abnormally slow polish/novel jobs."""
from __future__ import annotations

import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from story_db.story_pipeline_db.db import connect

DEFAULT_CHAPTER_MAX_MINUTES = int(os.environ.get("POLISH_CHAPTER_MAX_MINUTES", "120"))
DEFAULT_CHUNK_STALL_MINUTES = int(os.environ.get("POLISH_CHUNK_STALL_MINUTES", "25"))
DEFAULT_LOG_STALL_MINUTES = int(os.environ.get("POLISH_LOG_STALL_MINUTES", "30"))


def _log_age_minutes(path: Path) -> float | None:
    if not path.exists():
        return None
    mtime = path.stat().st_mtime
    return (datetime.now().timestamp() - mtime) / 60.0


def _last_chunk_from_log(log_path: Path) -> tuple[str, float | None]:
    """Return (chunk_id, minutes_since_last_chunk_log) from worker log."""
    if not log_path.exists():
        return "", None
    try:
        text = log_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return "", None
    matches = list(re.finditer(r"\[CHUNK\] (chapter_\d+_c\d+)", text))
    if not matches:
        return "", _log_age_minutes(log_path)
    last = matches[-1].group(1)
    # minutes since last CHUNK line ≈ log mtime if log only grows
    return last, _log_age_minutes(log_path)


def check_story_progress(
    story_id: str,
    *,
    from_chapter: int = 1,
    to_chapter: int = 10,
    worker_log: Path | str = "/tmp/betterbox-regressor/polish-worker.log",
    chapter_max_minutes: int = DEFAULT_CHAPTER_MAX_MINUTES,
    chunk_stall_minutes: int = DEFAULT_CHUNK_STALL_MINUTES,
    log_stall_minutes: int = DEFAULT_LOG_STALL_MINUTES,
) -> dict:
    """Return health dict; anomalies non-empty when intervention needed."""
    log_path = Path(worker_log)
    anomalies: list[str] = []
    running: list[dict] = []
    dead: list[dict] = []

    with connect() as conn:
        rows = conn.execute(
            """
            SELECT c.chapter_number, j.status, j.attempts, j.max_attempts,
                   j.locked_at, j.locked_by, left(coalesce(j.last_error,''), 100) err
            FROM story_jobs j
            JOIN chapters c ON c.id = j.chapter_id
            WHERE j.story_id = %(sid)s::uuid
              AND j.job_type = 'polish_chapter'
              AND c.chapter_number BETWEEN %(f)s AND %(t)s
            ORDER BY c.chapter_number
            """,
            {"sid": story_id, "f": from_chapter, "t": to_chapter},
        ).fetchall()

    for r in rows:
        row = dict(r)
        if row["status"] == "failed" and int(row["attempts"] or 0) >= int(row["max_attempts"] or 3):
            dead.append(row)
        if row["status"] != "running":
            continue
        running.append(row)
        locked_at = row.get("locked_at")
        if locked_at:
            if locked_at.tzinfo is None:
                locked_at = locked_at.replace(tzinfo=timezone.utc)
            mins = (datetime.now(timezone.utc) - locked_at).total_seconds() / 60.0
            if mins > chapter_max_minutes:
                anomalies.append(
                    f"ch{row['chapter_number']}: running {mins:.0f}min > max {chapter_max_minutes}min"
                )

    last_chunk, log_age = _last_chunk_from_log(log_path)
    if running and log_age is not None and log_age > log_stall_minutes:
        anomalies.append(
            f"worker log idle {log_age:.0f}min (last_chunk={last_chunk or 'none'}) "
            f"> {log_stall_minutes}min"
        )
    if running and last_chunk and log_age is not None and log_age > chunk_stall_minutes:
        anomalies.append(f"no chunk progress {log_age:.0f}min on {last_chunk}")

    polished = 0
    with connect() as conn:
        polished = conn.execute(
            """
            SELECT count(*)::int n FROM chapters
            WHERE story_id = %(sid)s::uuid
              AND chapter_number BETWEEN %(f)s AND %(t)s
              AND is_polished = TRUE
            """,
            {"sid": story_id, "f": from_chapter, "t": to_chapter},
        ).fetchone()["n"]

    return {
        "ok": not anomalies and not dead,
        "anomalies": anomalies,
        "dead_jobs": dead,
        "running": running,
        "polished": polished,
        "last_chunk": last_chunk,
        "log_age_min": log_age,
    }


def fail_stalled_jobs(
    story_id: str,
    *,
    from_chapter: int,
    to_chapter: int,
    reason: str,
    chapter_max_minutes: int = DEFAULT_CHAPTER_MAX_MINUTES,
) -> int:
    """Fail running jobs exceeding chapter_max_minutes so worker can move on."""
    with connect() as conn:
        n = conn.execute(
            """
            UPDATE story_jobs j SET
              status = 'failed',
              last_error = %(reason)s,
              locked_by = NULL,
              locked_at = NULL,
              finished_at = now(),
              updated_at = now()
            FROM chapters c
            WHERE j.chapter_id = c.id
              AND j.story_id = %(sid)s::uuid
              AND j.job_type = 'polish_chapter'
              AND j.status = 'running'
              AND c.chapter_number BETWEEN %(f)s AND %(t)s
              AND j.locked_at < now() - (%(max_m)s || ' minutes')::interval
            RETURNING j.id
            """,
            {
                "sid": story_id,
                "f": from_chapter,
                "t": to_chapter,
                "reason": reason[:500],
                "max_m": str(chapter_max_minutes),
            },
        ).rowcount
    return n


def main() -> int:
    import argparse
    import json

    p = argparse.ArgumentParser(description="Pipeline progress watchdog")
    p.add_argument("--story-id", required=True)
    p.add_argument("--from-chapter", type=int, default=1)
    p.add_argument("--to-chapter", type=int, default=10)
    p.add_argument("--worker-log", default="/tmp/betterbox-regressor/polish-worker.log")
    p.add_argument("--chapter-max-minutes", type=int, default=DEFAULT_CHAPTER_MAX_MINUTES)
    p.add_argument("--fail-stalled", action="store_true")
    args = p.parse_args()

    health = check_story_progress(
        args.story_id,
        from_chapter=args.from_chapter,
        to_chapter=args.to_chapter,
        worker_log=args.worker_log,
        chapter_max_minutes=args.chapter_max_minutes,
    )
    if args.fail_stalled and health["anomalies"]:
        n = fail_stalled_jobs(
            args.story_id,
            from_chapter=args.from_chapter,
            to_chapter=args.to_chapter,
            reason="watchdog: " + "; ".join(health["anomalies"]),
            chapter_max_minutes=args.chapter_max_minutes,
        )
        health["failed_stalled"] = n

    try:
        from pipeline_gotchas import maybe_record_pipeline_gotchas

        for row in health.get("dead_jobs") or []:
            err = str(row.get("err") or row.get("last_error") or "dead polish job").strip()
            if err:
                maybe_record_pipeline_gotchas(
                    [f"dead_job: {err}"],
                    source="pipeline_watchdog",
                    context=f"story={args.story_id} ch={row.get('chapter_number')}",
                    tags="worker,auto",
                )
        for anomaly in health.get("anomalies") or []:
            maybe_record_pipeline_gotchas(
                [f"watchdog: {anomaly}"],
                source="pipeline_watchdog",
                context=f"story={args.story_id}",
                tags="worker,stall",
            )
    except Exception:
        pass

    print(json.dumps(health, indent=2, default=str))
    return 1 if health["anomalies"] or health["dead_jobs"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
