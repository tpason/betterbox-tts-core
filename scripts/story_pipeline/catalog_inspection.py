#!/usr/bin/env python3
"""Read-only catalog inspection with an honestly-identified crawler.

Given a source + story URL, fetch the story's own catalog/TOC page with an honest
bot User-Agent (``crawl_utils.make_inspection_session``), reuse the existing source
parser to list chapters, and compare against what the database already has. No DB
writes, no chapter-body downloads, no browser impersonation. A source whose policy
is not AVAILABLE for catalog inspection is skipped; an honest request that is denied
(HTTP 401/403/451) returns BLOCKED and the caller stops — it is never retried with a
browser UA.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import requests

from scripts.story_pipeline import crawl_utils
from scripts.story_pipeline import source_access_policy as policy

# Source -> parser callable(story_url, *, session, **kw) -> catalog dict with "chapters".
# Imported lazily to avoid heavy imports when only the policy table is needed.


@dataclass
class InspectionResult:
    source: str
    story_url: str
    status: str  # INSPECTED | BLOCKED | SKIPPED_POLICY | FETCH_ERROR
    http_status: int | None = None
    catalog_chapter_count: int = 0
    catalog_max_number: int = 0
    db_have: int = 0
    new_chapters: int = 0          # catalog chapters beyond what the DB holds
    new_chapter_ids: list[str] = field(default_factory=list)
    note: str = ""


def _probe_status(url: str, session: requests.Session, timeout: int = 20) -> int | None:
    """Single honest request (no retries) to classify a failure's HTTP status."""
    try:
        resp = session.get(url, timeout=timeout)
        return resp.status_code
    except requests.RequestException as exc:
        resp = getattr(exc, "response", None)
        return getattr(resp, "status_code", None)


def _parse_catalog(source: str, story_url: str, session: requests.Session, max_pages: int) -> dict:
    if source == "docln":
        from scripts.story_pipeline.crawl_docln_chapters import parse_catalog
        return parse_catalog(story_url, session=session)
    if source == "truyenfull_today":
        from scripts.story_pipeline.crawl_truyenfull_today_chapters import parse_catalog
        return parse_catalog(story_url, max_pages=max_pages, session=session)
    raise ValueError(f"No honest catalog-inspection parser wired for source: {source}")


def inspect(
    source: str,
    story_url: str,
    db_chapter_numbers: set[int] | None = None,
    *,
    max_pages: int = 0,
) -> InspectionResult:
    """Inspect one story's catalog read-only and compare to the DB chapter numbers."""
    db_numbers = db_chapter_numbers or set()
    db_have = len(db_numbers)

    if not policy.catalog_inspection_allowed(source):
        p = policy.get_policy(source)
        return InspectionResult(
            source, story_url, "SKIPPED_POLICY", db_have=db_have,
            note=f"catalog_inspection={p.catalog_inspection.value}: {p.note}",
        )

    session = crawl_utils.make_inspection_session()
    try:
        try:
            catalog = _parse_catalog(source, story_url, session, max_pages)
        except Exception as exc:  # noqa: BLE001 — classify via an honest status probe
            code = _probe_status(story_url, session)
            if policy.mark_blocked_from_status(code):
                return InspectionResult(
                    source, story_url, "BLOCKED", http_status=code, db_have=db_have,
                    note=f"Honest request denied (HTTP {code}); not retried with a browser UA.",
                )
            return InspectionResult(
                source, story_url, "FETCH_ERROR", http_status=code, db_have=db_have,
                note=f"{type(exc).__name__}: {exc}",
            )
    finally:
        session.close()

    chapters = catalog.get("chapters") or []
    numbers = [getattr(c, "number", None) or (c.get("number") if isinstance(c, dict) else None)
               for c in chapters]
    numbers = [n for n in numbers if isinstance(n, int)]
    catalog_count = len(chapters)
    catalog_max = max(numbers) if numbers else 0

    def _cid(c):
        return getattr(c, "source_chapter_id", None) or (
            c.get("source_chapter_id") if isinstance(c, dict) else None) or ""

    db_max = max(db_numbers) if db_numbers else 0
    new_items = [c for c, n in zip(chapters, numbers) if n > db_max] if numbers else []
    # Fall back to count-based delta if numbering is absent.
    new_count = len(new_items) if numbers else max(0, catalog_count - db_have)

    return InspectionResult(
        source, story_url, "INSPECTED", http_status=200,
        catalog_chapter_count=catalog_count, catalog_max_number=catalog_max,
        db_have=db_have, new_chapters=new_count,
        new_chapter_ids=[str(_cid(c)) for c in new_items[:20]],
        note=catalog.get("title", "")[:60] if isinstance(catalog, dict) else "",
    )
