#!/usr/bin/env python3
"""Crawl Novelight (novelight.net) public novel metadata, catalog, and free chapters.

Novelight is a server-rendered Django site (no Cloudflare challenge) that loads
its chapter list and chapter text through small AJAX endpoints. This crawler only
imports chapters that are actually free:

- catalog entries flagged with a lock icon (``fa-lock``) are marked locked and skipped;
- the read-chapter endpoint returns empty content for premium/advance chapters,
  which is also treated as locked.

Endpoints used (discovered from /static/book/js/single.js and chapter.js):

- Book page:   GET /book/{slug}                         -> metadata + ``BOOK_ID``
- Catalog:     GET /book/ajax/chapter-pagination        ?book_id=&page=  -> {"html": ...}
- Chapter:     GET /book/ajax/read-chapter/{chapter_id}                  -> {"class","content"}

Example:
  viterbox/venv/bin/python scripts/story_pipeline/crawl_novelight_chapters.py \
    --story-url https://novelight.net/book/the-martial-genius-who-remembers-everything-novel \
    --upsert-db --download-text --from-chapter 1 --to-chapter 30

By default chapter text is stored in the DB only. Raw ``chapterXXXX.txt`` files are
opt-in via ``--write-files`` so the audio pipeline does not consume raw crawl files.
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


BASE_URL = "https://novelight.net"
SOURCE_CODE = "novelight"
SOURCE_NAME = "Novelight"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9,vi;q=0.8",
}

AJAX_HEADERS = {
    **HEADERS,
    "Accept": "application/json,text/javascript,*/*;q=0.01",
    "X-Requested-With": "XMLHttpRequest",
}


@dataclass
class NovelightChapter:
    number: int
    title: str
    url: str
    source_chapter_id: str
    is_locked: bool = False


# ---------------------------------------------------------------------------
# HTTP helpers
# ---------------------------------------------------------------------------

def _request(
    session: requests.Session,
    url: str,
    *,
    params: dict[str, Any] | None = None,
    timeout: int,
    retries: int,
    retry_sleep: float,
    as_json: bool = False,
    referer: str | None = None,
) -> Any:
    headers = dict(AJAX_HEADERS if as_json else HEADERS)
    if referer:
        headers["Referer"] = referer
    last_error: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            response = session.get(url, params=params, headers=headers, timeout=timeout)
            if response.status_code in {408, 429, 500, 502, 503, 504}:
                response.raise_for_status()
            response.raise_for_status()
            return response.json() if as_json else response.text
        except (requests.RequestException, json.JSONDecodeError) as exc:
            last_error = exc
            if attempt < retries:
                time.sleep(retry_sleep * attempt)
    raise RuntimeError(f"Cannot fetch Novelight URL after {retries} attempts: {url} | {last_error}") from last_error


# ---------------------------------------------------------------------------
# URL / slug helpers
# ---------------------------------------------------------------------------

def parse_story_slug(url_or_slug: str) -> str:
    value = (url_or_slug or "").strip()
    if not value:
        return ""
    if "://" not in value:
        return safe_slug(value, "novelight-story")
    parts = [part for part in urlparse(value).path.split("/") if part]
    if "book" in parts:
        index = parts.index("book")
        if len(parts) > index + 1 and parts[index + 1] != "chapter":
            return parts[index + 1]
    return parts[-1] if parts else ""


def canonical_story_url(slug: str) -> str:
    return f"{BASE_URL}/book/{slug}"


def canonical_chapter_url(chapter_id: str) -> str:
    return f"{BASE_URL}/book/chapter/{chapter_id}"


# ---------------------------------------------------------------------------
# Catalog parsing
# ---------------------------------------------------------------------------

def _sub_header_pairs(soup: BeautifulSoup) -> dict[str, str]:
    """Map ``.sub-header`` label -> following-sibling value text."""
    pairs: dict[str, str] = {}
    for label in soup.select(".sub-header"):
        key = compact_text(label.get_text(" ", strip=True)).rstrip(":").lower()
        sibling = label.find_next_sibling()
        if key and sibling is not None:
            pairs[key] = compact_text(sibling.get_text(" ", strip=True))
    return pairs


def extract_story_metadata(html: str, slug: str) -> dict[str, Any]:
    soup = BeautifulSoup(html, "html.parser")

    title_node = soup.select_one("h1")
    title = compact_text(title_node.get_text(" ", strip=True)) if title_node else ""
    # Drop the trailing "(Novel)" qualifier Novelight appends to the heading.
    title = re.sub(r"\s*\(novel\)\s*$", "", title, flags=re.IGNORECASE).strip() or slug.replace("-", " ").title()

    cover_node = soup.select_one(".poster img")
    cover = ""
    if cover_node is not None:
        cover = str(cover_node.get("src") or cover_node.get("data-src") or "")
    cover = urljoin(BASE_URL, cover) if cover else ""

    info = soup.select_one("#information") or soup
    desc_node = info.select_one("section.text-info p") or info.select_one("section.text-info")
    description = clean_text(desc_node.get_text("\n", strip=True)) if desc_node else ""
    if not description:
        meta_desc = soup.select_one("meta[name='description']")
        description = compact_text(str(meta_desc.get("content") or "")) if meta_desc else ""

    team_node = soup.select_one("a[href*='/team/']")
    translator = compact_text(team_node.get_text(" ", strip=True)) if team_node else ""

    genres = [
        compact_text(a.get_text(" ", strip=True))
        for a in soup.select("a[href*='/catalog/?genres=']")
        if compact_text(a.get_text(" ", strip=True))
    ]
    tags = [
        compact_text(a.get_text(" ", strip=True))
        for a in soup.select("a[href*='/catalog/?tags=']")
        if compact_text(a.get_text(" ", strip=True))
    ]

    pairs = _sub_header_pairs(soup)
    status_raw = pairs.get("status", "")
    alternative = pairs.get("alternative", "")
    source_language = pairs.get("country", "") or "Korea"

    total_chapters = 0
    if pairs.get("loaded chapters"):
        match = re.search(r"\d+", pairs["loaded chapters"])
        total_chapters = int(match.group(0)) if match else 0

    book_id = ""
    id_match = re.search(r"\bBOOK_ID\s*=\s*[\"']?(\d+)", html) or re.search(
        r"\bOBJECT_BY_COMMENT\s*=\s*[\"']?(\d+)", html
    )
    if id_match:
        book_id = id_match.group(1)

    return {
        "source": SOURCE_CODE,
        "source_story_id": book_id or slug,
        "book_id": book_id,
        "story_url": canonical_story_url(slug),
        "slug": slug,
        "title": title,
        "original_title": title,
        "alternative_title": alternative,
        "author": translator or SOURCE_NAME,
        "translator": translator,
        "tags": list(dict.fromkeys(genres + tags)),
        "category": ", ".join(dict.fromkeys(genres)) or ", ".join(dict.fromkeys(tags)),
        "status": status_raw,
        "language": "en",
        "source_language": source_language,
        "description": description,
        "cover_image_url": cover,
        "total_chapters": total_chapters,
    }


def _parse_chapter_entries(html: str) -> list[NovelightChapter]:
    soup = BeautifulSoup(html, "html.parser")
    chapters: list[NovelightChapter] = []
    for anchor in soup.select("a.chapter[href*='/book/chapter/']"):
        href = str(anchor.get("href") or "")
        match = re.search(r"/book/chapter/(\d+)", href)
        if not match:
            continue
        chapter_id = match.group(1)
        title_node = anchor.select_one(".title")
        number = 0
        title = ""
        if title_node is not None:
            full = compact_text(title_node.get_text(" ", strip=True))
            num_match = re.match(r"\s*(\d+)\s*chapter\b\s*[-–—:]*\s*(.*)", full, flags=re.IGNORECASE)
            if num_match:
                number = int(num_match.group(1))
                title = compact_text(num_match.group(2))
            else:
                title = full
        if not number:
            number = len(chapters) + 1
        title = title or f"Chapter {number}"
        is_locked = anchor.select_one(".cost .fa-lock") is not None or "fa-lock" in str(anchor)
        chapters.append(
            NovelightChapter(
                number=number,
                title=title,
                url=canonical_chapter_url(chapter_id),
                source_chapter_id=chapter_id,
                is_locked=is_locked,
            )
        )
    return chapters


def fetch_all_chapters(
    session: requests.Session,
    book_id: str,
    slug: str,
    args: argparse.Namespace,
) -> list[NovelightChapter]:
    if not book_id:
        raise RuntimeError("Cannot derive Novelight BOOK_ID from book page")
    referer = canonical_story_url(slug)
    seen_ids: set[str] = set()
    chapters: list[NovelightChapter] = []
    page = 1
    max_pages = int(getattr(args, "max_catalog_pages", 0) or 0)
    while True:
        payload = _request(
            session,
            f"{BASE_URL}/book/ajax/chapter-pagination",
            params={"book_id": book_id, "page": page},
            timeout=args.timeout,
            retries=args.retries,
            retry_sleep=args.retry_sleep,
            as_json=True,
            referer=referer,
        )
        page_html = payload.get("html") if isinstance(payload, dict) else ""
        if not page_html:
            break
        page_chapters = _parse_chapter_entries(page_html)
        new = [chapter for chapter in page_chapters if chapter.source_chapter_id not in seen_ids]
        if not new:
            break
        for chapter in new:
            seen_ids.add(chapter.source_chapter_id)
            chapters.append(chapter)
        if max_pages and page >= max_pages:
            break
        page += 1
        time.sleep(getattr(args, "catalog_delay", 0.2) or 0.0)
    return sorted(chapters, key=lambda chapter: chapter.number)


def parse_catalog(story_url: str, args: argparse.Namespace, session: requests.Session) -> dict[str, Any]:
    slug = parse_story_slug(story_url)
    if not slug:
        raise ValueError(f"Cannot derive Novelight slug from URL: {story_url}")
    html = _request(
        session,
        canonical_story_url(slug),
        timeout=args.timeout,
        retries=args.retries,
        retry_sleep=args.retry_sleep,
        referer=BASE_URL + "/",
    )
    metadata = extract_story_metadata(html, slug)
    chapters = fetch_all_chapters(session, metadata.get("book_id") or "", slug, args)
    if not metadata.get("total_chapters"):
        metadata["total_chapters"] = len(chapters)
    return {
        **metadata,
        "catalog_url": canonical_story_url(slug),
        "chapters": [asdict(chapter) for chapter in chapters],
        "crawled_at": datetime.now(timezone.utc).isoformat(),
    }


# ---------------------------------------------------------------------------
# Chapter text extraction
# ---------------------------------------------------------------------------

def html_to_text(html: str) -> str:
    soup = BeautifulSoup(html or "", "html.parser")
    for removable in soup.select("script, style, noscript, iframe, ins, .ads, .advertisement"):
        removable.decompose()
    lines: list[str] = []
    for line in soup.get_text("\n", strip=True).splitlines():
        text = compact_text(line)
        if text:
            lines.append(text)
    return clean_text("\n".join(lines))


def fetch_chapter_text(
    session: requests.Session,
    chapter_id: str,
    args: argparse.Namespace,
    *,
    referer: str | None = None,
) -> str:
    payload = _request(
        session,
        f"{BASE_URL}/book/ajax/read-chapter/{chapter_id}",
        timeout=args.timeout,
        retries=args.retries,
        retry_sleep=args.retry_sleep,
        as_json=True,
        referer=referer or canonical_chapter_url(chapter_id),
    )
    content_html = payload.get("content") if isinstance(payload, dict) else ""
    text = html_to_text(str(content_html or ""))
    # Locked/premium chapters return empty content from this endpoint, which is the
    # reliable paywall signal here. We intentionally do NOT run the generic
    # ``looks_blocked`` keyword check: this novel repeats the word "remembers",
    # which contains the "members only" lock pattern and would false-positive.
    if not text:
        raise RuntimeError("locked/empty chapter (premium or login-gated)")
    return text


# ---------------------------------------------------------------------------
# DB helpers
# ---------------------------------------------------------------------------

def upsert_catalog_to_db(catalog: dict[str, Any]) -> dict[str, Any]:
    repo.upsert_source(SOURCE_CODE, SOURCE_NAME, BASE_URL)
    return repo.upsert_story(
        SOURCE_CODE,
        {
            "source_story_id": catalog.get("source_story_id") or catalog.get("slug"),
            "title": catalog.get("title") or catalog.get("slug") or "Novelight Story",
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
                "book_id": catalog.get("book_id") or "",
                "tags": catalog.get("tags") or [],
                "alternative_title": catalog.get("alternative_title") or "",
                "source_author": catalog.get("author") or "",
                "source_translator": catalog.get("translator") or "",
                "source_description": catalog.get("description") or "",
                "source_language": catalog.get("source_language") or "Korea",
            },
        },
    )


def upsert_catalog_chapters_to_db(story: dict[str, Any], catalog: dict[str, Any]) -> int:
    count = 0
    for chapter in catalog.get("chapters") or []:
        number = int(chapter.get("number") or 0)
        if not number:
            continue
        is_locked = bool(chapter.get("is_locked"))
        repo.upsert_chapter(
            story["id"],
            {
                "source_chapter_id": str(chapter.get("source_chapter_id") or number),
                "chapter_number": number,
                "title": chapter.get("title") or f"Chapter {number}",
                "source_url": chapter.get("url") or "",
                "raw_language": "en",
                "is_downloaded": False,
                "is_locked": is_locked,
                "lock_reason": "premium" if is_locked else "",
            },
        )
        count += 1
    return count


def chapter_path(root: Path, slug: str, number: int) -> Path:
    return root / slug / f"chapter{number:04d}.txt"


def download_chapters_to_db(
    session: requests.Session,
    story: dict[str, Any],
    catalog: dict[str, Any],
    args: argparse.Namespace,
) -> dict[str, int]:
    slug = safe_slug(catalog.get("slug") or catalog.get("title") or "novelight-story")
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
    saved = skipped = locked = failed = jobs = 0
    for chapter in chapters:
        number = int(chapter.get("number") or 0)
        if not number:
            skipped += 1
            continue
        if number in stored and not args.overwrite:
            skipped += 1
            continue
        title = chapter.get("title") or f"Chapter {number}"
        chapter_id = str(chapter.get("source_chapter_id") or "")
        source_url = chapter.get("url") or canonical_chapter_url(chapter_id)

        if chapter.get("is_locked"):
            locked += 1
            if args.upsert_db:
                upsert_downloaded_chapter(
                    story,
                    source_chapter_id=chapter_id or str(number),
                    chapter_number=number,
                    title=title,
                    source_url=source_url,
                    raw_language="en",
                    raw_path=None,
                    raw_text_content=None,
                    is_locked=True,
                    lock_reason="premium",
                )
            print(f"[SKIP] locked/premium {slug}/chapter{number:04d}")
            continue

        try:
            content = fetch_chapter_text(session, chapter_id, args, referer=source_url)
            if not content or len(content) < args.min_text_chars:
                print(f"[SKIP] short/empty {slug}/chapter{number:04d}")
                skipped += 1
                continue
            # Novelight content already opens with its own "Chapter N: <title>"
            # heading, so only prepend our catalog title when it is missing.
            first_line = content.lstrip().splitlines()[0] if content.strip() else ""
            has_heading = re.match(r"^\s*chapter\s+\d+\b", first_line, flags=re.IGNORECASE) is not None
            text = (content if has_heading else f"{title}\n\n{content}").strip() + "\n"
            write_path: Path | None = None
            if persist_files:
                write_path = chapter_path(Path(args.raw_en_output_root), slug, number)
                write_path.parent.mkdir(parents=True, exist_ok=True)
                write_path.write_text(text, encoding="utf-8")
                print(f"[TEXT] saved {slug}/chapter{number:04d}: {write_path}")
            else:
                print(f"[TEXT] db-only {slug}/chapter{number:04d}: {len(text)} chars")
            db_chapter = upsert_downloaded_chapter(
                story,
                source_chapter_id=chapter_id or str(number),
                chapter_number=number,
                title=title,
                source_url=source_url,
                raw_language="en",
                raw_path=write_path,
                raw_text_content=text,
            )
            saved += 1
            if args.enqueue_polish:
                job = enqueue_polish_for_args(SOURCE_CODE, story, db_chapter, slug, write_path, "en", args)
                jobs += 1 if job else 0
        except Exception as exc:
            failed += 1
            print(f"[WARN] novelight chapter failed {source_url}: {type(exc).__name__}: {exc}")
            if args.stop_on_error:
                raise
        time.sleep(args.chapter_delay)
    return {"saved": saved, "skipped": skipped, "locked": locked, "failed": failed, "jobs": jobs}


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(description="Crawl Novelight public catalog/free chapter text.")
    parser.add_argument(
        "--story-url",
        default="https://novelight.net/book/the-martial-genius-who-remembers-everything-novel",
        help="Novelight book URL, e.g. https://novelight.net/book/<slug>",
    )
    parser.add_argument("--story-id", default="", help="Existing DB story UUID to reuse instead of upserting a new one.")
    parser.add_argument("--from-chapter", type=int, default=0)
    parser.add_argument("--to-chapter", type=int, default=0)
    parser.add_argument("--max-chapters", type=int, default=0)
    parser.add_argument("--max-catalog-pages", type=int, default=0)
    parser.add_argument("--timeout", type=int, default=30)
    parser.add_argument("--retries", type=int, default=3)
    parser.add_argument("--retry-sleep", type=float, default=1.5)
    parser.add_argument("--catalog-delay", type=float, default=0.3)
    parser.add_argument("--chapter-delay", type=float, default=0.6)
    parser.add_argument("--min-text-chars", type=int, default=200)
    parser.add_argument("--output-root", default="story_data/catalogs/novelight")
    parser.add_argument("--raw-en-output-root", default="story_data/raw_en")
    parser.add_argument("--translated-output-root", default="story_data/translated")
    parser.add_argument("--polished-output-root", default="story_data/polished")
    parser.add_argument("--upsert-db", action="store_true")
    parser.add_argument("--upsert-chapters", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument("--download-text", action="store_true")
    parser.add_argument("--overwrite", action="store_true")
    parser.add_argument(
        "--write-files",
        action="store_true",
        help="Opt-in: persist raw chapterXXXX.txt files under --raw-en-output-root. Default is DB-only.",
    )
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
    slug = safe_slug(catalog.get("slug") or catalog.get("title") or "novelight-story")

    catalog_path = Path(args.output_root) / slug / "chapters.json"
    catalog_path.parent.mkdir(parents=True, exist_ok=True)
    catalog_path.write_text(json.dumps(catalog, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    free = sum(1 for c in catalog.get("chapters") or [] if not c.get("is_locked"))
    total = len(catalog.get("chapters") or [])
    print(
        f"[CATALOG] {catalog.get('title')} | book_id={catalog.get('book_id')} "
        f"chapters={total} free={free} locked={total - free} path={catalog_path}"
    )
    print(f"[META] author={catalog.get('author')!r} cover={catalog.get('cover_image_url')!r} status={catalog.get('status')!r}")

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
