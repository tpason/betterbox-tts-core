#!/usr/bin/env python3
"""Recompute BetterBox unified ranking across multi-source crawl ranks.

Problem: ``stories.rank_position`` is overwritten by whichever source last crawled
(Royal Road #1 and TruyenFull #1 are not comparable; captcha titles pollute boards).

Solution: write BetterBox-native dense ``reader_rank`` from a blended hot score.
Crawl ``rank_position`` and engagement ``reader_score`` are left untouched
(engagement still drives sort=hot; unified score lives in metadata).

Score (higher = hotter → better / lower reader_rank):
  source_hot   0–100  percentile within each source (best recent rank), avg sources
  content      0–60   raw depth + polish ratio + audio bonus
  reader       0–50   existing engagement score (capped)
  penalty             junk title / empty raw

Usage:
  viterbox/venv/bin/python scripts/story_pipeline/recompute_unified_rank.py
  viterbox/venv/bin/python scripts/story_pipeline/recompute_unified_rank.py --write
  viterbox/venv/bin/python scripts/story_pipeline/recompute_unified_rank.py --write --top 40
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from story_db.story_pipeline_db.db import connect  # noqa: E402

# Titles that are crawl failures / not real novels.
_JUNK_TITLE_RE = re.compile(
    r"(?i)"
    r"(one moment\s*[—\-].*checking your connection)"
    r"|(cloudflare|just a moment|attention required)"
    r"|(^here$)|(^untitled$)"
    r"|(tìm truyện với từ khoá)"
    r"|(access denied)|(error\s*4\d\d)"
)


def is_junk_title(title: str) -> bool:
    t = (title or "").strip()
    if len(t) < 2:
        return True
    if _JUNK_TITLE_RE.search(t):
        return True
    # Mostly punctuation / digits
    letters = sum(1 for ch in t if ch.isalpha())
    return letters < 3


def source_percentile(rank_position: int, source_max: int) -> float:
    """Map source board rank → 0..100 (1 = best)."""
    if rank_position < 1 or source_max < 1:
        return 0.0
    span = max(source_max, rank_position, 20)
    return max(0.0, min(100.0, 100.0 * (1.0 - (rank_position - 1) / span)))


def content_points(*, raw: int, polished: int, audio: int) -> float:
    if raw <= 0:
        return 0.0
    polish_ratio = min(1.0, polished / max(raw, 1))
    depth = min(raw, 200) / 40.0  # up to 5
    return (
        15.0  # has usable raw
        + 25.0 * polish_ratio
        + (8.0 if audio > 0 else 0.0)
        + depth
    )


def blend_score(
    *,
    source_hot: float,
    content: float,
    reader: float,
    junk: bool,
    raw: int,
    polished: int = 0,
) -> float:
    # Weights: discovery signal + pipeline readiness + engagement.
    score = 0.45 * source_hot + 0.35 * content + 0.20 * min(50.0, max(0.0, reader))
    if junk:
        # Captcha/search titles are common crawl rot — bury empty shells,
        # but keep real polished books discoverable (fix title separately).
        if polished >= 10 or raw >= 80:
            score -= 12.0
        else:
            score -= 120.0
    if raw <= 0:
        score -= 40.0
    return round(score, 4)


def fetch_source_caps(conn) -> dict[str, int]:
    rows = conn.execute(
        """
        SELECT source_code, MAX(rank_position)::int AS mx
        FROM story_source_rank_snapshots
        WHERE rank_position IS NOT NULL AND rank_position > 0
          AND captured_at >= now() - INTERVAL '90 days'
        GROUP BY source_code
        """
    ).fetchall()
    return {str(r["source_code"]): int(r["mx"] or 1) for r in rows}


def fetch_best_source_ranks(conn) -> dict[str, list[tuple[str, int]]]:
    """story_id -> [(source_code, best_rank_position), ...] from recent snapshots."""
    rows = conn.execute(
        """
        SELECT story_id::text AS story_id, source_code, MIN(rank_position)::int AS best_rank
        FROM story_source_rank_snapshots
        WHERE rank_position IS NOT NULL AND rank_position > 0
          AND captured_at >= now() - INTERVAL '90 days'
        GROUP BY story_id, source_code
        """
    ).fetchall()
    out: dict[str, list[tuple[str, int]]] = {}
    for r in rows:
        out.setdefault(str(r["story_id"]), []).append(
            (str(r["source_code"]), int(r["best_rank"]))
        )
    return out


def fetch_story_rows(conn) -> list[dict[str, Any]]:
    return list(
        conn.execute(
            """
            SELECT
              s.id::text AS id,
              s.title,
              coalesce(s.language, '') AS language,
              coalesce(s.reader_score, 0)::float AS reader_score,
              coalesce(s.reader_count_30d, 0)::int AS reader_count_30d,
              coalesce(s.reader_count_total, 0)::int AS reader_count_total,
              s.reader_rank AS old_reader_rank,
              s.rank_position AS crawl_rank,
              count(*) FILTER (WHERE coalesce(c.raw_text_content, '') <> '')::int AS raw_n,
              count(*) FILTER (
                WHERE c.is_polished AND coalesce(c.polished_text_content, '') <> ''
              )::int AS polished_n,
              count(*) FILTER (WHERE c.is_audio_generated)::int AS audio_n
            FROM stories s
            LEFT JOIN chapters c ON c.story_id = s.id
            WHERE s.is_active = TRUE
            GROUP BY s.id
            """
        )
    )


def compute_rows(conn) -> list[dict[str, Any]]:
    caps = fetch_source_caps(conn)
    by_story = fetch_best_source_ranks(conn)
    stories = fetch_story_rows(conn)
    computed: list[dict[str, Any]] = []
    for s in stories:
        sid = s["id"]
        pairs = by_story.get(sid) or []
        # Fallback: current crawl rank_position via join already on story — use crawl_rank
        # with unknown source → weak signal only.
        percentiles: list[float] = []
        for src, best in pairs:
            percentiles.append(source_percentile(best, caps.get(src, max(best, 50))))
        if not percentiles and s.get("crawl_rank"):
            percentiles.append(source_percentile(int(s["crawl_rank"]), 100))
        source_hot = sum(percentiles) / len(percentiles) if percentiles else 0.0
        raw = int(s["raw_n"] or 0)
        pol = int(s["polished_n"] or 0)
        aud = int(s["audio_n"] or 0)
        content = content_points(raw=raw, polished=pol, audio=aud)
        junk = is_junk_title(str(s.get("title") or ""))
        # Prefer raw engagement counts — reader_score may be analytics or legacy
        # and must not circular-feed after older script versions wrote into it.
        engage = float(s.get("reader_count_30d") or 0) + 0.1 * float(
            s.get("reader_count_total") or 0
        )
        score = blend_score(
            source_hot=source_hot,
            content=content,
            reader=engage,
            junk=junk,
            raw=raw,
            polished=pol,
        )
        computed.append(
            {
                **s,
                "source_hot": round(source_hot, 2),
                "content_pts": round(content, 2),
                "junk": junk,
                "unified_score": score,
                "source_n": len(pairs),
            }
        )
    computed.sort(
        key=lambda r: (-r["unified_score"], -int(r["raw_n"] or 0), r["id"])
    )
    for i, row in enumerate(computed, start=1):
        row["new_reader_rank"] = i
    return computed


def apply_ranks(conn, rows: list[dict[str, Any]]) -> int:
    """Write dense reader_rank only; keep engagement reader_score intact."""
    updated = 0
    for row in rows:
        conn.execute(
            """
            UPDATE stories
            SET reader_rank = %(rank)s,
                reader_stats_updated_at = now(),
                metadata = coalesce(metadata, '{}'::jsonb) || %(meta)s::jsonb
            WHERE id = %(id)s::uuid
            """,
            {
                "id": row["id"],
                "rank": row["new_reader_rank"],
                "meta": json.dumps(
                    {
                        "unified_rank_score": row["unified_score"],
                        "unified_rank_components": {
                            "source_hot": row["source_hot"],
                            "content": row["content_pts"],
                            "junk": row["junk"],
                            "source_n": row["source_n"],
                        },
                        "unified_rank_version": "v1",
                    }
                ),
            },
        )
        updated += 1
    return updated


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--write", action="store_true", help="Persist reader_rank/score")
    p.add_argument("--top", type=int, default=30, help="Print top N preview")
    p.add_argument(
        "--json-out",
        default="",
        help="Optional path for full ranked JSON (large)",
    )
    args = p.parse_args()

    with connect() as conn:
        rows = compute_rows(conn)
        top_n = max(1, args.top)
        print(
            f"unified_rank v1 stories={len(rows)} "
            f"junk={sum(1 for r in rows if r['junk'])} "
            f"write={'yes' if args.write else 'dry-run'}"
        )
        print(
            f"{'rk':>4} {'score':>8} {'srcH':>5} {'cnt':>5} {'raw':>5} {'pol':>4}  title"
        )
        print("-" * 100)
        for r in rows[:top_n]:
            flag = " [JUNK]" if r["junk"] else ""
            print(
                f"{r['new_reader_rank']:4d} {r['unified_score']:8.2f} "
                f"{r['source_hot']:5.1f} {r['content_pts']:5.1f} "
                f"{r['raw_n']:5d} {r['polished_n']:4d}  "
                f"{(r['title'] or '')[:52]}{flag}"
            )

        # Show where Soldier / Voidwalker land
        for needle in ("0f3e3695-cb82-4e51-bc60-9d766c206f4e", "a83931af-5b51-42bb-a2d0-08d64898898c"):
            hit = next((r for r in rows if r["id"] == needle), None)
            if hit:
                print(
                    f"anchor {needle[:8]}… → reader_rank={hit['new_reader_rank']} "
                    f"score={hit['unified_score']} raw={hit['raw_n']} pol={hit['polished_n']}"
                )

        if args.json_out:
            Path(args.json_out).write_text(
                json.dumps(
                    [
                        {
                            "id": r["id"],
                            "title": r["title"],
                            "reader_rank": r["new_reader_rank"],
                            "score": r["unified_score"],
                            "source_hot": r["source_hot"],
                            "content": r["content_pts"],
                            "raw": r["raw_n"],
                            "polished": r["polished_n"],
                            "junk": r["junk"],
                        }
                        for r in rows
                    ],
                    ensure_ascii=False,
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )
            print(f"wrote {args.json_out}")

        if args.write:
            n = apply_ranks(conn, rows)
            conn.commit()
            print(f"UPDATED reader_rank for {n} stories")
        else:
            print("dry-run only — pass --write to persist")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
