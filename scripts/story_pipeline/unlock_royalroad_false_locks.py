#!/usr/bin/env python3
"""Clear false-positive Royal Road chapter locks (locked_or_paywall with no real paywall).

Usage:
  viterbox/venv/bin/python scripts/story_pipeline/unlock_royalroad_false_locks.py
  viterbox/venv/bin/python scripts/story_pipeline/unlock_royalroad_false_locks.py --apply
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from story_db.story_pipeline_db.db import connect  # noqa: E402

_COUNT_SQL = """
SELECT COUNT(*) AS n
FROM chapters c
JOIN stories s ON s.id = c.story_id
JOIN sources src ON src.id = s.source_id
WHERE src.code = 'royalroad'
  AND c.is_locked = TRUE
  AND c.lock_reason = 'locked_or_paywall'
"""

_UNLOCK_SQL = """
UPDATE chapters c
SET is_locked = FALSE,
    lock_reason = NULL,
    updated_at = NOW()
FROM stories s
JOIN sources src ON src.id = s.source_id
WHERE c.story_id = s.id
  AND src.code = 'royalroad'
  AND c.is_locked = TRUE
  AND c.lock_reason = 'locked_or_paywall'
"""


def main() -> None:
    parser = argparse.ArgumentParser(description="Unlock Royal Road false-positive chapter locks.")
    parser.add_argument("--apply", action="store_true", help="Apply changes (default: dry-run).")
    args = parser.parse_args()

    with connect() as conn:
        with conn.cursor() as cur:
            cur.execute(_COUNT_SQL)
            count = int(cur.fetchone()["n"])
        print(f"[{'APPLY' if args.apply else 'DRY-RUN'}] royalroad locked_or_paywall chapters: {count}")
        if not count:
            return
        if args.apply:
            with conn.cursor() as cur:
                cur.execute(_UNLOCK_SQL)
            conn.commit()
            print(f"[DONE] unlocked {count} chapters")


if __name__ == "__main__":
    main()
