#!/usr/bin/env python3
"""Automated translate/polish pipeline health audit.

Samples polished chapters from DB, runs deterministic QA, and summarizes
recent worker ctx_metrics + quality_status distribution.

Usage:
  viterbox/venv/bin/python scripts/story_pipeline/audit_pipeline_health.py
  viterbox/venv/bin/python scripts/story_pipeline/audit_pipeline_health.py --story-id <uuid> --sample 10 --json
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = Path(__file__).resolve().parent
for p in (str(ROOT), str(SCRIPT_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from check_translation_quality import run_full_quality_check
from genre_prompts import find_char_map_file, load_char_map, resolve_genre_from_context
from story_db.story_pipeline_db.db import connect


@dataclass
class StoryHealth:
    story_id: str
    title: str
    slug: str
    polished_count: int
    sampled: int = 0
    blocking: int = 0
    warnings: int = 0
    clean: int = 0
    has_char_map: bool = False
    issue_counts: dict[str, int] = field(default_factory=dict)
    sample_failures: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class HealthReport:
    stories_checked: int = 0
    chapters_sampled: int = 0
    blocking_chapters: int = 0
    warning_chapters: int = 0
    clean_chapters: int = 0
    ctx_jobs: int = 0
    ctx_alert_pct: int = 0
    ctx_high_pct: int = 0
    quality_status: dict[str, int] = field(default_factory=dict)
    stories: list[StoryHealth] = field(default_factory=list)


def _pick_chapters(
    conn,
    story_id: str,
    sample: int,
    chapter_mode: str,
    *,
    from_chapter: int | None = None,
    to_chapter: int | None = None,
) -> list[dict[str, Any]]:
    if from_chapter is not None and to_chapter is not None:
        rows = conn.execute(
            """
            SELECT id, chapter_number, polished_text_content, raw_text_content,
                   translated_text_content, quality_status, is_polished
            FROM chapters
            WHERE story_id = %s AND chapter_number BETWEEN %s AND %s
            ORDER BY chapter_number ASC
            """,
            (story_id, from_chapter, to_chapter),
        ).fetchall()
        out = [dict(r) for r in rows]
        for ch in out:
            if not (ch.get("polished_text_content") or "").strip():
                ch["_skip_reason"] = "no_polished_text"
        return out

    order = "chapter_number ASC" if chapter_mode == "early" else "chapter_number DESC"
    rows = conn.execute(
        f"""
        SELECT id, chapter_number, polished_text_content, raw_text_content,
               translated_text_content, quality_status, is_polished
        FROM chapters
        WHERE story_id = %s AND is_polished = TRUE
          AND COALESCE(length(polished_text_content), 0) > 200
        ORDER BY {order}
        LIMIT %s
        """,
        (story_id, sample),
    ).fetchall()
    return [dict(r) for r in rows]


def audit_story(
    conn,
    story: dict[str, Any],
    *,
    sample: int,
    chapter_mode: str,
    from_chapter: int | None = None,
    to_chapter: int | None = None,
) -> StoryHealth:
    sid = str(story["id"])
    char_map_path = find_char_map_file(sid, str(story.get("slug") or ""))
    char_map = load_char_map(char_map_path) if char_map_path else ""
    meta = story.get("metadata") or {}
    if not char_map and meta.get("char_map_content"):
        char_map = str(meta["char_map_content"])

    genre = resolve_genre_from_context(
        raw_language=str(story.get("raw_language") or ""),
        source_code=str(story.get("source_code") or ""),
        char_map=char_map,
    )
    health = StoryHealth(
        story_id=sid,
        title=str(story.get("title") or ""),
        slug=_story_slug(story),
        polished_count=int(story.get("polished_count") or 0),
        has_char_map=bool(char_map.strip()),
    )
    for ch in _pick_chapters(
        conn, sid, sample, chapter_mode,
        from_chapter=from_chapter, to_chapter=to_chapter,
    ):
        if ch.get("_skip_reason") == "no_polished_text":
            health.sample_failures.append({
                "chapter": int(ch.get("chapter_number") or 0),
                "blocking": [],
                "warnings": ["pending: no polished text yet"],
            })
            continue
        polished = str(ch.get("polished_text_content") or "")
        source = str(ch.get("raw_text_content") or ch.get("translated_text_content") or "")
        blocking, warnings = run_full_quality_check(
            polished,
            genre=genre,
            char_map=char_map,
            story_id=sid,
            slug=_story_slug(story),
            source_text=source,
            source_language=str(story.get("raw_language") or ""),
        )
        health.sampled += 1
        if blocking:
            health.blocking += 1
        elif warnings:
            health.warnings += 1
        else:
            health.clean += 1
        for issue in blocking + warnings:
            bucket = issue.split(":", 1)[0]
            health.issue_counts[bucket] = health.issue_counts.get(bucket, 0) + 1
        if (blocking or warnings) and len(health.sample_failures) < 3:
            health.sample_failures.append({
                "chapter": int(ch.get("chapter_number") or 0),
                "blocking": blocking[:4],
                "warnings": warnings[:4],
            })
    return health


def _story_slug(story: dict[str, Any]) -> str:
    meta = story.get("metadata") or {}
    if isinstance(meta, str):
        try:
            meta = json.loads(meta)
        except json.JSONDecodeError:
            meta = {}
    return str(meta.get("slug") or story.get("id") or "")


def _load_top_stories(conn, limit: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT s.id, s.title, s.metadata, src.code AS source_code,
               COUNT(c.id) FILTER (WHERE c.is_polished) AS polished_count
        FROM stories s
        JOIN chapters c ON c.story_id = s.id
        LEFT JOIN sources src ON src.id = s.source_id
        GROUP BY s.id, src.code
        HAVING COUNT(c.id) FILTER (WHERE c.is_polished) > 0
        ORDER BY polished_count DESC
        LIMIT %s
        """,
        (limit,),
    ).fetchall()
    out: list[dict[str, Any]] = []
    for r in rows:
        d = dict(r)
        meta = d.get("metadata") or {}
        if isinstance(meta, str):
            try:
                meta = json.loads(meta)
            except json.JSONDecodeError:
                meta = {}
        d["metadata"] = meta
        d["raw_language"] = meta.get("raw_language") or (
            "vi" if str(d.get("source_code") or "").startswith(("truyen", "docln", "hako")) else "en"
        )
        out.append(d)
    return out


