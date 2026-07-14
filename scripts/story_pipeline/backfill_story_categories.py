#!/usr/bin/env python3
"""Backfill canonical browse categories for existing stories.

Re-maps ``stories.category`` + ``metadata.tags`` (+ title/description hints)
through ``category_taxonomy`` and calls ``sync_story_categories`` (replace M2M).

Usage:
  # Dry-run report
  viterbox/venv/bin/python scripts/story_pipeline/backfill_story_categories.py --dry-run

  # Apply
  viterbox/venv/bin/python scripts/story_pipeline/backfill_story_categories.py --apply

  # Optional: re-fetch TruyenFull catalog tags when category text empty
  viterbox/venv/bin/python scripts/story_pipeline/backfill_story_categories.py --apply --refetch-empty-catalog
"""
from __future__ import annotations

import argparse
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from story_db.story_pipeline_db import repository as repo  # noqa: E402
from story_db.story_pipeline_db.category_taxonomy import (  # noqa: E402
    BROWSE_SLUGS,
    PRIMARY_FALLBACK_SLUG,
    collect_canonical_slugs,
    pick_primary,
)
from story_db.story_pipeline_db.db import connect  # noqa: E402

META_PRIMARY_SLUGS = frozenset(
    {"original", "english", "royal-road", "ongoing", "completed", "fan-fiction", "classic"}
)


def load_stories(*, source: str | None, limit: int) -> list[dict[str, Any]]:
    sql = """
        SELECT
            s.id,
            s.title,
            s.description,
            s.category,
            s.metadata,
            s.language,
            s.primary_category_id,
            src.code AS source_code,
            c.slug AS primary_slug,
            c.name AS primary_name
        FROM stories s
        JOIN sources src ON src.id = s.source_id
        LEFT JOIN categories c ON c.id = s.primary_category_id
        WHERE s.is_active = TRUE
    """
    params: list[Any] = []
    if source:
        sql += " AND src.code = %s"
        params.append(source)
    sql += " ORDER BY src.code, s.title"
    if limit > 0:
        sql += " LIMIT %s"
        params.append(limit)
    with connect() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [dict(row) for row in rows]


def story_source_names(story: dict[str, Any]) -> list[str]:
    names = repo.split_category_names(story.get("category"))
    meta = story.get("metadata") or {}
    for key in ("tags", "source_tags"):
        for tag in meta.get(key) or []:
            if isinstance(tag, str):
                names.extend(repo.split_category_names(tag))
    return list(dict.fromkeys(names))


def refetch_truyenfull_tags(story: dict[str, Any], *, timeout: int = 20) -> list[str]:
    url = ""
    with connect() as conn:
        row = conn.execute("SELECT source_url FROM stories WHERE id = %s", (story["id"],)).fetchone()
        if row:
            url = str(row["source_url"] or "")
    if not url:
        return []
    try:
        from scripts.story_pipeline.crawl_truyenfull_today_chapters import parse_catalog

        catalog = parse_catalog(url, timeout=timeout, retries=2, retry_sleep=1.0)
        return list(catalog.get("tags") or [])
    except Exception as exc:
        print(f"[WARN] refetch failed {story.get('title')}: {type(exc).__name__}: {exc}")
        return []


def plan_story(
    story: dict[str, Any],
    *,
    refetch_empty: bool,
) -> dict[str, Any]:
    names = story_source_names(story)
    fetched: list[str] = []
    if (
        refetch_empty
        and story.get("source_code") == "truyenfull_today"
        and not names
    ):
        fetched = refetch_truyenfull_tags(story)
        names = list(dict.fromkeys([*names, *fetched]))

    slugs = collect_canonical_slugs(
        category=story.get("category") or "",
        tags=names,
        title=story.get("title") or "",
        description=story.get("description") or "",
        source_code=story.get("source_code") or "",
        language=story.get("language") or "",
    )
    if not slugs:
        slugs = collect_canonical_slugs(
            title=story.get("title") or "",
            description=story.get("description") or "",
            source_code=story.get("source_code") or "",
            language=story.get("language") or "",
        )
    primary = pick_primary(slugs)
    return {
        "story_id": str(story["id"]),
        "title": story.get("title") or "",
        "source_code": story.get("source_code") or "",
        "old_primary": story.get("primary_slug") or "",
        "new_primary": primary,
        "new_slugs": slugs or [PRIMARY_FALLBACK_SLUG],
        "source_names": names,
        "refetched": bool(fetched),
        "changed": (story.get("primary_slug") or "") != primary,
    }


def apply_plan(plan: dict[str, Any], story: dict[str, Any]) -> None:
    from psycopg.types.json import Jsonb

    from story_db.story_pipeline_db.category_taxonomy import (
        browse_display_name,
        canonical_to_pipeline_genre,
    )

    # Pass canonical display names so sync remaps 1:1 to planned browse slugs
    # (title-inferred genres survive even when source tags were junk-only).
    names = [browse_display_name(s) for s in plan["new_slugs"]]
    repo.sync_story_categories(
        plan["story_id"],
        names,
        language=story.get("language"),
    )
    pipeline = canonical_to_pipeline_genre(plan["new_primary"])
    patch: dict[str, Any] = {"source_tags": plan["source_names"]}
    if pipeline:
        patch["pipeline_genre"] = pipeline
        patch["genre"] = pipeline
    with connect() as conn:
        conn.execute(
            """
            UPDATE stories
            SET metadata = COALESCE(metadata, '{}'::jsonb) || %s::jsonb,
                updated_at = now()
            WHERE id = %s
            """,
            (Jsonb(patch), plan["story_id"]),
        )


def print_distribution(label: str, counter: Counter[str]) -> None:
    print(f"\n=== {label} ===")
    for slug, n in counter.most_common(30):
        print(f"  {slug or '(none)'}: {n}")


