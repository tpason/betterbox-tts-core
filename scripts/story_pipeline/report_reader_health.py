#!/usr/bin/env python3
"""How far readers get, where they stop, and which errors they hit. Read-only.

    viterbox/venv/bin/python scripts/story_pipeline/report_reader_health.py --days 14

Reads STORY_DATABASE_URL. Errors are recorded on the public server, so run it there
(or through docker/scripts/vps_db_tunnel.sh) to see real ones.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from story_db.story_pipeline_db.db import connect

# One person = one account, or one browser when not signed in.
SESSIONS = """
    WITH sessions AS (
        SELECT COALESCE(user_id::text, anonymous_id) AS reader, story_id, chapter_number,
               duration_seconds, device_kind,
               (started_at AT TIME ZONE 'Asia/Ho_Chi_Minh')::date AS day
        FROM reader_reading_sessions
        WHERE duration_seconds >= 5
          AND started_at >= now() - make_interval(days => %(days)s)
    )
"""

FUNNEL_SQL = SESSIONS + """
    , readers AS (
        SELECT reader, mode() WITHIN GROUP (ORDER BY device_kind) AS device,
               SUM(duration_seconds) AS seconds,
               COUNT(DISTINCT (story_id, chapter_number)) AS chapters,
               COUNT(DISTINCT day) AS days
        FROM sessions GROUP BY reader
    )
    SELECT COALESCE(device, 'all') AS device,
           COUNT(*) AS opened,
           COUNT(*) FILTER (WHERE seconds >= 180) AS read_3_minutes,
           COUNT(*) FILTER (WHERE chapters >= 2) AS second_chapter,
           COUNT(*) FILTER (WHERE chapters >= 5) AS fifth_chapter,
           COUNT(*) FILTER (WHERE days >= 2) AS came_back
    FROM readers
    GROUP BY GROUPING SETS ((), (device))
    ORDER BY GROUPING(device) DESC, opened DESC
"""

DROP_OFF_SQL = SESSIONS + """
    , per_story AS (
        SELECT story_id, reader, COUNT(DISTINCT chapter_number) AS chapters
        FROM sessions GROUP BY story_id, reader
    )
    SELECT COALESCE(NULLIF(s.display_title, ''), s.title) AS title,
           COUNT(*) AS readers, COUNT(*) FILTER (WHERE p.chapters = 1) AS stopped_after_one
    FROM per_story p JOIN stories s ON s.id = p.story_id
    GROUP BY s.id HAVING COUNT(*) FILTER (WHERE p.chapters = 1) > 0
    ORDER BY stopped_after_one DESC, readers DESC LIMIT 10
"""

ERRORS_SQL = """
    SELECT source, route, MAX(message) AS message, SUM(hits) AS hits, MAX(last_seen_at) AS last_seen
    FROM reader_error_events
    WHERE day > CURRENT_DATE - %(days)s::int
    GROUP BY fingerprint, source, route
    ORDER BY hits DESC, last_seen DESC LIMIT 15
"""

STEPS = (
    ("opened", "Opened a chapter (5 s or more)"),
    ("read_3_minutes", "Read 3 minutes or more"),
    ("second_chapter", "Reached a 2nd chapter"),
    ("fifth_chapter", "Reached 5 chapters"),
    ("came_back", "Came back on another day"),
)


def percent(part: int, whole: int) -> str:
    return f"{100 * part / whole:.0f}%" if whole else "-"


def format_funnel(row: dict[str, Any]) -> list[str]:
    return [f"  {label:<32}{row[key]:>6}  {percent(row[key], row['opened']):>4}" for key, label in STEPS]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--days", type=int, default=14)
    args = parser.parse_args()
    params = {"days": max(1, args.days)}
    with connect() as conn:
        conn.read_only = True
        funnel = conn.execute(FUNNEL_SQL, params).fetchall()
        drop_off = conn.execute(DROP_OFF_SQL, params).fetchall()
        has_errors_table = conn.execute("SELECT to_regclass('reader_error_events') IS NOT NULL AS ok").fetchone()["ok"]
        errors = conn.execute(ERRORS_SQL, params).fetchall() if has_errors_table else []

    print(f"Last {params['days']} days")
    for row in funnel:
        if row["opened"]:
            print(f"\nReaders: {row['device']}", *format_funnel(row), sep="\n")
    print("\nStories most often left after one chapter")
    for row in drop_off:
        print(f"  {row['stopped_after_one']:>4} of {row['readers']:<4} {row['title'][:70]}")
    print("\nErrors")
    for row in errors:
        print(f"  {row['hits']:>5}x {row['source']:<6} {row['route']}  {row['message'][:110]}")
    if not errors:
        print("  none recorded" if has_errors_table else "  not recorded yet: migration 042 is missing here")


if __name__ == "__main__":
    main()
