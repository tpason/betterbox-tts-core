#!/usr/bin/env python3
"""Crawl Fanqie (番茄小说) catalog and chapter text from the official site.

Catalog uses the public directory API. Chapter body uses reader page JSON and
a static glyph-id font map (see fanqie_font_map.py).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from urllib.parse import urlparse

from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.story_pipeline.crawl_utils import (  # noqa: E402
    clean_text,
    compact_text,
    fetch_html,
    make_session,
    safe_slug as _safe_slug,
)
from scripts.story_pipeline.http_cookies import (  # noqa: E402
    apply_cookies,
    load_cookie_jar,
    parse_cookie_header,
)
from scripts.story_pipeline.fanqie_font_map import FONT_MAP  # noqa: E402
from scripts.story_pipeline.fanqie_mirror_api import fetch_chapter_text_mirror  # noqa: E402


@dataclass
class FanqieCrawlOptions:
    cookie_header: str = ""
    cookie_file: str = ""

    def cookie_map(self) -> dict[str, str]:
        cookies: dict[str, str] = {}
        if self.cookie_file:
            cookies.update(load_cookie_jar(self.cookie_file))
        if self.cookie_header:
            cookies.update(parse_cookie_header(self.cookie_header))
        return cookies

    def session(self, extra_headers: dict[str, str] | None = None):
        headers = {"Accept-Language": "zh-CN,zh;q=0.9"}
        if extra_headers:
            headers.update(extra_headers)
        session = make_session(headers)
        cookies = self.cookie_map()
        if cookies:
            apply_cookies(session, cookies, domain=".fanqienovel.com")
        return session


FANQIE_PAGE_URL = "https://fanqienovel.com/page/{book_id}"
FANQIE_READER_URL = "https://fanqienovel.com/reader/{item_id}"
FANQIE_CATALOG_API = "https://fanqienovel.com/api/reader/directory/detail?bookId={book_id}"


@dataclass
class FanqieChapter:
    position: int
    number: int
    title: str
    url: str
    item_id: str
    volume: str
    is_locked: bool
    need_pay: bool


def safe_slug(value: str) -> str:
    return _safe_slug(value, fallback="fanqie_book")


def book_id_from_url(book_url: str) -> str:
    match = re.search(r"/(?:page|book)/(\d+)", book_url)
    if match:
        return match.group(1)
    match = re.search(r"(\d{10,})", book_url)
    if match:
        return match.group(1)
    raise ValueError(f"Cannot parse Fanqie book id from URL: {book_url}")


def parse_initial_state(html: str) -> dict:
    match = re.search(r"window\.__INITIAL_STATE__\s*=\s*({.*?});", html, flags=re.DOTALL)
    if not match:
        return {}
    try:
        return json.loads(match.group(1))
    except json.JSONDecodeError:
        return {}


def fetch_catalog_api(book_id: str, timeout: int, retries: int, retry_sleep: float) -> dict:
    session = make_session(
        {
            "Accept": "application/json",
            "Accept-Language": "zh-CN,zh;q=0.9",
            "Referer": FANQIE_PAGE_URL.format(book_id=book_id),
        }
    )
    try:
        url = FANQIE_CATALOG_API.format(book_id=book_id)
        response = session.get(url, timeout=timeout)
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict) or payload.get("code") not in (0, None):
            raise ValueError(f"Fanqie catalog API error: {payload.get('message') or payload}")
        data = payload.get("data")
        if not isinstance(data, dict):
            raise ValueError("Fanqie catalog API returned empty data.")
        return data
    finally:
        session.close()


def extract_page_metadata(book_url: str, timeout: int, retries: int, retry_sleep: float) -> dict[str, str]:
    html = fetch_html(
        book_url,
        timeout,
        retries,
        retry_sleep,
        label="fanqie",
        session=make_session({"Accept-Language": "zh-CN,zh;q=0.9"}),
    )
    soup = BeautifulSoup(html, "html.parser")
    state = parse_initial_state(html)
    page_data = ((state.get("page") or {}).get("pageData") or {}) if isinstance(state, dict) else {}

    title = compact_text(page_data.get("bookName") or "")
    if not title:
        title_node = soup.select_one("h1, .book-name, .info-name")
        title = compact_text(title_node.get_text(" ", strip=True)) if title_node else ""

    author = compact_text(page_data.get("author") or "")
    if not author:
        author_node = soup.select_one(".author-name, .author, a[href*='/author/']")
        author = compact_text(author_node.get_text(" ", strip=True)) if author_node else ""

    description = compact_text(page_data.get("abstract") or page_data.get("bookAbstract") or "")
    if not description:
        desc_node = soup.select_one("meta[name='description'], meta[property='og:description']")
        description = compact_text(desc_node.get("content") if desc_node else "")

    cover_image_url = compact_text(page_data.get("thumbUri") or page_data.get("cover") or "")
    if not cover_image_url:
        cover_node = soup.select_one("meta[property='og:image'], .book-cover img, img")
        if cover_node:
            cover_image_url = cover_node.get("content") or cover_node.get("src") or cover_node.get("data-src") or ""

    status = compact_text(page_data.get("creationStatus") or page_data.get("bookStatus") or "")
    if not status:
        page_text = compact_text(soup.get_text(" ", strip=True))
        if re.search(r"已完结|完结", page_text):
            status = "已完结"

    return {
        "title": title,
        "author": author,
        "description": description,
        "cover_image_url": cover_image_url,
        "status": status,
    }


def chapters_from_api(data: dict) -> list[FanqieChapter]:
    chapters: list[FanqieChapter] = []
    grouped = data.get("chapterListWithVolume") or []
    if not isinstance(grouped, list):
        grouped = []

    for volume_block in grouped:
        if not isinstance(volume_block, list):
            continue
        for item in volume_block:
            if not isinstance(item, dict):
                continue
            item_id = compact_text(str(item.get("itemId") or ""))
            title = compact_text(str(item.get("title") or ""))
            if not item_id or not title:
                continue
            number_text = compact_text(str(item.get("realChapterOrder") or ""))
            number = int(number_text) if number_text.isdigit() else len(chapters) + 1
            chapters.append(
                FanqieChapter(
                    position=len(chapters) + 1,
                    number=number,
                    title=title,
                    url=FANQIE_READER_URL.format(item_id=item_id),
                    item_id=item_id,
                    volume=compact_text(str(item.get("volume_name") or "")),
                    is_locked=bool(item.get("isChapterLock")),
                    need_pay=bool(int(item.get("needPay") or 0)),
                )
            )

    if chapters:
        return chapters

    item_ids = data.get("allItemIds") or []
    if not isinstance(item_ids, list):
        return []
    for index, raw_item_id in enumerate(item_ids, start=1):
        item_id = compact_text(str(raw_item_id))
        if not item_id:
            continue
        chapters.append(
            FanqieChapter(
                position=index,
                number=index,
                title=f"第{index}章",
                url=FANQIE_READER_URL.format(item_id=item_id),
                item_id=item_id,
                volume="",
                is_locked=False,
                need_pay=False,
            )
        )
    return chapters


def parse_catalog(
    book_url: str,
    timeout: int = 30,
    retries: int = 3,
    retry_sleep: float = 2.0,
) -> dict:
    book_id = book_id_from_url(book_url)
    normalized_url = FANQIE_PAGE_URL.format(book_id=book_id)
    metadata = extract_page_metadata(normalized_url, timeout, retries, retry_sleep)
    api_data = fetch_catalog_api(book_id, timeout, retries, retry_sleep)
    chapters = chapters_from_api(api_data)
    if not chapters:
        raise ValueError(
            "Không parse được chapter nào từ Fanqie. API có thể đã đổi hoặc book id không hợp lệ."
        )

    title = metadata.get("title") or book_id
    author = metadata.get("author") or ""
    if author:
        author = re.split(r"\s+希望创作|作品简介|番茄小说", author, maxsplit=1)[0].strip()
    return {
        "source": "fanqie",
        "book_id": book_id,
        "book_url": normalized_url,
        "story_url": normalized_url,
        "slug": f"fanqie-{book_id}",
        "title": title,
        "author": author,
        "description": metadata.get("description") or "",
        "status": metadata.get("status") or "",
        "cover_image_url": metadata.get("cover_image_url") or "",
        "total_chapters": len(chapters),
        "locked_chapters": sum(1 for chapter in chapters if chapter.is_locked or chapter.need_pay),
        "chapters": [asdict(chapter) for chapter in chapters],
    }


def decrypt_fanqie_text(content: str) -> str:
    return "".join(FONT_MAP.get(str(ord(char)), char) for char in content)


def extract_chapter_html(html: str, *, ignore_lock: bool = False) -> str:
    state = parse_initial_state(html)
    chapter_data = ((state.get("reader") or {}).get("chapterData") or {}) if isinstance(state, dict) else {}
    content = chapter_data.get("content")
    if not isinstance(content, str) or not content.strip():
        raise ValueError("Fanqie reader page has no chapterData.content")
    if not ignore_lock and (chapter_data.get("isChapterLock") or int(chapter_data.get("needPay") or 0)):
        raise PermissionError("Fanqie chapter is locked or requires payment")
    return content


def extract_chapter_text(html: str, *, ignore_lock: bool = False) -> str:
    soup = BeautifulSoup(extract_chapter_html(html, ignore_lock=ignore_lock), "html.parser")
    for removable in soup.select("script, style, noscript, iframe, img"):
        removable.decompose()
    text = clean_text(soup.get_text("\n", strip=True))
    if not text:
        raise ValueError("Fanqie chapter content is empty after HTML cleanup")
    return decrypt_fanqie_text(text)


def fetch_chapter_text(
    chapter_url: str,
    timeout: int = 30,
    retries: int = 3,
    retry_sleep: float = 2.0,
    *,
    options: FanqieCrawlOptions | None = None,
) -> str:
    opts = options or FanqieCrawlOptions()
    session = opts.session()
    try:
        html = fetch_html(
            chapter_url,
            timeout,
            retries,
            retry_sleep,
            label="fanqie",
            session=session,
        )
        return extract_chapter_text(html)
    finally:
        session.close()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Crawl Fanqie catalog và/hoặc nội dung chương từ trang chính thức."
    )
    parser.add_argument(
        "book_url",
        nargs="?",
        default="https://fanqienovel.com/page/7021084072755596302",
        help="Ví dụ: https://fanqienovel.com/page/7021084072755596302",
    )
    parser.add_argument("--output", default="", help="Mặc định: story_data/fanqie/catalogs/<book_id>/chapters.json")
    parser.add_argument("--download-chapters", action="store_true", help="Tải nội dung chương sau khi lưu catalog.")
    parser.add_argument("--text-output-root", default="story_data/raw_zh")
    parser.add_argument("--from-chapter", type=int, default=1)
    parser.add_argument("--to-chapter", type=int, default=0, help="0 = đến chương cuối.")
    parser.add_argument("--chapter-delay", type=float, default=1.0)
    parser.add_argument("--overwrite", action="store_true")
    parser.add_argument("--timeout", type=int, default=30)
    parser.add_argument("--retries", type=int, default=3)
    parser.add_argument("--retry-sleep", type=float, default=2.0)
    parser.add_argument("--cookie-file", default="", help="Cookie export JSON/Netscape từ browser đã login Fanqie.")
    parser.add_argument("--cookie-header", default="", help='Inline Cookie header: "k=v; k2=v2".')
    parser.add_argument(
        "--mirror-api",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Dùng Fanqie mirror API để tải nội dung (full chapter, không paywall).",
    )
    args = parser.parse_args()

    crawl_options = FanqieCrawlOptions(
        cookie_file=args.cookie_file,
        cookie_header=args.cookie_header,
    )

    payload = parse_catalog(args.book_url, args.timeout, args.retries, args.retry_sleep)
    output_path = (
        Path(args.output)
        if args.output
        else Path("story_data/fanqie/catalogs") / payload["book_id"] / "chapters.json"
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(
        f"Hoàn tất. {payload['title']} | total={payload['total_chapters']} | "
        f"locked={payload['locked_chapters']}"
    )
    print(f"Đã lưu: {output_path}")

    if not args.download_chapters:
        return

    slug = payload["slug"]
    text_root = Path(args.text_output_root) / slug
    text_root.mkdir(parents=True, exist_ok=True)
    end_chapter = args.to_chapter or max(int(ch.get("number") or 0) for ch in payload["chapters"])
    downloaded = 0
    for chapter in payload["chapters"]:
        number = int(chapter.get("number") or 0)
        if number < args.from_chapter or number > end_chapter:
            continue
        if chapter.get("is_locked") or chapter.get("need_pay"):
            if not args.mirror_api and not crawl_options.cookie_map():
                print(f"[SKIP] locked fanqie {slug}/chapter{number:04d}")
                continue
        out_path = text_root / f"chapter{number:04d}.txt"
        if out_path.exists() and not args.overwrite:
            print(f"[SKIP] exists {out_path}")
            continue
        try:
            item_id = str(chapter.get("item_id") or "")
            if args.mirror_api and item_id:
                body = fetch_chapter_text_mirror(item_id, timeout=args.timeout)
            else:
                body = fetch_chapter_text(
                    chapter["url"],
                    timeout=args.timeout,
                    retries=args.retries,
                    retry_sleep=args.retry_sleep,
                    options=crawl_options,
                )
            title = chapter.get("title") or f"第{number}章"
            out_path.write_text(f"{title}\n\n{body}\n", encoding="utf-8")
            downloaded += 1
            print(f"[OK] fanqie {slug}/chapter{number:04d} chars={len(body)}")
        except Exception as exc:
            print(f"[WARN] fanqie skip {chapter.get('url')}: {exc}")
        if args.chapter_delay > 0:
            time.sleep(args.chapter_delay)
    print(f"Đã tải {downloaded} chương vào {text_root}")


if __name__ == "__main__":
    main()
