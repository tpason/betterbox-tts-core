#!/usr/bin/env python3
"""Discover + register + crawl Fanqie novels via mirror API (no paywall).

Use content keywords (直播算命, 玄学直播, ...) to find similar books, probe ch.11
access, then crawl completed titles with full chapter access.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from story_db.story_pipeline_db import repository as repo
from scripts.story_pipeline.crawl_fanqie_catalog import parse_catalog
from scripts.story_pipeline.crawl_utils import completed_from_status
from scripts.story_pipeline.fanqie_mirror_api import (
    book_page_url,
    fetch_book_detail,
    is_completed_status,
    probe_chapter_access,
    search_books,
)

# ponytail: hand-picked completed Fanqie IDs verified via mirror API (ch.11 readable).
DEFAULT_COMPLETED_SIMILAR = [
    "7021084072755596302",  # 我靠直播算命，成为满级修仙者！ (226)
    "7368113688449911832",  # 我靠直播算命爆红网络 (53)
    "7236639964597849125",  # 直播算命献血后有人盯上了你的肝 (446)
]

DEFAULT_KEYWORDS = [
    "直播算命",
    "直播算命 修仙",
    "玄学直播",
]


def discover_candidates(
    keywords: list[str],
    *,
    seed_book_ids: list[str] | None = None,
    completed_only: bool = True,
    min_chapters: int = 20,
    timeout: int = 30,
) -> list[dict]:
    seen: set[str] = set()
    candidates: list[dict] = []

    def add_book(book_id: str, *, title_hint: str = "", keyword: str = "") -> None:
        book_id = str(book_id or "").strip()
        if not book_id or book_id in seen:
            return
        seen.add(book_id)
        detail = fetch_book_detail(book_id, timeout=timeout)
        title = detail.get("book_name") or title_hint or book_id
        author = detail.get("author") or ""
        status = detail.get("creation_status") or detail.get("book_status") or ""
        completed = is_completed_status(status)
        if completed_only and not completed:
            return
        accessible, total_chapters = probe_chapter_access(book_id, timeout=timeout)
        if not accessible or total_chapters < min_chapters:
            return
        candidates.append(
            {
                "book_id": book_id,
                "title": title,
                "author": author,
                "status": status,
                "completed": completed,
                "total_chapters": total_chapters,
                "book_url": book_page_url(book_id),
                "keyword": keyword,
            }
        )

    for book_id in seed_book_ids or []:
        add_book(book_id)

    for keyword in keywords:
        for item in search_books(keyword, timeout=timeout):
            add_book(
                str(item.get("book_id") or item.get("bookId") or ""),
                title_hint=str(item.get("book_name") or item.get("title") or ""),
                keyword=keyword,
            )

    candidates.sort(key=lambda row: (not row["completed"], -int(row["total_chapters"]), row["title"]))
    return candidates


def register_fanqie_story(book_id: str, *, timeout: int, retries: int, retry_sleep: float) -> dict:
    book_url = book_page_url(book_id)
    catalog = parse_catalog(book_url, timeout=timeout, retries=retries, retry_sleep=retry_sleep)
    repo.upsert_source("fanqie", "Fanqie", "https://fanqienovel.com")
    return repo.upsert_story(
        "fanqie",
        {
            "source_story_id": catalog.get("book_id") or book_id,
            "title": catalog.get("title") or book_id,
            "original_title": catalog.get("title") or "",
            "author": catalog.get("author") or "",
            "language": "zh",
            "source_url": catalog.get("book_url") or book_url,
            "catalog_url": catalog.get("book_url") or book_url,
            "description": catalog.get("description") or "",
            "cover_image_url": catalog.get("cover_image_url") or "",
            "total_chapters": catalog.get("total_chapters") or 0,
            "is_completed": completed_from_status(catalog.get("status")),
            "metadata": {
                "fanqie_book_id": book_id,
                "slug": catalog.get("slug"),
                "content_backend": "fanqie_mirror",
            },
        },
    )


def run_crawl(story_url: str, extra_args: list[str]) -> int:
    cmd = [
        str(ROOT / "viterbox/venv/bin/python"),
        str(ROOT / "scripts/story_pipeline/crawl_stories_from_db.py"),
        "--sources",
        "fanqie",
        "--story-url",
        story_url.rstrip("/"),
        "--fanqie-mirror",
        *extra_args,
    ]
    print("[RUN]", " ".join(cmd))
    return subprocess.call(cmd, cwd=ROOT)


def main() -> None:
    parser = argparse.ArgumentParser(description="Discover + crawl Fanqie truyện tương tự qua mirror API.")
    parser.add_argument("--keywords", nargs="*", default=DEFAULT_KEYWORDS)
    parser.add_argument("--seed-book-ids", nargs="*", default=DEFAULT_COMPLETED_SIMILAR)
    parser.add_argument("--include-ongoing", action="store_true", help="Gồm truyện đang ra (status=1).")
    parser.add_argument("--min-chapters", type=int, default=20)
    parser.add_argument("--discover-only", action="store_true")
    parser.add_argument("--register-only", action="store_true")
    parser.add_argument("--book-ids", nargs="*", default=[], help="Chỉ xử lý các book_id này (bỏ qua discover).")
    parser.add_argument("--emit-polish-job", action="store_true", help="Giữ tương thích bootstrap; polish luôn enqueue trừ khi --no-enqueue-polish.")
    parser.add_argument("--no-enqueue-polish", action="store_true", help="Không enqueue polish job sau crawl.")
    parser.add_argument("--max-chapters", type=int, default=0)
    parser.add_argument("--chapter-delay", type=float, default=0.35)
    parser.add_argument("--overwrite", action="store_true")
    parser.add_argument("--timeout", type=int, default=30)
    parser.add_argument("--retries", type=int, default=3)
    parser.add_argument("--retry-sleep", type=float, default=2.0)
    parser.add_argument("--output", default="", help="Lưu danh sách discover ra JSON.")
    args = parser.parse_args()

    if args.book_ids:
        candidates = [
            {
                "book_id": book_id,
                "title": book_id,
                "book_url": book_page_url(book_id),
                "completed": True,
                "total_chapters": 0,
            }
            for book_id in args.book_ids
        ]
    else:
        candidates = discover_candidates(
            args.keywords,
            seed_book_ids=args.seed_book_ids,
            completed_only=not args.include_ongoing,
            min_chapters=args.min_chapters,
            timeout=args.timeout,
        )

    print(f"[OK] candidates={len(candidates)}")
    for row in candidates:
        print(
            f"  - {row['book_id']} | {row.get('title','')} | "
            f"ch={row.get('total_chapters',0)} | completed={row.get('completed')}"
        )

    if args.output:
        Path(args.output).write_text(json.dumps(candidates, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"[OK] saved {args.output}")

    if args.discover_only:
        return

    crawl_args: list[str] = [
        "--chapter-delay",
        str(args.chapter_delay),
    ]
    if args.no_enqueue_polish:
        crawl_args.append("--no-enqueue-polish")
    elif not args.emit_polish_job:
        crawl_args.append("--no-enqueue-polish")
    if args.max_chapters:
        crawl_args.extend(["--max-chapters", str(args.max_chapters)])
    if args.overwrite:
        crawl_args.append("--overwrite")

    exit_code = 0
    for row in candidates:
        book_id = row["book_id"]
        story = register_fanqie_story(
            book_id,
            timeout=args.timeout,
            retries=args.retries,
            retry_sleep=args.retry_sleep,
        )
        print(f"[OK] registered story_id={story['id']} title={story.get('title')}")
        if args.register_only:
            continue
        code = run_crawl(row["book_url"], crawl_args)
        if code != 0:
            exit_code = code
    if exit_code:
        raise SystemExit(exit_code)


if __name__ == "__main__":
    main()
