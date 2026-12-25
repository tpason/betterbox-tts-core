#!/usr/bin/env python3
"""Crawl HostedNovel (hostednovel.com) free fan-translated / original web novels.

HostedNovel is a server-rendered site (Laravel) whose novel page lists chapters as
plain ``/novel/{slug}/chapter-N`` links, paginated via ``?page=N#chapters``. Chapter
bodies are plain HTML in ``#chapter-content``. Content is free; login is optional.

Endpoints used:
- Novel page (also chapter list, paginated): GET /novel/{slug}?page=N
- Chapter body: GET /novel/{slug}/chapter-{n}  -> #chapter-content

Example:
  viterbox/venv/bin/python scripts/story_pipeline/crawl_hostednovel_chapters.py \
    --story-url https://hostednovel.com/novel/blue-phoenix \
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


BASE_URL = "https://hostednovel.com"
SOURCE_CODE = "hostednovel"
SOURCE_NAME = "HostedNovel"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9,vi;q=0.8",
}

# Trailing "3 years 5 months ago"-style relative timestamps appended to TOC titles.
_RELATIVE_TIME = re.compile(
    r"\s*\d+\s+(?:year|month|week|day|hour|minute|second)s?\b.*$",
    flags=re.IGNORECASE,
)


@dataclass
class HostedNovelChapter:
    number: int
    title: str
    url: str
    source_chapter_id: str
    chapter_ref: float = 0.0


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
    raise RuntimeError(f"Cannot fetch HostedNovel URL after {retries} attempts: {url} | {last_error}") from last_error


def parse_story_slug(url_or_slug: str) -> str:
    value = (url_or_slug or "").strip()
    if "://" not in value:
        return safe_slug(value, "hostednovel-story")
    parts = [part for part in urlparse(value).path.split("/") if part]
    if "novel" in parts:
        index = parts.index("novel")
        if len(parts) > index + 1:
            return parts[index + 1]
    return parts[-1] if parts else ""


def canonical_story_url(slug: str) -> str:
    return f"{BASE_URL}/novel/{slug}"


# ---------------------------------------------------------------------------
# Metadata + catalog
# ---------------------------------------------------------------------------

def extract_story_metadata(html: str, slug: str) -> dict[str, Any]:
    soup = BeautifulSoup(html, "html.parser")
    title_node = soup.select_one("h1")
    title = compact_text(title_node.get_text(" ", strip=True)) if title_node else slug.replace("-", " ").title()

    desc_node = soup.select_one(".prose")
    description = clean_text(desc_node.get_text("\n", strip=True)) if desc_node else ""
    if not description:
        meta_desc = soup.select_one("meta[name='description']")
        description = compact_text(str(meta_desc.get("content") or "")) if meta_desc else ""

    cover = ""
    og = soup.select_one("meta[property='og:image']") or soup.select_one("meta[name='twitter:image']")
    if og:
        cover = compact_text(str(og.get("content") or ""))

    status = ""
    status_match = re.search(r"\b(Ongoing|Completed|Hiatus|Dropped)\b", soup.get_text(" ", strip=True))
    if status_match:
        status = status_match.group(1)

    genres = [compact_text(a.get_text(" ", strip=True)) for a in soup.select("a[href*='/genre']")]
    genres = [g for g in genres if g]

    return {
        "source": SOURCE_CODE,
        "story_url": canonical_story_url(slug),
        "slug": slug,
        "source_story_id": slug,
        "title": title,
        "original_title": title,
        "author": "",
        "tags": list(dict.fromkeys(genres)),
        "category": ", ".join(dict.fromkeys(genres)),
        "status": status,
        "language": "en",
        "source_language": "English",
        "description": description,
        "cover_image_url": cover,
    }


def _parse_chapter_links(html: str, slug: str) -> list[tuple[str, str, float]]:
    """Return (href, title, ref) tuples for chapter anchors on a page."""
    soup = BeautifulSoup(html, "html.parser")
    out: list[tuple[str, str, float]] = []
    for anchor in soup.select(f"a[href*='/novel/{slug}/chapter-']"):
        href = str(anchor.get("href") or "").split("?", 1)[0].split("#", 1)[0]
        match = re.search(rf"/novel/{re.escape(slug)}/chapter-([\d.]+)", href)
        if not match:
            continue
        try:
            ref = float(match.group(1))
        except ValueError:
            continue
        title = _RELATIVE_TIME.sub("", compact_text(anchor.get_text(" ", strip=True))).lstrip("• ").strip()
        out.append((urljoin(BASE_URL, href), title, ref))
    return out


_BUTTON_TITLES = {"start reading", "read now", "latest chapter", "first chapter", "continue reading", "read"}


def _better_title(existing: str, candidate: str) -> str:
    """Prefer a real chapter title over navigation-button labels."""
    if not candidate or candidate.lower() in _BUTTON_TITLES:
        return existing
    if not existing or existing.lower() in _BUTTON_TITLES:
        return candidate
    return candidate if len(candidate) > len(existing) else existing


def fetch_all_chapters(session: requests.Session, slug: str, args: argparse.Namespace) -> list[HostedNovelChapter]:
    by_ref: dict[float, tuple[str, str]] = {}
    page = 1
    max_pages = int(getattr(args, "max_catalog_pages", 0) or 0)
    while True:
        url = canonical_story_url(slug) if page == 1 else f"{canonical_story_url(slug)}?page={page}"
        html = _get(session, url, timeout=args.timeout, retries=args.retries, retry_sleep=args.retry_sleep, referer=BASE_URL + "/")
        links = _parse_chapter_links(html, slug)
        new = 0
        for href, title, ref in links:
            if ref not in by_ref:
                by_ref[ref] = (href, title)
                new += 1
            else:
                prev_href, prev_title = by_ref[ref]
                by_ref[ref] = (prev_href, _better_title(prev_title, title))
        if new == 0:
            break
        if max_pages and page >= max_pages:
            break
        page += 1
        time.sleep(getattr(args, "catalog_delay", 0.3) or 0.0)

    chapters: list[HostedNovelChapter] = []
    for number, ref in enumerate(sorted(by_ref), start=1):
        href, title = by_ref[ref]
        chapter_slug = href.rstrip("/").split("/")[-1]
        if not title or title.lower() in _BUTTON_TITLES:
            title = f"Chapter {number}"
        chapters.append(
            HostedNovelChapter(
                number=number,
                title=title,
                url=href,
                source_chapter_id=chapter_slug,
                chapter_ref=ref,
            )
        )
    return chapters


def parse_catalog(story_url: str, args: argparse.Namespace, session: requests.Session) -> dict[str, Any]:
    slug = parse_story_slug(story_url)
    if not slug:
        raise ValueError(f"Cannot derive HostedNovel slug from URL: {story_url}")
    html = _get(session, canonical_story_url(slug), timeout=args.timeout, retries=args.retries, retry_sleep=args.retry_sleep, referer=BASE_URL + "/")
    metadata = extract_story_metadata(html, slug)
    chapters = fetch_all_chapters(session, slug, args)
    metadata["total_chapters"] = len(chapters)
    return {
        **metadata,
        "catalog_url": canonical_story_url(slug),
        "chapters": [asdict(chapter) for chapter in chapters],
        "crawled_at": datetime.now(timezone.utc).isoformat(),
    }


def fetch_chapter_text(session: requests.Session, chapter_url: str, args: argparse.Namespace) -> str:
    html = _get(session, chapter_url, timeout=args.timeout, retries=args.retries, retry_sleep=args.retry_sleep, referer=BASE_URL + "/")
    soup = BeautifulSoup(html, "html.parser")
    node = soup.select_one("#chapter-content") or soup.select_one(".chapter-content") or soup.select_one("#chapter")
    if node is None:
        return ""
    for removable in node.select("script, style, noscript, iframe, ins, .ad, .ads"):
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
            "title": catalog.get("title") or catalog.get("slug") or "HostedNovel Story",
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
                "tags": catalog.get("tags") or [],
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
    slug = catalog.get("slug") or safe_slug(catalog.get("title") or "hostednovel-story")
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
            # HostedNovel bodies don't repeat the chapter heading, so prepend our title.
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
            print(f"[WARN] hostednovel chapter failed {source_url}: {type(exc).__name__}: {exc}")
            if args.stop_on_error:
                raise
        time.sleep(args.chapter_delay)
    return {"saved": saved, "skipped": skipped, "failed": failed, "jobs": jobs}


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(description="Crawl HostedNovel free web novels.")
    parser.add_argument("--story-url", required=True, help="HostedNovel novel URL, e.g. https://hostednovel.com/novel/blue-phoenix")
    parser.add_argument("--story-id", default="", help="Existing DB story UUID to reuse instead of upserting a new one.")
    parser.add_argument("--from-chapter", type=int, default=0)
    parser.add_argument("--to-chapter", type=int, default=0)
    parser.add_argument("--max-chapters", type=int, default=0)
    parser.add_argument("--max-catalog-pages", type=int, default=0)
    parser.add_argument("--timeout", type=int, default=30)
    parser.add_argument("--retries", type=int, default=3)
    parser.add_argument("--retry-sleep", type=float, default=1.5)
    parser.add_argument("--catalog-delay", type=float, default=0.3)
    parser.add_argument("--chapter-delay", type=float, default=0.8)
    parser.add_argument("--min-text-chars", type=int, default=200)
    parser.add_argument("--output-root", default="story_data/catalogs/hostednovel")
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
    slug = safe_slug(catalog.get("slug") or catalog.get("title") or "hostednovel-story")

    catalog_path = Path(args.output_root) / slug / "chapters.json"
    catalog_path.parent.mkdir(parents=True, exist_ok=True)
    catalog_path.write_text(json.dumps(catalog, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"[CATALOG] {catalog.get('title')} | chapters={len(catalog.get('chapters') or [])} path={catalog_path}")
    print(f"[META] status={catalog.get('status')!r} cover={catalog.get('cover_image_url')!r}")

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