def verify_acceptance() -> dict[str, Any]:
    with connect() as conn:
        total = conn.execute(
            "SELECT COUNT(*) AS n FROM stories WHERE is_active"
        ).fetchone()["n"]
        meta = conn.execute(
            """
            SELECT COUNT(*) AS n
            FROM stories s
            JOIN categories c ON c.id = s.primary_category_id
            WHERE s.is_active AND c.slug = ANY(%s)
            """,
            (list(META_PRIMARY_SLUGS),),
        ).fetchone()["n"]
        tf = conn.execute(
            """
            SELECT
              COUNT(*) AS n,
              COUNT(s.primary_category_id) AS with_primary,
              COUNT(*) FILTER (WHERE c.slug IS NOT NULL AND c.slug <> 'khac') AS non_khac
            FROM stories s
            JOIN sources src ON src.id = s.source_id
            LEFT JOIN categories c ON c.id = s.primary_category_id
            WHERE s.is_active AND src.code = 'truyenfull_today'
            """
        ).fetchone()
        fq = conn.execute(
            """
            SELECT
              COUNT(*) AS n,
              COUNT(s.primary_category_id) AS with_primary
            FROM stories s
            JOIN sources src ON src.id = s.source_id
            WHERE s.is_active AND src.code = 'fanqie'
            """
        ).fetchone()
        non_canon = conn.execute(
            """
            SELECT COUNT(*) AS n
            FROM story_categories sc
            JOIN stories s ON s.id = sc.story_id
            JOIN categories c ON c.id = sc.category_id
            WHERE s.is_active
              AND (
                c.is_excluded
                OR COALESCE(c.metadata->>'kind', '') IS DISTINCT FROM 'browse'
                OR c.slug <> ALL(%s)
              )
            """,
            (list(BROWSE_SLUGS),),
        ).fetchone()["n"]
        dist = conn.execute(
            """
            SELECT c.slug, COUNT(*) AS n
            FROM stories s
            JOIN categories c ON c.id = s.primary_category_id
            WHERE s.is_active
            GROUP BY c.slug
            ORDER BY n DESC
            """
        ).fetchall()
    return {
        "total": total,
        "meta_primary": meta,
        "meta_share": (meta / total) if total else 0,
        "truyenfull": dict(tf),
        "fanqie": dict(fq),
        "non_canonical_links": non_canon,
        "distribution": [dict(r) for r in dist],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Backfill canonical story categories.")
    parser.add_argument("--dry-run", action="store_true", help="Report only (default if --apply omitted).")
    parser.add_argument("--apply", action="store_true", help="Write changes to DB.")
    parser.add_argument("--source", default="", help="Limit to one source_code.")
    parser.add_argument("--limit", type=int, default=0, help="Max stories (0 = all).")
    parser.add_argument(
        "--refetch-empty-catalog",
        action="store_true",
        help="Re-fetch TruyenFull catalog tags when category text empty (slow).",
    )
    parser.add_argument("--sleep", type=float, default=0.0, help="Sleep between refetch calls.")
    args = parser.parse_args()
    if not args.apply:
        args.dry_run = True

    stories = load_stories(source=args.source or None, limit=args.limit)
    print(f"stories={len(stories)} dry_run={args.dry_run} refetch={args.refetch_empty_catalog}")

    before = Counter((s.get("primary_slug") or "") for s in stories)
    print_distribution("BEFORE primary", before)

    plans: list[dict[str, Any]] = []
    after = Counter()
    changed = 0
    for i, story in enumerate(stories, start=1):
        plan = plan_story(story, refetch_empty=args.refetch_empty_catalog)
        plans.append(plan)
        after[plan["new_primary"]] += 1
        if plan["changed"]:
            changed += 1
        if args.apply:
            apply_plan(plan, story)
        if args.refetch_empty_catalog and plan["refetched"] and args.sleep:
            time.sleep(args.sleep)
        if i % 50 == 0 or i == len(stories):
            print(f"[progress] {i}/{len(stories)} changed={changed}")

    print_distribution("AFTER primary (planned)" if args.dry_run else "AFTER primary (applied)", after)
    print(f"\nchanged_primary={changed}/{len(stories)}")

    # Sample changes
    samples = [p for p in plans if p["changed"]][:15]
    if samples:
        print("\n=== sample changes ===")
        for p in samples:
            print(
                f"  [{p['source_code']}] {p['title'][:50]!r}: "
                f"{p['old_primary'] or '(none)'} → {p['new_primary']} "
                f"slugs={p['new_slugs']}"
            )

    if args.apply:
        report = verify_acceptance()
        print("\n=== acceptance ===")
        print(f"total_active={report['total']}")
        print(f"meta_primary={report['meta_primary']} share={report['meta_share']:.1%}")
        print(f"truyenfull={report['truyenfull']}")
        print(f"fanqie={report['fanqie']}")
        print(f"non_canonical_links={report['non_canonical_links']}")
        print_distribution("LIVE primary", Counter({r["slug"]: r["n"] for r in report["distribution"]}))
        if report["meta_share"] >= 0.05:
            print("[WARN] meta primary share still >= 5%")
        if report["non_canonical_links"]:
            print(f"[WARN] non-canonical story_categories links remain: {report['non_canonical_links']}")
        tf = report["truyenfull"]
        if tf["n"] and tf["with_primary"] / tf["n"] < 0.9:
            print("[WARN] truyenfull primary coverage < 90%")
        fq = report["fanqie"]
        if fq["n"] and fq["with_primary"] / fq["n"] < 0.9:
            print("[WARN] fanqie primary coverage < 90%")


if __name__ == "__main__":
    main()