def _ctx_metrics_summary(
    conn,
    limit: int = 20,
    *,
    story_id: str | None = None,
    alert_pct: int = 70,
    warn_pct: int = 80,
) -> tuple[int, int, int]:
    where = "status = 'done' AND payload ? 'ctx_metrics'"
    params: list[Any] = []
    if story_id:
        where += " AND story_id = %s::uuid"
        params.append(story_id)
    params.append(limit)
    rows = conn.execute(
        f"""
        SELECT payload->'ctx_metrics' AS ctx
        FROM story_jobs
        WHERE {where}
        ORDER BY updated_at DESC
        LIMIT %s
        """,
        tuple(params),
    ).fetchall()
    alert = warn = 0
    for r in rows:
        ctx = r["ctx"] or {}
        pct = int(ctx.get("ctx_pct_max") or 0)
        if pct >= warn_pct:
            warn += 1
        elif pct >= alert_pct:
            alert += 1
    return len(rows), alert, warn


def _quality_status_counts(conn) -> dict[str, int]:
    rows = conn.execute(
        """
        SELECT COALESCE(quality_status, 'unknown') AS st, COUNT(*) AS n
        FROM chapters
        WHERE is_polished = TRUE
        GROUP BY 1
        ORDER BY n DESC
        """
    ).fetchall()
    return {str(r["st"]): int(r["n"]) for r in rows}


