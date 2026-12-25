#!/usr/bin/env python3
"""Crawl Fenrir Realm (fenrirealm.com) public novel metadata, catalog, and free chapters.

Fenrir Realm is a SvelteKit reader backed by a JSON API (``/api/new/v2``). It is the
primary free fan-translation source for several Korean web novels and exposes far more
free chapters than mirror sites. This crawler only imports chapters that are free:

- a catalog entry is free when ``locked.price == 0``;
- premium chapters return only a short excerpt from the content endpoint, which is
  also treated as locked.

Endpoints used (discovered from the SvelteKit route chunks):

- Series metadata: GET /api/new/v2/series/{slug}
- Chapter catalog: GET /api/new/v2/series/{slug}/chapters
- Chapter content:  GET /api/new/v2/series/{slug}/{chapter_slug}   (ProseMirror/TipTap JSON)

Example:
  viterbox/venv/bin/python scripts/story_pipeline/crawl_fenrirealm_chapters.py \
    --story-url https://fenrirealm.com/series/the-genius-warrior-who-remembers-everything \
    --upsert-db --download-text --enqueue-polish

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


BASE_URL = "https://fenrirealm.com"
API_BASE_URL = f"{BASE_URL}/api/new/v2"
SOURCE_CODE = "fenrirealm"
SOURCE_NAME = "Fenrir Realm"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json,text/plain,*/*",
    "Accept-Language": "en-US,en;q=0.9,vi;q=0.8",
}


@dataclass
class FenrirChapter:
    number: int
    title: str
    url: str
    source_chapter_id: str
    slug: str
    group_slug: str = ""
    price: int = 0
    is_locked: bool = False


# ---------------------------------------------------------------------------
# HTTP helper
# ---------------------------------------------------------------------------

def api_get(
    session: requests.Session,
    path: str,
    *,
    timeout: int,
    retries: int,
    retry_sleep: float,
    referer: str | None = None,
) -> Any:
    url = path if path.startswith("http") else f"{API_BASE_URL}/{path.lstrip('/')}"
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
            return response.json()
        except (requests.RequestException, json.JSONDecodeError) as exc:
            last_error = exc
            if attempt < retries:
                time.sleep(retry_sleep * attempt)
    raise RuntimeError(f"Cannot fetch Fenrir Realm API after {retries} attempts: {url} | {last_error}") from last_error


# ---------------------------------------------------------------------------
# URL / slug helpers
# ---------------------------------------------------------------------------

def parse_story_slug(url_or_slug: str) -> str:
    value = (url_or_slug or "").strip()
    if not value:
        return ""
    if "://" not in value:
        return safe_slug(value, "fenrirealm-story")
    parts = [part for part in urlparse(value).path.split("/") if part]
    if "series" in parts:
        index = parts.index("series")
        if len(parts) > index + 1:
            return parts[index + 1]
    return parts[-1] if parts else ""


def canonical_story_url(slug: str) -> str:
    return f"{BASE_URL}/series/{slug}"


def canonical_chapter_url(slug: str, chapter_slug: str, group_slug: str = "") -> str:
    if group_slug:
        return f"{BASE_URL}/series/{slug}/{group_slug}/{chapter_slug}"
    return f"{BASE_URL}/series/{slug}/{chapter_slug}"


# ---------------------------------------------------------------------------
# ProseMirror / TipTap document -> plain text
# ---------------------------------------------------------------------------

_BLOCK_TYPES = {
    "paragraph",
    "heading",
    "blockquote",
    "bulletList",
    "orderedList",
    "listItem",
    "codeBlock",
    "asciiDiagram",
    "systemWindow",
    "horizontalRule",
}


def prosemirror_to_text(doc: Any) -> str:
    """Flatten a ProseMirror/TipTap JSON document into paragraph-separated text."""
    blocks: list[str] = []

    def render_inline(node: dict[str, Any]) -> str:
        node_type = node.get("type")
        if node_type == "text":
            return str(node.get("text") or "")
        if node_type == "hardBreak":
            return "\n"
        return "".join(render_inline(child) for child in node.get("content") or [] if isinstance(child, dict))

    def walk(node: dict[str, Any]) -> None:
        node_type = node.get("type")
        children = [child for child in node.get("content") or [] if isinstance(child, dict)]
        if node_type in {"paragraph", "heading", "codeBlock", "asciiDiagram"}:
            text = "".join(render_inline(child) for child in children)
            text = compact_text(text.replace("\n", " ")) if node_type != "asciiDiagram" else text
            if text:
                blocks.append(text)
            return
        if node_type == "horizontalRule":
            blocks.append("***")
            return
        # doc / lists / blockquote / systemWindow: recurse into block children
        for child in children:
            walk(child)

    if isinstance(doc, dict):
        walk(doc)
    return clean_text("\n".join(blocks))


def chapter_content_to_text(content: Any) -> str:
    """Content may arrive as a JSON string, a ProseMirror dict, or raw HTML."""
    if isinstance(content, str):
        stripped = content.strip()
        if stripped.startswith("{"):
            try:
                return prosemirror_to_text(json.loads(stripped))
            except json.JSONDecodeError:
                pass
        if "<" in stripped and ">" in stripped:
            soup = BeautifulSoup(stripped, "html.parser")
            lines = [compact_text(line) for line in soup.get_text("\n", strip=True).splitlines()]
            return clean_text("\n".join(line for line in lines if line))
        return clean_text(stripped)
    if isinstance(content, dict):
        return prosemirror_to_text(content)
    return ""


# ---------------------------------------------------------------------------
# Metadata + catalog
# ---------------------------------------------------------------------------

def _unwrap(payload: Any) -> dict[str, Any]:
    if isinstance(payload, dict) and "data" in payload and isinstance(payload["data"], dict):
        return payload["data"]
    return payload if isinstance(payload, dict) else {}


def _names(items: Any) -> list[str]:
    result: list[str] = []
    for item in items or []:
        if isinstance(item, dict):
            name = compact_text(item.get("name") or item.get("title"))
        else:
            name = compact_text(str(item))
        if name:
            result.append(name)
    return list(dict.fromkeys(result))


def extract_story_metadata(series: dict[str, Any], slug: str) -> dict[str, Any]:
    description_html = str(series.get("description") or "")
    desc_soup = BeautifulSoup(description_html, "html.parser")
    # Block-level breaks become newlines; inline tags (<strong>/<em>) stay on one line.
    for block in desc_soup.select("p, br, div"):
        block.append("\n")
    description = clean_text(desc_soup.get_text(" ", strip=True))
    author_match = re.search(r"by\s*<strong>(.*?)</strong>", description_html, flags=re.IGNORECASE)
    author = compact_text(BeautifulSoup(author_match.group(1), "html.parser").get_text()) if author_match else ""

    cover = str(series.get("cover") or "")
    cover = urljoin(BASE_URL + "/", cover) if cover and not cover.startswith("http") else cover

    genres = _names(series.get("genres"))
    tags = _names(series.get("tags"))

    return {
        "source": SOURCE_CODE,
        "source_story_id": str(series.get("id") or slug),
        "story_url": canonical_story_url(slug),
        "slug": slug,
        "title": compact_text(series.get("title")) or slug.replace("-", " ").title(),
        "original_title": compact_text(series.get("title")),
        "alternative_title": compact_text(series.get("alt_title")),
        "author": author,
        "tags": list(dict.fromkeys(genres + tags)),
        "category": ", ".join(genres) or ", ".join(tags),
        "status": compact_text(series.get("status")),
        "language": "en",
        "source_language": "Korean",
        "description": description,
        "cover_image_url": cover,
        "nu_link": compact_text(series.get("nu_link")),
        "metadata_extra": {"stats": series.get("stats") or {}},
    }


def fetch_series(session: requests.Session, slug: str, args: argparse.Namespace) -> dict[str, Any]:
    payload = api_get(
        session,
        f"/series/{slug}",
        timeout=args.timeout,
        retries=args.retries,
        retry_sleep=args.retry_sleep,
        referer=canonical_story_url(slug),
    )
    series = _unwrap(payload)
    if not series.get("id"):
        raise RuntimeError(f"Fenrir Realm series not found for slug={slug!r}")
    return series


def fetch_all_chapters(
    session: requests.Session,
    slug: str,
    args: argparse.Namespace,
) -> list[FenrirChapter]:
    payload = api_get(
        session,
        f"/series/{slug}/chapters",
        timeout=args.timeout,
        retries=args.retries,
        retry_sleep=args.retry_sleep,
        referer=canonical_story_url(slug),
    )
    rows = payload if isinstance(payload, list) else (payload.get("data") or payload.get("chapters") or [])
    chapters: list[FenrirChapter] = []
    seen: set[str] = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        chapter_id = str(row.get("id") or "")
        if not chapter_id or chapter_id in seen:
            continue
        seen.add(chapter_id)
        number = int(row.get("number") or (row.get("index") or 0) + 1)
        chapter_slug = str(row.get("slug") or number)
        group = row.get("group") if isinstance(row.get("group"), dict) else {}
        group_slug = str(group.get("slug") or "")
        price = int((row.get("locked") or {}).get("price") or 0) if isinstance(row.get("locked"), dict) else int(row.get("price") or 0)
        chapters.append(
            FenrirChapter(
                number=number,
                title=compact_text(row.get("title") or row.get("name")) or f"Chapter {number}",
                url=canonical_chapter_url(slug, chapter_slug, group_slug),
                source_chapter_id=chapter_id,
                slug=chapter_slug,
                group_slug=group_slug,
                price=price,
                is_locked=price > 0,
            )
        )
    return sorted(chapters, key=lambda chapter: chapter.number)


def parse_catalog(story_url: str, args: argparse.Namespace, session: requests.Session) -> dict[str, Any]:
    slug = parse_story_slug(story_url)
    if not slug:
        raise ValueError(f"Cannot derive Fenrir Realm slug from URL: {story_url}")
    series = fetch_series(session, slug, args)
    metadata = extract_story_metadata(series, slug)
    chapters = fetch_all_chapters(session, slug, args)
    metadata["total_chapters"] = len(chapters)
    return {
        **metadata,
        "catalog_url": canonical_story_url(slug),
        "chapters": [asdict(chapter) for chapter in chapters],
        "crawled_at": datetime.now(timezone.utc).isoformat(),
    }


def fetch_chapter_text(
    session: requests.Session,
    slug: str,
    chapter: dict[str, Any],
    args: argparse.Namespace,
) -> str:
    chapter_slug = str(chapter.get("slug") or chapter.get("number") or "")
    group_slug = str(chapter.get("group_slug") or "")
    path = f"/series/{slug}/{group_slug}/{chapter_slug}" if group_slug else f"/series/{slug}/{chapter_slug}"
    payload = api_get(
        session,
        path,
        timeout=args.timeout,
        retries=args.retries,
        retry_sleep=args.retry_sleep,
        referer=chapter.get("url") or canonical_chapter_url(slug, chapter_slug, group_slug),
    )
    detail = _unwrap(payload)
    price = int((detail.get("locked") or {}).get("price") or 0) if isinstance(detail.get("locked"), dict) else 0
    if price > 0 and (detail.get("bought") or {}).get("bought_at") is None:
        raise RuntimeError(f"premium chapter (price={price})")
    text = chapter_content_to_text(detail.get("content"))
    if not text:
        raise RuntimeError("locked/empty chapter content")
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
            "title": catalog.get("title") or catalog.get("slug") or "Fenrir Realm Story",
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
                "alternative_title": catalog.get("alternative_title") or "",
                "nu_link": catalog.get("nu_link") or "",
                "source_author": catalog.get("author") or "",
                "source_description": catalog.get("description") or "",
                "source_language": "Korean",
                "stats": (catalog.get("metadata_extra") or {}).get("stats") or {},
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
                "lock_reason": f"premium price={chapter.get('price')}" if is_locked else "",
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
    slug = catalog.get("slug") or safe_slug(catalog.get("title") or "fenrirealm-story")
    chapters = list(catalog.get("chapters") or [])
    if args.from_chapter:
        chapters = [c for c in chapters if int(c.get("number") or 0) >= args.from_chapter]
    if args.to_chapter:
        chapters = [c for c in chapters if int(c.get("number") or 0) <= args.to_chapter]
    if args.max_chapters:
        chapters = chapters[: args.max_chapters]
    persist_files = bool(args.write_files) and not args.no_write_files
    out_slug = safe_slug(slug)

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
        chapter_id = str(chapter.get("source_chapter_id") or number)
        source_url = chapter.get("url") or canonical_chapter_url(slug, str(chapter.get("slug") or number))

        if chapter.get("is_locked"):
            locked += 1
            if args.upsert_db:
                upsert_downloaded_chapter(
                    story,
                    source_chapter_id=chapter_id,
                    chapter_number=number,
                    title=title,
                    source_url=source_url,
                    raw_language="en",
                    raw_path=None,
                    raw_text_content=None,
                    is_locked=True,
                    lock_reason=f"premium price={chapter.get('price')}",
                )
            print(f"[SKIP] locked/premium {out_slug}/chapter{number:04d} price={chapter.get('price')}")
            continue

        try:
            content = fetch_chapter_text(session, slug, chapter, args)
            if not content or len(content) < args.min_text_chars:
                print(f"[SKIP] short/empty {out_slug}/chapter{number:04d}")
                skipped += 1
                continue
            # Fenrir content already opens with its own "Chapter N. <title>" heading;
            # only prepend the catalog title when that heading is missing.
            first_line = content.lstrip().splitlines()[0] if content.strip() else ""
            has_heading = re.match(r"^\s*chapter\s+\d+\b", first_line, flags=re.IGNORECASE) is not None
            text = (content if has_heading else f"{title}\n\n{content}").strip() + "\n"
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
            print(f"[WARN] fenrirealm chapter failed {source_url}: {type(exc).__name__}: {exc}")
            if args.stop_on_error:
                raise
        time.sleep(args.chapter_delay)
    return {"saved": saved, "skipped": skipped, "locked": locked, "failed": failed, "jobs": jobs}


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(description="Crawl Fenrir Realm public catalog/free chapter text.")
    parser.add_argument(
        "--story-url",
        default="https://fenrirealm.com/series/the-genius-warrior-who-remembers-everything",
        help="Fenrir Realm series URL, e.g. https://fenrirealm.com/series/<slug>",
    )
    parser.add_argument("--story-id", default="", help="Existing DB story UUID to reuse instead of upserting a new one.")
    parser.add_argument("--from-chapter", type=int, default=0)
    parser.add_argument("--to-chapter", type=int, default=0)
    parser.add_argument("--max-chapters", type=int, default=0)
    parser.add_argument("--timeout", type=int, default=30)
    parser.add_argument("--retries", type=int, default=3)
    parser.add_argument("--retry-sleep", type=float, default=1.5)
    parser.add_argument("--chapter-delay", type=float, default=0.6)
    parser.add_argument("--min-text-chars", type=int, default=200)
    parser.add_argument("--output-root", default="story_data/catalogs/fenrirealm")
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
    parser.add_argument("--no-catalog-file", action="store_true", help="Do not write the catalog JSON to disk (fully DB-only, no local files).")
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
    slug = safe_slug(catalog.get("slug") or catalog.get("title") or "fenrirealm-story")

    chs = catalog.get("chapters") or []
    free = sum(1 for c in chs if not c.get("is_locked"))
    if args.no_catalog_file:
        print(
            f"[CATALOG] {catalog.get('title')} | id={catalog.get('source_story_id')} "
            f"chapters={len(chs)} free={free} locked={len(chs) - free} (db-only, no catalog file)"
        )
    else:
        catalog_path = Path(args.output_root) / slug / "chapters.json"
        catalog_path.parent.mkdir(parents=True, exist_ok=True)
        catalog_path.write_text(json.dumps(catalog, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(
            f"[CATALOG] {catalog.get('title')} | id={catalog.get('source_story_id')} "
            f"chapters={len(chs)} free={free} locked={len(chs) - free} path={catalog_path}"
        )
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
