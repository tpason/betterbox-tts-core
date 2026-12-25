#!/usr/bin/env python3
"""Refresh story reading aggregates and BetterBox native rankings.

Run periodically (e.g. hourly cron) after reader traffic is recorded:

    viterbox/venv/bin/python scripts/story_pipeline/refresh_story_analytics.py
    viterbox/venv/bin/python scripts/story_pipeline/refresh_story_analytics.py --days 45
"""

from __future__ import annotations

import argparse
import sys
from datetime import date, timedelta
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from story_db.story_pipeline_db.db import connect
from story_db.story_pipeline_db.story_analytics import record_source_rank_snapshot


def period_start(days: int) -> date:
    return date.today() - timedelta(days=max(1, days) - 1)


def snapshot_source_ranks(conn) -> int:
    rows = conn.execute(
        """
        SELECT s.id::text AS story_id, src.code AS source_code, s.rank_name, s.rank_position
        FROM stories s
        JOIN sources src ON src.id = s.source_id
        WHERE s.rank_position IS NOT NULL
        """
    ).fetchall()
    inserted = 0
    for row in rows:
        if record_source_rank_snapshot(
            conn,
            story_id=row["story_id"],
            source_code=row["source_code"],
            rank_name=row["rank_name"],
            rank_position=row["rank_position"],
        ):
            inserted += 1
    return inserted


def refresh_daily_stats(conn, *, from_date: date, to_date: date) -> int:
  # Upsert session aggregates per story/day.
    result = conn.execute(
        """
        WITH session_agg AS (
            SELECT
                rs.story_id,
                rs.started_at::date AS stat_date,
                COUNT(*)::int AS session_count,
                COUNT(DISTINCT rs.user_id) FILTER (WHERE rs.user_id IS NOT NULL)::int AS unique_members,
                COUNT(DISTINCT rs.anonymous_id) FILTER (WHERE rs.user_id IS NULL AND rs.anonymous_id IS NOT NULL)::int AS unique_guests,
                (
                    COUNT(DISTINCT rs.user_id) FILTER (WHERE rs.user_id IS NOT NULL)
                    + COUNT(DISTINCT rs.anonymous_id) FILTER (WHERE rs.user_id IS NULL AND rs.anonymous_id IS NOT NULL)
                )::int AS unique_readers,
                COALESCE(SUM(rs.duration_seconds), 0)::bigint AS read_seconds
            FROM reader_reading_sessions rs
            WHERE rs.started_at::date BETWEEN %(from_date)s AND %(to_date)s
            GROUP BY rs.story_id, rs.started_at::date
        ),
        progress_agg AS (
            SELECT
                rp.story_id,
                rp.last_read_at::date AS stat_date,
                COUNT(*)::int AS progress_updates
            FROM reader_reading_progress rp
            WHERE rp.last_read_at::date BETWEEN %(from_date)s AND %(to_date)s
            GROUP BY rp.story_id, rp.last_read_at::date
        ),
        merged AS (
            SELECT
                COALESCE(s.story_id, p.story_id) AS story_id,
                COALESCE(s.stat_date, p.stat_date) AS stat_date,
                COALESCE(s.session_count, 0) AS session_count,
                COALESCE(s.unique_members, 0) AS unique_members,
                COALESCE(s.unique_guests, 0) AS unique_guests,
                COALESCE(s.unique_readers, 0) AS unique_readers,
                COALESCE(s.read_seconds, 0) AS read_seconds,
                COALESCE(p.progress_updates, 0) AS progress_updates
            FROM session_agg s
            FULL OUTER JOIN progress_agg p
              ON p.story_id = s.story_id AND p.stat_date = s.stat_date
        )
        INSERT INTO story_reading_daily (
            story_id, stat_date, session_count, unique_readers, unique_members, unique_guests,
            read_seconds, progress_updates
        )
        SELECT story_id, stat_date, session_count, unique_readers, unique_members, unique_guests,
               read_seconds, progress_updates
        FROM merged
        ON CONFLICT (story_id, stat_date) DO UPDATE SET
            session_count = EXCLUDED.session_count,
            unique_readers = EXCLUDED.unique_readers,
            unique_members = EXCLUDED.unique_members,
            unique_guests = EXCLUDED.unique_guests,
            read_seconds = EXCLUDED.read_seconds,
            progress_updates = EXCLUDED.progress_updates
        RETURNING story_id
        """,
        {"from_date": from_date, "to_date": to_date},
    )
    return len(result.fetchall())


