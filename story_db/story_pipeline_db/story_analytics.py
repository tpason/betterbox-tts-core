"""Shared helpers for story reading analytics and source rank snapshots."""

from __future__ import annotations

from typing import Any


def record_source_rank_snapshot(
    conn: Any,
    *,
    story_id: str,
    source_code: str,
    rank_name: str | None,
    rank_position: int | None,
) -> bool:
    """Insert snapshot when crawl rank is present and not duplicated recently."""
    if not story_id or not source_code or rank_position is None or rank_position < 1:
        return False

    row = conn.execute(
        """
        INSERT INTO story_source_rank_snapshots (story_id, source_code, rank_name, rank_position, captured_at)
        SELECT %(story_id)s::uuid, %(source_code)s, %(rank_name)s, %(rank_position)s, now()
        WHERE NOT EXISTS (
            SELECT 1
            FROM story_source_rank_snapshots snap
            WHERE snap.story_id = %(story_id)s::uuid
              AND snap.source_code = %(source_code)s
              AND snap.rank_name IS NOT DISTINCT FROM %(rank_name)s
              AND snap.rank_position IS NOT DISTINCT FROM %(rank_position)s
              AND snap.captured_at >= now() - INTERVAL '6 hours'
        )
        RETURNING id
        """,
        {
            "story_id": story_id,
            "source_code": source_code,
            "rank_name": rank_name,
            "rank_position": rank_position,
        },
    ).fetchone()
    return row is not None
