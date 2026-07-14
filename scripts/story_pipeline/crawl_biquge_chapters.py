#!/usr/bin/env python3
"""Crawl 笔趣阁-style mirror catalogs and chapters (requests first).

Playwright is **opt-in only** (`--browser`) and disabled by default to avoid
competing with Ollama GPU workloads. When enabled, Chromium runs with --disable-gpu.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from urllib.parse import urljoin, urlparse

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

CHAPTER_CONTENT_SELECTORS = (
    "#chaptercontent",
    "#content",
    ".content",
    "#BookText",
    "#nr",
    "#nr1",
    ".readcontent",
    "#chapter-content",
    ".chapter-content",
    ".chapter-c",
    "#chapter-c",
)

VERIFY_MARKERS = ("user/verify.html", "加载中", "verify.html")


@dataclass
class BiqugeChapter:
    number: int
    title: str
    url: str
    source_chapter_id: str


def safe_slug(value: str) -> str:
    return _safe_slug(value, fallback="biquge-story")


def story_slug(story_url: str, title: str = "") -> str:
    path = urlparse(story_url).path.rstrip("/")
    parts = [p for p in path.split("/") if p]
    if parts:
        return safe_slug(parts[-1])
    return safe_slug(title)


def is_verify_page(url: str, html: str) -> bool:
    return any(marker in url for marker in VERIFY_MARKERS) or (
        len(html) < 2500 and "加载中" in html and "chaptercontent" not in html.lower()
    )


def extract_chapters(soup: BeautifulSoup, story_url: str) -> list[BiqugeChapter]:
    chapters: list[BiqugeChapter] = []
    seen: set[str] = set()
    base_path = urlparse(story_url).path.rstrip("/")
    host = urlparse(story_url).netloc
    for anchor in soup.select("a[href]"):
        href = anchor.get("href") or ""
        url = urljoin(story_url, href).split("#", 1)[0]
        parsed = urlparse(url)
        if parsed.netloc != host:
            continue
        if not parsed.path.rstrip("/").startswith(base_path):
            continue
        match = re.search(r"/(\d+)\.html?$", parsed.path, flags=re.IGNORECASE)
        if not match:
            continue
        number = int(match.group(1))
        if number <= 0 or url in seen:
            continue
        title = compact_text(anchor.get_text(" ", strip=True)) or f"第{number}章"
        seen.add(url)
        chapters.append(
            BiqugeChapter(
                number=number,
                title=title,
                url=url,
                source_chapter_id=str(number),
            )
        )
    chapters.sort(key=lambda item: item.number)
    return chapters


def parse_catalog(
    story_url: str,
    timeout: int = 30,
    retries: int = 3,
    retry_sleep: float = 2.0,
) -> dict:
    html = fetch_html(story_url, timeout, retries, retry_sleep, label="biquge")
    soup = BeautifulSoup(html, "html.parser")
    title_node = soup.select_one("h1, .book-title, .info h1, meta[property='og:title']")
    if title_node and title_node.name == "meta":
        title = compact_text(title_node.get("content") or "")
    else:
        title = compact_text(title_node.get_text(" ", strip=True)) if title_node else story_slug(story_url)
    author_node = soup.select_one(".author, a[href*='author'], meta[name='author']")
    author = ""
    if author_node is not None:
        author = compact_text(
            author_node.get("content") if author_node.name == "meta" else author_node.get_text(" ", strip=True)
        )
    chapters = extract_chapters(soup, story_url)
    if not chapters:
        raise ValueError("Không parse được chapter nào từ trang biquge.")
    return {
        "source": "biquge",
        "source_host": urlparse(story_url).netloc,
        "story_url": story_url.rstrip("/"),
        "slug": story_slug(story_url, title),
        "title": title,
        "author": author,
        "total_chapters": len(chapters),
        "chapters": [asdict(chapter) for chapter in chapters],
    }


def extract_chapter_text(html: str, *, final_url: str = "") -> str:
    if is_verify_page(final_url, html):
        raise PermissionError("Biquge verify wall — cần browser session hoặc cookie.")
    soup = BeautifulSoup(html, "html.parser")
    for removable in soup.select("script, style, noscript, iframe, nav, header, footer, .ads"):
        removable.decompose()
    for selector in CHAPTER_CONTENT_SELECTORS:
        node = soup.select_one(selector)
        if node and len(node.get_text(strip=True)) > 80:
            return clean_text(node.get_text("\n", strip=True))
    raise ValueError("Cannot find biquge chapter content node.")


def fetch_chapter_text_requests(
    chapter_url: str,
    timeout: int = 30,
    retries: int = 3,
    retry_sleep: float = 2.0,
    *,
    session=None,
) -> str:
    sess = session or make_session()
    own = session is None
    try:
        html = fetch_html(chapter_url, timeout, retries, retry_sleep, session=sess, label="biquge")
        return extract_chapter_text(html, final_url=chapter_url)
    finally:
        if own:
            sess.close()


def import_playwright():
    try:
        from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
        from playwright.sync_api import sync_playwright
    except ModuleNotFoundError as exc:
        raise SystemExit(
            "Playwright chưa cài. Chỉ dùng khi thật sự cần:\n"
            "  viterbox/venv/bin/python -m pip install playwright\n"
            "  viterbox/venv/bin/python -m playwright install chromium\n"
            "Lưu ý: tránh chạy khi Ollama đang dùng GPU nặng."
        ) from exc
    return sync_playwright, PlaywrightTimeoutError


def fetch_chapter_text_browser(
    chapter_url: str,
    *,
    profile_dir: Path,
    headful: bool = False,
    timeout_ms: int = 45_000,
    wait_ms: int = 1500,
) -> str:
    sync_playwright, _ = import_playwright()
    profile_dir.mkdir(parents=True, exist_ok=True)
    # ponytail: single page, GPU off, close immediately — minimize impact on Ollama host
    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            user_data_dir=profile_dir.as_posix(),
            headless=not headful,
            viewport={"width": 1280, "height": 800},
            locale="zh-CN",
            args=[
                "--disable-gpu",
                "--disable-dev-shm-usage",
                "--no-sandbox",
                "--disable-accelerated-2d-canvas",
                "--disable-accelerated-video-decode",
            ],
        )
        try:
            page = context.pages[0] if context.pages else context.new_page()
            page.goto(chapter_url, wait_until="domcontentloaded", timeout=timeout_ms)
            if wait_ms > 0:
                page.wait_for_timeout(wait_ms)
            html = page.content()
            return extract_chapter_text(html, final_url=page.url)
        finally:
            context.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Crawl biquge mirror (requests default, browser opt-in).")
    parser.add_argument(
        "story_url",
        nargs="?",
        default="https://www.qx11.cc/chapter/126584/",
        help="Trang truyện biquge, ví dụ qx11/bqtv/bq99.",
    )
    parser.add_argument("--output", default="")
    parser.add_argument("--probe", action="store_true", help="Chỉ probe catalog + vài chương, không tải hết.")
    parser.add_argument("--probe-chapters", default="1,18,226")
    parser.add_argument("--download-chapters", action="store_true")
    parser.add_argument("--browser", action="store_true", help="Dùng Playwright khi requests bị verify (tốn RAM/CPU).")
    parser.add_argument("--headful", action="store_true", help="Mở browser thật để vượt verify thủ công.")
    parser.add_argument("--profile-dir", default=".browser/biquge")
    parser.add_argument("--browser-wait-ms", type=int, default=1500)
    parser.add_argument("--max-browser-chapters", type=int, default=3, help="Giới hạn số chương fetch bằng browser.")
    parser.add_argument("--text-output-root", default="story_data/raw_zh")
    parser.add_argument("--from-chapter", type=int, default=1)
    parser.add_argument("--to-chapter", type=int, default=0)
    parser.add_argument("--chapter-delay", type=float, default=1.0)
    parser.add_argument("--overwrite", action="store_true")
    parser.add_argument("--timeout", type=int, default=30)
    parser.add_argument("--retries", type=int, default=3)
    parser.add_argument("--retry-sleep", type=float, default=2.0)
    args = parser.parse_args()

    if args.browser:
        print(
            "[WARN] Playwright enabled — Chromium sẽ dùng RAM/CPU. GPU disabled via flags; "
            "vẫn nên tránh chạy song song lúc Ollama translate/polish nặng."
        )

    catalog = parse_catalog(args.story_url, args.timeout, args.retries, args.retry_sleep)
    output_path = (
        Path(args.output)
        if args.output
        else Path("story_data/biquge/catalogs") / catalog["slug"] / "chapters.json"
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(catalog, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Catalog: {catalog['title']} | host={catalog['source_host']} | chapters={catalog['total_chapters']}")
    print(f"Saved: {output_path}")

    if not args.probe and not args.download_chapters:
        return

    by_number = {int(ch["number"]): ch for ch in catalog["chapters"]}
    if args.probe:
        targets = [int(x) for x in re.split(r"[\s,]+", args.probe_chapters.strip()) if x]
    else:
        end = args.to_chapter or max(by_number)
        targets = [n for n in sorted(by_number) if args.from_chapter <= n <= end]

    browser_used = 0
    slug = catalog["slug"]
    text_root = Path(args.text_output_root) / slug
    if args.download_chapters:
        text_root.mkdir(parents=True, exist_ok=True)

    session = make_session()
    try:
        for number in targets:
            chapter = by_number[number]
            url = chapter["url"]
            mode = "requests"
            try:
                text = fetch_chapter_text_requests(
                    url, args.timeout, args.retries, args.retry_sleep, session=session
                )
            except PermissionError:
                if not args.browser or browser_used >= args.max_browser_chapters:
                    print(f"[VERIFY] ch{number:03d} blocked at {url}")
                    continue
                mode = "browser"
                browser_used += 1
                text = fetch_chapter_text_browser(
                    url,
                    profile_dir=Path(args.profile_dir),
                    headful=args.headful,
                    wait_ms=args.browser_wait_ms,
                )
            except Exception as exc:
                print(f"[FAIL] ch{number:03d} {url} | {exc}")
                continue

            print(f"[OK] ch{number:03d} via {mode} chars={len(text)} | {chapter['title'][:50]}")
            if args.download_chapters:
                out_path = text_root / f"chapter{number:04d}.txt"
                if out_path.exists() and not args.overwrite:
                    print(f"  skip exists {out_path}")
                else:
                    out_path.write_text(f"{chapter['title']}\n\n{text}\n", encoding="utf-8")
            if args.chapter_delay > 0:
                time.sleep(args.chapter_delay)
    finally:
        session.close()

    if browser_used:
        print(f"Browser fetches: {browser_used} (limit {args.max_browser_chapters})")


if __name__ == "__main__":
    main()