def refresh_story_scores(conn) -> dict[str, int]:
    conn.execute(
        """
        WITH totals AS (
            SELECT story_id, COUNT(DISTINCT user_id)::int AS reader_count_total
            FROM reader_reading_progress
            GROUP BY story_id
        ),
        recent AS (
            SELECT
                rs.story_id,
                COUNT(DISTINCT rs.user_id) FILTER (WHERE rs.user_id IS NOT NULL)::int AS reader_count_30d,
                COUNT(DISTINCT rs.anonymous_id) FILTER (WHERE rs.user_id IS NULL AND rs.anonymous_id IS NOT NULL)::int AS guest_count_30d,
                COUNT(*)::int AS sessions_30d,
                COALESCE(SUM(rs.duration_seconds), 0)::bigint AS read_seconds_30d
            FROM reader_reading_sessions rs
            WHERE rs.started_at >= now() - INTERVAL '30 days'
            GROUP BY rs.story_id
        ),
        guest_totals AS (
            SELECT story_id, COUNT(DISTINCT anonymous_id)::int AS guest_count_total
            FROM reader_reading_sessions
            WHERE user_id IS NULL AND anonymous_id IS NOT NULL
            GROUP BY story_id
        ),
        quality AS (
            SELECT
                c.story_id,
                COUNT(*) FILTER (WHERE c.quality_status = 'passed')::int AS qa_passed,
                COUNT(*) FILTER (WHERE ${CHAPTER_AUDITABLE})::int AS qa_auditable
            FROM chapters c
            GROUP BY c.story_id
        ),
        ratings AS (
            SELECT story_id, AVG(rating)::numeric(6, 2) AS avg_rating, COUNT(*)::int AS rating_count
            FROM story_ratings
            GROUP BY story_id
        ),
        scored AS (
            SELECT
                s.id AS story_id,
                COALESCE(s.reading_language, s.language, 'vi') = 'vi' AS opens_in_vietnamese,
                COALESCE(t.reader_count_total, 0) AS reader_count_total,
                COALESCE(r.reader_count_30d, 0) AS reader_count_30d,
                COALESCE(g.guest_count_total, 0) AS guest_count_total,
                COALESCE(r.guest_count_30d, 0) AS guest_count_30d,
                (
                    COALESCE(r.reader_count_30d, 0) * 12.0
                    + COALESCE(r.guest_count_30d, 0) * 8.0
                    + COALESCE(r.sessions_30d, 0) * 2.5
                    + COALESCE(r.read_seconds_30d, 0) / 3600.0
                    + CASE
                        WHEN COALESCE(q.qa_auditable, 0) > 0
                        THEN (COALESCE(q.qa_passed, 0)::numeric / q.qa_auditable::numeric) * 25.0
                        ELSE 0
                      END
                    + COALESCE(rt.avg_rating, 0) * COALESCE(rt.rating_count, 0) * 1.5
                    + LEAST(s.total_chapters, 500) / 50.0
                )::numeric(12, 4) AS reader_score
            FROM stories s
            LEFT JOIN totals t ON t.story_id = s.id
            LEFT JOIN recent r ON r.story_id = s.id
            LEFT JOIN guest_totals g ON g.story_id = s.id
            LEFT JOIN quality q ON q.story_id = s.id
            LEFT JOIN ratings rt ON rt.story_id = s.id
            WHERE s.is_active = TRUE
              AND s.publish_status = 'published'
              AND EXISTS (
                SELECT 1 FROM chapters c_has
                WHERE c_has.story_id = s.id AND c_has.publish_status = 'published'
              )
        ),
        ranked AS (
            SELECT
                story_id,
                reader_count_total,
                reader_count_30d,
                guest_count_total,
                guest_count_30d,
                reader_score,
                ROW_NUMBER() OVER (
                    ORDER BY reader_score DESC, reader_count_total DESC, guest_count_total DESC, story_id ASC
                )::int AS reader_rank
            FROM scored
            WHERE (reader_score > 0 OR reader_count_total > 0 OR guest_count_total > 0)
              AND opens_in_vietnamese
        )
        UPDATE stories s
        SET
            reader_count_total = scored.reader_count_total,
            reader_count_30d = scored.reader_count_30d,
            guest_count_total = scored.guest_count_total,
            guest_count_30d = scored.guest_count_30d,
            reader_score = scored.reader_score,
            reader_rank = ranked.reader_rank,
            reader_stats_updated_at = now()
        FROM scored
        LEFT JOIN ranked ON ranked.story_id = scored.story_id
        WHERE s.id = scored.story_id
        """.replace(
            "${CHAPTER_AUDITABLE}",
            "(c.is_polished = TRUE AND c.polished_text_content IS NOT NULL AND length(trim(c.polished_text_content)) > 100)",
        )
    )

    row = conn.execute(
        """
        SELECT
            COUNT(*) FILTER (WHERE reader_rank IS NOT NULL)::int AS ranked_stories,
            COUNT(*) FILTER (WHERE reader_count_total > 0 OR guest_count_total > 0)::int AS stories_with_readers
        FROM stories
        WHERE is_active = TRUE
        """
    ).fetchone()
    return {
        "ranked_stories": int(row["ranked_stories"] or 0),
        "stories_with_readers": int(row["stories_with_readers"] or 0),
    }


READING_LANGUAGE_SQL = ROOT / "story_db" / "migrations" / "041_story_reading_language_refresh.sql"


def refresh_reading_language(conn) -> int:
    """Re-run the classification that migration 041 applied once (one source of truth for the rule)."""
    return conn.execute(READING_LANGUAGE_SQL.read_text(encoding="utf-8")).rowcount


def run_refresh(*, days: int = 30) -> dict[str, Any]:
    to_date = date.today()
    from_date = period_start(days)
    with connect() as conn:
        snapshots = snapshot_source_ranks(conn)
        daily_rows = refresh_daily_stats(conn, from_date=from_date, to_date=to_date)
        # Before scores: the public ranking only counts stories that open in Vietnamese.
        language_rows = refresh_reading_language(conn)
        score_stats = refresh_story_scores(conn)
        conn.commit()
    return {
        "from_date": from_date.isoformat(),
        "to_date": to_date.isoformat(),
        "snapshots_inserted": snapshots,
        "daily_rows_upserted": daily_rows,
        "reading_language_updated": language_rows,
        **score_stats,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Refresh story analytics and BetterBox rankings")
    parser.add_argument("--days", type=int, default=30, help="Days of daily aggregates to refresh (default 30)")
    args = parser.parse_args()
    result = run_refresh(days=args.days)
    print(
        "refresh_story_analytics:",
        f"daily={result['daily_rows_upserted']}",
        f"snapshots={result['snapshots_inserted']}",
        f"ranked={result['ranked_stories']}",
        f"readers={result['stories_with_readers']}",
        f"reading_language={result['reading_language_updated']}",
    )


if __name__ == "__main__":
    main()