def run_audit(
    *,
    story_ids: list[str],
    story_limit: int,
    sample: int,
    chapter_mode: str,
    from_chapter: int | None = None,
    to_chapter: int | None = None,
) -> HealthReport:
    report = HealthReport()
    sid_for_ctx = story_ids[0] if len(story_ids) == 1 else None
    with connect() as conn:
        report.quality_status = _quality_status_counts(conn)
        report.ctx_jobs, report.ctx_alert_pct, report.ctx_high_pct = _ctx_metrics_summary(
            conn, story_id=sid_for_ctx,
        )
        if story_ids:
            stories = []
            for sid in story_ids:
                row = conn.execute(
                    """
                    SELECT s.id, s.title, s.metadata, src.code AS source_code
                    FROM stories s
                    LEFT JOIN sources src ON src.id = s.source_id
                    WHERE s.id = %s
                    """,
                    (sid,),
                ).fetchone()
                if not row:
                    continue
                d = dict(row)
                pc = conn.execute(
                    "SELECT COUNT(*) AS n FROM chapters WHERE story_id = %s AND is_polished",
                    (sid,),
                ).fetchone()
                d["polished_count"] = int(pc["n"] if pc else 0)
                d["metadata"] = d.get("metadata") or {}
                d["raw_language"] = (d["metadata"] or {}).get("raw_language") or "en"
                stories.append(d)
        else:
            stories = _load_top_stories(conn, story_limit)

        for story in stories:
            health = audit_story(
                conn, story, sample=sample, chapter_mode=chapter_mode,
                from_chapter=from_chapter, to_chapter=to_chapter,
            )
            report.stories.append(health)
            report.stories_checked += 1
            report.chapters_sampled += health.sampled
            report.blocking_chapters += health.blocking
            report.warning_chapters += health.warnings
            report.clean_chapters += health.clean
    return report


def print_report(report: HealthReport) -> None:
    print("\n=== PIPELINE HEALTH AUDIT ===\n")
    print(
        f"Stories: {report.stories_checked} | Chapters sampled: {report.chapters_sampled} | "
        f"blocking: {report.blocking_chapters} | warnings: {report.warning_chapters} | clean: {report.clean_chapters}"
    )
    print(
        f"Recent ctx_metrics jobs: {report.ctx_jobs} | "
        f"ctx>=70%: {report.ctx_alert_pct} | ctx>=80%: {report.ctx_high_pct}"
    )
    if report.quality_status:
        qs = ", ".join(f"{k}:{v}" for k, v in sorted(report.quality_status.items(), key=lambda x: -x[1])[:6])
        print(f"quality_status (polished): {qs}")
    print()
    hdr = f"{'story':<36} {'pol':>4} {'smp':>3} {'blk':>3} {'wrn':>3} {'ok':>3} {'cm':>2}  top issues"
    print(hdr)
    print("-" * len(hdr))
    for s in report.stories:
        top = sorted(s.issue_counts.items(), key=lambda x: -x[1])[:3]
        top_s = ", ".join(f"{k}:{v}" for k, v in top) or "-"
        cm = "Y" if s.has_char_map else "N"
        title = (s.title or s.slug)[:34]
        print(
            f"{title:<36} {s.polished_count:>4} {s.sampled:>3} {s.blocking:>3} "
            f"{s.warnings:>3} {s.clean:>3} {cm:>2}  {top_s}"
        )
        for fail in s.sample_failures[:2]:
            print(f"    ch{fail['chapter']:04d} block={fail['blocking']} warn={fail['warnings']}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Automated translate/polish health audit")
    parser.add_argument("--story-id", action="append", default=[], help="Limit to story UUID(s)")
    parser.add_argument("--story-limit", type=int, default=5, help="Top N polished stories when no --story-id")
    parser.add_argument("--sample", type=int, default=5, help="Chapters to sample per story")
    parser.add_argument("--chapter-mode", choices=("recent", "early"), default="recent")
    parser.add_argument("--from-chapter", type=int, default=0, help="Audit fixed chapter range (with --to-chapter)")
    parser.add_argument("--to-chapter", type=int, default=0)
    parser.add_argument("--json", action="store_true", help="JSON output")
    args = parser.parse_args()
    from_ch = args.from_chapter if args.from_chapter > 0 else None
    to_ch = args.to_chapter if args.to_chapter > 0 else None
    report = run_audit(
        story_ids=args.story_id,
        story_limit=args.story_limit,
        sample=args.sample,
        chapter_mode=args.chapter_mode,
        from_chapter=from_ch,
        to_chapter=to_ch,
    )
    if args.json:
        print(json.dumps(asdict(report), ensure_ascii=False, indent=2))
    else:
        print_report(report)
        if report.chapters_sampled == 0:
            print("\n[WARN] No polished chapters found — is story-db running?")
            sys.exit(1)


if __name__ == "__main__":
    main()
