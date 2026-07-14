#!/usr/bin/env python3
"""Probe Fanqie chapter access (free vs login-locked) using requests + optional cookies.

Does NOT use Playwright — safe to run while Ollama uses GPU.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.story_pipeline.crawl_fanqie_catalog import (  # noqa: E402
    FanqieCrawlOptions,
    extract_chapter_text,
    parse_catalog,
    parse_initial_state,
)
from scripts.story_pipeline.crawl_utils import make_session  # noqa: E402
from scripts.story_pipeline.http_cookies import cookie_names, looks_like_fanqie_cookie  # noqa: E402


DEFAULT_BOOK_URL = "https://fanqienovel.com/page/7021084072755596302"
DEFAULT_PROBE_CHAPTERS = (1, 10, 11, 18, 28, 84, 110, 226)


def build_session(cookie_header: str, cookie_file: str):
    opts = FanqieCrawlOptions(cookie_header=cookie_header, cookie_file=cookie_file)
    return opts.session(), opts.cookie_map()


def probe_chapter(session, chapter: dict) -> dict:
    url = chapter["url"]
    response = session.get(url, timeout=30)
    html = response.text
    state = parse_initial_state(html)
    chapter_data = ((state.get("reader") or {}).get("chapterData") or {}) if isinstance(state, dict) else {}
    locked = bool(chapter_data.get("isChapterLock")) or bool(int(chapter_data.get("needPay") or 0))
    content_len = len(str(chapter_data.get("content") or ""))
    readable = False
    text_len = 0
    error = ""
    if not locked:
        try:
            text = extract_chapter_text(html)
            text_len = len(text)
            readable = text_len >= 200
        except Exception as exc:
            error = str(exc)
    return {
        "number": chapter.get("number"),
        "title": chapter.get("title"),
        "url": url,
        "http_status": response.status_code,
        "reader_locked": locked,
        "content_html_len": content_len,
        "readable": readable,
        "text_len": text_len,
        "error": error,
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Probe Fanqie unlock status (requests only, no Playwright)."
    )
    parser.add_argument("book_url", nargs="?", default=DEFAULT_BOOK_URL)
    parser.add_argument("--cookie-file", default="", help="JSON hoặc Netscape cookie export từ browser.")
    parser.add_argument("--cookie-header", default="", help='Inline Cookie header, ví dụ: "name=value; name2=value2".')
    parser.add_argument(
        "--chapters",
        default="",
        help="Danh sách chương cần probe, ví dụ: 1,10,11,18,226. Bỏ trống = mặc định.",
    )
    parser.add_argument("--scan-unlocked", action="store_true", help="Quét nhanh toàn bộ catalog (chậm hơn).")
    parser.add_argument("--max-scan", type=int, default=0, help="Giới hạn số chương khi --scan-unlocked.")
    parser.add_argument("--output", default="", help="Ghi JSON report ra file.")
    args = parser.parse_args()

    session, cookies = build_session(args.cookie_header, args.cookie_file)
    try:
        catalog = parse_catalog(args.book_url)
        print(f"Book: {catalog['title']} | total={catalog['total_chapters']} | catalog_locked={catalog['locked_chapters']}")
        if cookies:
            print(f"Cookies: {len(cookies)} keys ({cookie_names(cookies)})")
            if not looks_like_fanqie_cookie(cookies):
                print("[WARN] Cookie file không có tên giống session Fanqie — có thể chưa login đúng site.")
        else:
            print("Cookies: (none) — chỉ probe guest/free tier")

        by_number = {int(ch["number"]): ch for ch in catalog["chapters"]}
        if args.scan_unlocked:
            targets = sorted(by_number)
            if args.max_scan:
                targets = targets[: args.max_scan]
        elif args.chapters.strip():
            targets = [int(x) for x in re.split(r"[\s,]+", args.chapters.strip()) if x]
        else:
            targets = [n for n in DEFAULT_PROBE_CHAPTERS if n in by_number]

        results = []
        unlocked = 0
        for number in targets:
            result = probe_chapter(session, by_number[number])
            results.append(result)
            if result["readable"]:
                unlocked += 1
            status = "OK" if result["readable"] else ("LOCKED" if result["reader_locked"] else "FAIL")
            print(
                f" ch{number:03d} {status} locked={result['reader_locked']} "
                f"html={result['content_html_len']} text={result['text_len']} | {result['title'][:40]}"
            )
            if result["error"]:
                print(f"       err: {result['error']}")

        print(f"Readable: {unlocked}/{len(results)} probed chapters")
        if args.scan_unlocked and unlocked < catalog["total_chapters"]:
            print(
                f"[INFO] Guest thường chỉ free ~10 ch. Để 226 ch cần cookie login Fanqie hợp lệ "
                f"hoặc nguồn mirror khác."
            )

        report = {
            "book_url": catalog["book_url"],
            "title": catalog["title"],
            "total_chapters": catalog["total_chapters"],
            "cookie_count": len(cookies),
            "cookie_names": sorted(cookies),
            "probed": results,
            "readable_count": unlocked,
        }
        if args.output:
            out = Path(args.output)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            print(f"Report: {out}")
    finally:
        session.close()


if __name__ == "__main__":
    main()
