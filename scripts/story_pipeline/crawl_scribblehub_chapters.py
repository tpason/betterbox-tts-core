#!/usr/bin/env python3
"""Crawl ScribbleHub (scribblehub.com) original free web fiction.

ScribbleHub is a WordPress site hosting free original English web novels. The table
of contents is served by an admin-ajax endpoint; chapter bodies are plain HTML. All
chapters are free (no paywall), so there is no lock handling beyond empty-content
guards.

Endpoints used:
- Series page:   GET /series/{id}/{slug}/                     -> metadata
- Table of contents: POST /wp-admin/admin-ajax.php
      action=wi_getreleases_pagination&pagenum=-1&mypostid={id}  -> chapter <a> list
- Chapter body:  GET /read/{id}-{slug}/chapter/{chapter_id}/   -> #chp_raw

Example:
  viterbox/venv/bin/python scripts/story_pipeline/crawl_scribblehub_chapters.py \
    --story-url https://www.scribblehub.com/series/2516/airi-in-a-thousand-worlds/ \
    --upsert-db --download-text --enqueue-polish

Chapter text is stored in the DB only by default; raw files are opt-in via --write-files.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = Path(__file__).resolve().parent
for path in (ROOT, SCRIPT_DIR):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from scripts.story_pipeline.crawl_stories_from_db import enqueue_polish_for_args, upsert_downloaded_chapter  # noqa: E402
from scripts.story_pipeline.crawl_utils import clean_text, compact_text, safe_slug  # noqa: E402
from story_db.story_pipeline_db import repository as repo  # noqa: E402


BASE_URL = "https://www.scribblehub.com"
AJAX_URL = f"{BASE_URL}/wp-admin/admin-ajax.php"
SOURCE_CODE = "scribblehub"
SOURCE_NAME = "ScribbleHub"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9,vi;q=0.8",
}


@dataclass
class ScribbleHubChapter:
    number: int
    title: str
    url: str
    source_chapter_id: str


def _get(session: requests.Session, url: str, *, timeout: int, retries: int, retry_sleep: float, referer: str | None = None) -> str:
    headers = dict(HEADERS)
    if referer:
        headers["Referer"] = referer
    last_error: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            response = session.get(url, headers=headers, timeout=timeout)
            if response.status_code in {408, 429, 500, 502, 503, 504}:
                response.raise_for_status()
            response.raise_for_status()
            return response.text
        except requests.RequestException as exc:
            last_error = exc
            if attempt < retries:
                time.sleep(retry_sleep * attempt)
    raise RuntimeError(f"Cannot fetch ScribbleHub URL after {retries} attempts: {url} | {last_error}") from last_error


def parse_series_ref(url_or_slug: str) -> tuple[str, str]:
    """Return (series_id, slug) from a /series/{id}/{slug}/ URL."""
    value = (url_or_slug or "").strip()
    parts = [part for part in urlparse(value).path.split("/") if part]
    if "series" in parts:
        index = parts.index("series")
        rest = parts[index + 1 :]
        if rest:
            series_id = rest[0] if rest[0].isdigit() else ""
            slug = rest[1] if len(rest) > 1 else (rest[0] if not rest[0].isdigit() else "")
            return series_id, slug
    return "", safe_slug(value, "scribblehub-story")


def canonical_story_url(series_id: str, slug: str) -> str:
    return f"{BASE_URL}/series/{series_id}/{slug}/"


# ---------------------------------------------------------------------------
# Metadata + catalog
# ---------------------------------------------------------------------------

def extract_story_metadata(html: str, series_id: str, slug: str) -> dict[str, Any]:
    soup = BeautifulSoup(html, "html.parser")

    title_node = soup.select_one(".fic_title") or soup.select_one("h1")
    title = compact_text(title_node.get_text(" ", strip=True)) if title_node else slug.replace("-", " ").title()

    author_node = soup.select_one(".auth_name_fic")
    author = compact_text(author_node.get_text(" ", strip=True)) if author_node else ""

    cover = ""
    img = soup.select_one(".fic_image img")
    if img is not None:
        cover = str(img.get("src") or img.get("data-src") or "")
    if not cover:
        og = soup.select_one("meta[property='og:image']")
        cover = str(og.get("content") or "") if og else ""
    cover = urljoin(BASE_URL, cover) if cover else ""

    desc_node = soup.select_one(".wi_fic_desc")
    description = clean_text(desc_node.get_text("\n", strip=True)) if desc_node else ""

    genres = [compact_text(a.get_text(" ", strip=True)) for a in soup.select(".fic_genre")]
    genres = [g for g in genres if g]

    status = ""
    status_match = re.search(r"\b(Ongoing|Completed|Hiatus|Dropped)\b", soup.get_text(" ", strip=True))
    if status_match:
        status = status_match.group(1)

    return {
        "source": SOURCE_CODE,
        "source_story_id": series_id or slug,
        "series_id": series_id,
        "story_url": canonical_story_url(series_id, slug),
        "slug": slug,
        "title": title,
        "original_title": title,
        "author": author,
        "tags": list(dict.fromkeys(genres)),
        "category": ", ".join(dict.fromkeys(genres)),
        "status": status,
        "language": "en",
        "source_language": "English",
        "description": description,
        "cover_image_url": cover,
    }


def fetch_toc(session: requests.Session, series_id: str, slug: str, args: argparse.Namespace) -> list[ScribbleHubChapter]:
    headers = dict(HEADERS)
    headers["X-Requested-With"] = "XMLHttpRequest"
    headers["Referer"] = canonical_story_url(series_id, slug)
    last_error: Exception | None = None
    html = ""
    for attempt in range(1, args.retries + 1):
        try:
            response = session.post(
                AJAX_URL,
                data={"action": "wi_getreleases_pagination", "pagenum": "-1", "mypostid": series_id},
                headers=headers,
                timeout=args.timeout,
            )
            response.raise_for_status()
            html = response.text
            break
        except requests.RequestException as exc:
            last_error = exc
            if attempt < args.retries:
                time.sleep(args.retry_sleep * attempt)
    else:
        raise RuntimeError(f"Cannot fetch ScribbleHub TOC: {series_id} | {last_error}") from last_error

    soup = BeautifulSoup(html, "html.parser")
    anchors = soup.select("a.toc_a")
    # TOC is newest-first; reverse so chapter 1 is the oldest.
    anchors = list(reversed(anchors))
    chapters: list[ScribbleHubChapter] = []
    seen: set[str] = set()
    for idx, anchor in enumerate(anchors, start=1):
        href = str(anchor.get("href") or "")
        if not href or href in seen:
            continue
        seen.add(href)
        cid_match = re.search(r"/chapter/(\d+)", href)
        chapter_id = cid_match.group(1) if cid_match else str(idx)
        title = compact_text(anchor.get_text(" ", strip=True)) or f"Chapter {idx}"
        chapters.append(
            ScribbleHubChapter(number=idx, title=title, url=urljoin(BASE_URL, href), source_chapter_id=chapter_id)
        )
    return chapters


def parse_catalog(story_url: str, args: argparse.Namespace, session: requests.Session) -> dict[str, Any]:
    series_id, slug = parse_series_ref(story_url)
    if not series_id:
        raise ValueError(f"Cannot derive ScribbleHub series id from URL: {story_url}")
    html = _get(session, canonical_story_url(series_id, slug), timeout=args.timeout, retries=args.retries, retry_sleep=args.retry_sleep, referer=BASE_URL + "/")
    metadata = extract_story_metadata(html, series_id, slug)
    chapters = fetch_toc(session, series_id, slug, args)
    metadata["total_chapters"] = len(chapters)
    return {
        **metadata,
        "catalog_url": canonical_story_url(series_id, slug),
        "chapters": [asdict(chapter) for chapter in chapters],
        "crawled_at": datetime.now(timezone.utc).isoformat(),
    }


# ---------------------------------------------------------------------------
# Chapter body
# ---------------------------------------------------------------------------

def fetch_chapter_text(session: requests.Session, chapter_url: str, args: argparse.Namespace) -> str:
    html = _get(session, chapter_url, timeout=args.timeout, retries=args.retries, retry_sleep=args.retry_sleep, referer=BASE_URL + "/")
    soup = BeautifulSoup(html, "html.parser")
    node = soup.select_one("#chp_raw") or soup.select_one(".chp_raw") or soup.select_one(".chapter-content")
    if node is None:
        return ""
    for removable in node.select("script, style, noscript, iframe, ins, .ad, .ads, .wi_authornotes"):
        removable.decompose()
    lines = [compact_text(line) for line in node.get_text("\n", strip=True).splitlines()]
    return clean_text("\n".join(line for line in lines if line))


# ---------------------------------------------------------------------------
# DB helpers
# ---------------------------------------------------------------------------

def upsert_catalog_to_db(catalog: dict[str, Any]) -> dict[str, Any]:
    repo.upsert_source(SOURCE_CODE, SOURCE_NAME, BASE_URL)
    return repo.upsert_story(
        SOURCE_CODE,
        {
            "source_story_id": catalog.get("source_story_id") or catalog.get("slug"),
            "title": catalog.get("title") or catalog.get("slug") or "ScribbleHub Story",
            "original_title": catalog.get("original_title") or catalog.get("title"),
            "author": catalog.get("author"),
            "category": catalog.get("category"),
            "status": catalog.get("status"),
            "language": "en",
            "source_url": catalog.get("story_url"),
            "catalog_url": catalog.get("catalog_url"),
            "description": catalog.get("description"),
            "cover_image_url": catalog.get("cover_image_url"),
            "total_chapters": catalog.get("total_chapters") or len(catalog.get("chapters") or []),
            "is_completed": str(catalog.get("status") or "").lower() in {"completed", "complete", "finished"},
            "metadata": {
                "slug": catalog.get("slug"),
                "source": SOURCE_CODE,
                "series_id": catalog.get("series_id") or "",
                "tags": catalog.get("tags") or [],
                "source_author": catalog.get("author") or "",
                "source_description": catalog.get("description") or "",
                "source_language": "English",
            },
        },
    )


def upsert_catalog_chapters_to_db(story: dict[str, Any], catalog: dict[str, Any]) -> int:
    count = 0
    for chapter in catalog.get("chapters") or []:
        number = int(chapter.get("number") or 0)
        if not number:
            continue
        repo.upsert_chapter(
            story["id"],
            {
                "source_chapter_id": str(chapter.get("source_chapter_id") or number),
                "chapter_number": number,
                "title": chapter.get("title") or f"Chapter {number}",
                "source_url": chapter.get("url") or "",
                "raw_language": "en",
                "is_downloaded": False,
                "is_locked": False,
            },
        )
        count += 1
    return count


def chapter_path(root: Path, slug: str, number: int) -> Path:
    return root / slug / f"chapter{number:04d}.txt"


def download_chapters_to_db(session: requests.Session, story: dict[str, Any], catalog: dict[str, Any], args: argparse.Namespace) -> dict[str, int]:
    slug = catalog.get("slug") or safe_slug(catalog.get("title") or "scribblehub-story")
    out_slug = safe_slug(slug)
    chapters = list(catalog.get("chapters") or [])
    if args.from_chapter:
        chapters = [c for c in chapters if int(c.get("number") or 0) >= args.from_chapter]
    if args.to_chapter:
        chapters = [c for c in chapters if int(c.get("number") or 0) <= args.to_chapter]
    if args.max_chapters:
        chapters = chapters[: args.max_chapters]
    persist_files = bool(args.write_files) and not args.no_write_files

    from story_db.story_pipeline_db import repository as repo

    stored = repo.downloaded_chapter_numbers(story["id"])
    saved = skipped = failed = jobs = 0
    for chapter in chapters:
        number = int(chapter.get("number") or 0)
        if not number:
            skipped += 1
            continue
        if number in stored and not args.overwrite:
            skipped += 1
            continue
        title = chapter.get("title") or f"Chapter {number}"
        chapter_id = str(chapter.get("source_chapter_id") or number)
        source_url = chapter.get("url") or ""
        try:
            content = fetch_chapter_text(session, source_url, args)
            if not content or len(content) < args.min_text_chars:
                print(f"[SKIP] short/empty {out_slug}/chapter{number:04d}")
                skipped += 1
                continue
            text = f"{title}\n\n{content}".strip() + "\n"
            write_path: Path | None = None
            if persist_files:
                write_path = chapter_path(Path(args.raw_en_output_root), out_slug, number)
                write_path.parent.mkdir(parents=True, exist_ok=True)
                write_path.write_text(text, encoding="utf-8")
                print(f"[TEXT] saved {out_slug}/chapter{number:04d}: {write_path}")
            else:
                print(f"[TEXT] db-only {out_slug}/chapter{number:04d}: {len(text)} chars")
            db_chapter = upsert_downloaded_chapter(
                story,
                source_chapter_id=chapter_id,
                chapter_number=number,
                title=title,
                source_url=source_url,
                raw_language="en",
                raw_path=write_path,
                raw_text_content=text,
            )
            saved += 1
            if args.enqueue_polish:
                job = enqueue_polish_for_args(SOURCE_CODE, story, db_chapter, out_slug, write_path, "en", args)
                jobs += 1 if job else 0
        except Exception as exc:
            failed += 1
            print(f"[WARN] scribblehub chapter failed {source_url}: {type(exc).__name__}: {exc}")
            if args.stop_on_error:
                raise
        time.sleep(args.chapter_delay)
    return {"saved": saved, "skipped": skipped, "failed": failed, "jobs": jobs}


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(description="Crawl ScribbleHub free web fiction.")
    parser.add_argument("--story-url", required=True, help="ScribbleHub series URL, e.g. https://www.scribblehub.com/series/2516/airi-in-a-thousand-worlds/")
    parser.add_argument("--story-id", default="", help="Existing DB story UUID to reuse instead of upserting a new one.")
    parser.add_argument("--from-chapter", type=int, default=0)
    parser.add_argument("--to-chapter", type=int, default=0)
    parser.add_argument("--max-chapters", type=int, default=0)
    parser.add_argument("--timeout", type=int, default=30)
    parser.add_argument("--retries", type=int, default=3)
    parser.add_argument("--retry-sleep", type=float, default=1.5)
    parser.add_argument("--chapter-delay", type=float, default=0.8)
    parser.add_argument("--min-text-chars", type=int, default=200)
    parser.add_argument("--output-root", default="story_data/catalogs/scribblehub")
    parser.add_argument("--raw-en-output-root", default="story_data/raw_en")
    parser.add_argument("--translated-output-root", default="story_data/translated")
    parser.add_argument("--polished-output-root", default="story_data/polished")
    parser.add_argument("--upsert-db", action="store_true")
    parser.add_argument("--upsert-chapters", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument("--download-text", action="store_true")
    parser.add_argument("--overwrite", action="store_true")
    parser.add_argument("--write-files", action="store_true", help="Opt-in: persist raw chapterXXXX.txt files. Default DB-only.")
    parser.add_argument("--no-write-files", action="store_true", help="Force DB-only mode; kept for compatibility.")
    parser.add_argument("--enqueue-polish", action="store_true")
    parser.add_argument("--vi-model", default="qwen3:14b")
    parser.add_argument("--translate-model", default="qwen3:14b")
    parser.add_argument("--polish-max-attempts", type=int, default=3)
    parser.add_argument("--requeue-done", action="store_true")
    parser.add_argument("--post-translate", choices=("polish", "copy"), default="copy")
    parser.add_argument("--stop-on-error", action="store_true")
    args = parser.parse_args()

    session = requests.Session()
    catalog = parse_catalog(args.story_url, args, session)
    slug = safe_slug(catalog.get("slug") or catalog.get("title") or "scribblehub-story")

    catalog_path = Path(args.output_root) / slug / "chapters.json"
    catalog_path.parent.mkdir(parents=True, exist_ok=True)
    catalog_path.write_text(json.dumps(catalog, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"[CATALOG] {catalog.get('title')} | id={catalog.get('series_id')} chapters={len(catalog.get('chapters') or [])} path={catalog_path}")
    print(f"[META] author={catalog.get('author')!r} status={catalog.get('status')!r} cover={catalog.get('cover_image_url')!r}")

    story: dict[str, Any] | None = None
    if args.story_id:
        story = repo.get_story_by_id(args.story_id)
        print(f"[DB] using existing story_id={story['id']}")
    elif args.upsert_db:
        story = upsert_catalog_to_db(catalog)
        if args.upsert_chapters:
            count = upsert_catalog_chapters_to_db(story, catalog)
            print(f"[DB] upserted story_id={story['id']} chapters={count}")

    if args.download_text:
        if story is None:
            story = upsert_catalog_to_db(catalog)
        stats = download_chapters_to_db(session, story, catalog, args)
        print(f"[DONE] {catalog.get('title')} | {stats}")
    else:
        print(f"[DONE] {catalog.get('title')} | catalog only")


if __name__ == "__main__":
    main()
