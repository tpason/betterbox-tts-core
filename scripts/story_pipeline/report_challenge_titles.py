#!/usr/bin/env python3
"""READ-ONLY report of stories whose stored title was captured from a challenge page.

P1-A re-scope: these are REAL stories with corrupted TITLES (not junk shells), so the
remedy is title repair, never quarantine. This script only READS the DB and proposes a
repaired title per story (derived from the source URL slug). It applies NOTHING.

Usage:
  STORY_DATABASE_URL=... python scripts/story_pipeline/report_challenge_titles.py \
      [--limit N] [--output PATH]
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.story_pipeline.raw_content_validator import looks_like_challenge_title  # noqa: E402


def _connect(dsn: str):
    try:
        import psycopg

        return psycopg.connect(dsn, connect_timeout=5)
    except Exception:
        import psycopg2

        return psycopg2.connect(dsn, connect_timeout=5)


def propose_title_from_url(source_url: str | None) -> str | None:
    """Best-effort repaired title from the URL slug (e.g. .../fiction/123/the-great-war)."""
    if not source_url:
        return None
    path = re.sub(r"[?#].*$", "", source_url).rstrip("/")
    seg = path.rsplit("/", 1)[-1] if "/" in path else ""
    seg = re.sub(r"^\d+[-_]?", "", seg)  # strip leading numeric id
    seg = seg.replace("-", " ").replace("_", " ").strip()
    if not seg or seg.isdigit():
        return None
    return seg.title()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0, help="0 = all")
    ap.add_argument("--output", default="")
    args = ap.parse_args()

    dsn = os.environ.get("STORY_DATABASE_URL")
    if not dsn:
        print("STORY_DATABASE_URL not set", file=sys.stderr)
        return 2

    conn = _connect(dsn)
    cur = conn.cursor()
    cur.execute(
        """
        SELECT s.id, s.title, s.source_url, s.source_story_id, s.total_chapters,
               COALESCE(src.code, ''),
               (SELECT count(*) FROM chapters c WHERE c.story_id = s.id AND c.is_downloaded)
        FROM stories s
        LEFT JOIN sources src ON src.id = s.source_id
        """
    )
    rows = cur.fetchall()
    conn.close()

    flagged = [r for r in rows if looks_like_challenge_title(r[1])]
    total_dl = sum(r[6] for r in flagged)
    repairable = [r for r in flagged if propose_title_from_url(r[2])]

    lines: list[str] = []
    w = lines.append
    w("# P1-A — Challenge-Title Repair Report (READ-ONLY)")
    w("")
    w(f"- Stories scanned: **{len(rows)}**")
    w(f"- Challenge-title stories: **{len(flagged)}**")
    w(f"- Downloaded chapters under them (would be LOST if quarantined): **{total_dl}**")
    w(f"- Repairable title from URL slug: **{len(repairable)}** / {len(flagged)}")
    w("")
    w("> Remedy = retitle (re-extract from source), NOT quarantine. This report applies nothing.")
    w("")
    w("| story_id | source | downloaded | total | proposed_title (from slug) |")
    w("|---|---|---:|---:|---|")
    sample = flagged if args.limit == 0 else flagged[: args.limit]
    for sid, _title, url, _ssid, total, src, dl in sample:
        prop = propose_title_from_url(url) or "— (needs source re-fetch) —"
        w(f"| {sid} | {src} | {dl} | {total or 0} | {prop} |")

    out = "\n".join(lines) + "\n"
    if args.output:
        Path(args.output).write_text(out, encoding="utf-8")
        print(f"Wrote report → {args.output}")
    # Always print the summary (first ~12 lines) to stdout.
    print("\n".join(lines[:12]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
