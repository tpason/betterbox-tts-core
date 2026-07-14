"""Fanqie third-party mirror API — full chapter text without paywall/cookies.

Default base URL serves catalog + raw chapter HTML via item_id.
"""
from __future__ import annotations

import json
import os
import re
from typing import Any
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from scripts.story_pipeline.crawl_utils import clean_text, compact_text, make_session

DEFAULT_MIRROR_BASE = os.environ.get("FANQIE_MIRROR_API_BASE", "http://101.35.133.34:5000")


def _unwrap(payload: dict[str, Any]) -> Any:
    data = payload.get("data")
    if isinstance(data, dict) and "data" in data:
        return data["data"]
    return data


def mirror_get(path: str, *, params: dict[str, str] | None = None, timeout: int = 30) -> dict[str, Any]:
    session = make_session({"Accept": "application/json"})
    try:
        response = session.get(urljoin(DEFAULT_MIRROR_BASE.rstrip("/") + "/", path.lstrip("/")), params=params, timeout=timeout)
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict):
            raise ValueError(f"Fanqie mirror returned non-object JSON for {path}")
        if payload.get("code") not in (200, 0, None):
            raise ValueError(payload.get("message") or f"Fanqie mirror error for {path}")
        return payload
    finally:
        session.close()


def search_books(keyword: str, *, timeout: int = 30) -> list[dict[str, Any]]:
    payload = mirror_get("/api/search", params={"key": keyword}, timeout=timeout)
    data = _unwrap(payload)
    if isinstance(data, list):
        return [item for item in data if isinstance(item, dict)]
    if isinstance(data, dict):
        for field in ("book_list", "books", "list", "search_book_data_list"):
            items = data.get(field)
            if isinstance(items, list):
                return [item for item in items if isinstance(item, dict)]
    text = json.dumps(payload, ensure_ascii=False)
    books: list[dict[str, Any]] = []
    for book_id, book_name in zip(re.findall(r'"book_id"\s*:\s*"(\d+)"', text), re.findall(r'"book_name"\s*:\s*"([^"]+)"', text)):
        books.append({"book_id": book_id, "book_name": book_name})
    deduped: list[dict[str, Any]] = []
    seen: set[str] = set()
    for book in books:
        book_id = str(book.get("book_id") or "")
        if not book_id or book_id in seen:
            continue
        seen.add(book_id)
        deduped.append(book)
    return deduped


def fetch_book_detail(book_id: str, *, timeout: int = 30) -> dict[str, Any]:
    detail = _unwrap(mirror_get("/api/detail", params={"book_id": book_id}, timeout=timeout))
    return detail if isinstance(detail, dict) else {}


def fetch_directory(book_id: str, *, timeout: int = 30) -> list[dict[str, Any]]:
    data = _unwrap(mirror_get("/api/directory", params={"book_id": book_id}, timeout=timeout))
    if isinstance(data, dict):
        items = data.get("lists")
        if isinstance(items, list):
            return [item for item in items if isinstance(item, dict)]
    if isinstance(data, list):
        return [item for item in data if isinstance(item, dict)]
    return []


def extract_mirror_content(payload_data: Any) -> str:
    if isinstance(payload_data, dict):
        content = payload_data.get("content")
        if isinstance(content, str) and content.strip():
            return content
    if isinstance(payload_data, str) and payload_data.strip():
        return payload_data
    raise ValueError("Fanqie mirror chapter payload has no content")


def html_to_text(content_html: str) -> str:
    soup = BeautifulSoup(content_html, "html.parser")
    for removable in soup.select("script, style, noscript, iframe, img, header"):
        removable.decompose()
    text = clean_text(soup.get_text("\n", strip=True))
    if not text:
        raise ValueError("Fanqie mirror chapter content is empty after cleanup")
    return text


def fetch_chapter_text_mirror(item_id: str, *, timeout: int = 30) -> str:
    payload = mirror_get("/api/raw_full", params={"item_id": item_id}, timeout=timeout)
    return html_to_text(extract_mirror_content(_unwrap(payload)))


def probe_chapter_access(book_id: str, *, chapter_index: int = 10, min_chars: int = 500, timeout: int = 30) -> tuple[bool, int]:
    """Return (accessible, total_chapters). chapter_index is 0-based."""
    chapters = fetch_directory(book_id, timeout=timeout)
    if len(chapters) <= chapter_index:
        return False, len(chapters)
    try:
        text = fetch_chapter_text_mirror(str(chapters[chapter_index]["item_id"]), timeout=timeout)
    except Exception:
        return False, len(chapters)
    return len(text) >= min_chars, len(chapters)


def is_completed_status(status: Any) -> bool:
    text = compact_text(str(status or ""))
    if text in {"0", "已完结", "完结", "completed", "complete"}:
        return True
    return bool(re.search(r"完结|完本", text))


def book_page_url(book_id: str) -> str:
    return f"https://fanqienovel.com/page/{book_id}"
