#!/usr/bin/env python3
"""Crawl DocLN (https://docln.net/) story catalogs and chapter text.

DocLN shares the Hako content-protection scheme (`#chapter-c-protected[data-c]`).
Chapter URLs may live under `/truyen/`, `/ai-dich/` (AI/group translations),
or `/sang-tac/` (OLN).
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
    completed_from_status,
    clean_text,
    compact_text,
    decode_hako_protected_content,
    fetch_html as _fetch_html_base,
    looks_blocked,
    parse_chapter_number as _parse_chapter_number,
    safe_slug as _safe_slug,
)

# Skip illustration / fanart / staff-notice TOC noise when building chapter lists.
_SKIP_CHAPTER_TITLE = re.compile(
    r"(?:^|\b)(?:minh\s*họa|minh\s*hoạ|fanart|commission|emoji|sticker|banner|"
    r"characters?\s*\d*|tổng\s*hợp\s*nhân\s*vật)(?:\b|$)",
    flags=re.IGNORECASE,
)
# Standalone meta pages (title-only; used for flat TOC + mop heuristics).
_META_CHAPTER_TITLE = re.compile(
    r"(?:^|\b)(?:"
    r"thông\s*báo|notice|announcement|"
    r"quảng\s*bá|promo|teaser|"
    r"q\s*&\s*a|q&a|faq|hỏi\s*đáp|giải\s*đáp|thắc\s*mắc|"
    r"giới\s*thiệu\s*nhân\s*vật|chuyện\s*bên\s*lề\s*:\s*giới\s*thiệu|"
    r"characters?(?:\s*\d+)?|"
    r"minh\s*họa|minh\s*hoạ|fanart|banner|"
    # EPUB/PDF art dumps — not readable story chapters
    r"pdf\s*&\s*illustrations|illustrations?"
    r")(?:\b|$)",
    flags=re.IGNORECASE,
)
# Volume section titles that are appendices / art / glossary, not story arcs.
_META_VOLUME_TITLE = re.compile(
    r"(?:minh\s*họa|minh\s*hoạ|cảnh\s*giới|tổng\s*quan|thuật\s*ngữ|glossary|"
    r"nhân\s*vật|character|q\s*&\s*a|faq|hỏi\s*đáp|giải\s*đáp|thắc\s*mắc|"
    r"chú\s*thích|world\s*build|setting|đạo\s*lộ|kỹ\s*năng|banner|fanart|"
    r"illustration|spoiler\s*alert)",
    flags=re.IGNORECASE,
)
_NGOAI_VOLUME_TITLE = re.compile(
    r"(?:ngoại\s*truyện|ngoai\s*truyen|side\s*stor|afterword|lời\s*bạt)",
    flags=re.IGNORECASE,
)
_CHAPTER_HREF = re.compile(
    r"/(?:truyen|ai-dich|sang-tac)/[^/]+/c\d+",
    flags=re.IGNORECASE,
)
_CHAPTER_TITLE_HINT = re.compile(
    r"(?:chương|chuong|chapter|chap|\bc\d+|prologue|epilogue|mở đầu|kết|"
    r"ngoại\s*truyện|ngoai\s*truyen|phần\s+\d+|q\s*&\s*a|q&a)",
    flags=re.IGNORECASE,
)


@dataclass
class DocLNChapter:
    number: int
    title: str
    url: str
    source_chapter_id: str
    is_locked: bool = False
    volume: str = ""
    volume_kind: str = "story"  # meta | story | ngoai
    kind: str = "story"  # story | meta | ngoai | notice | promo
    lock_reason: str | None = None


def classify_volume_title(title: str) -> str:
    text = compact_text(title)
    if not text:
        return "story"
    if _META_VOLUME_TITLE.search(text):
        return "meta"
    if _NGOAI_VOLUME_TITLE.search(text):
        return "ngoai"
    return "story"


def classify_chapter_title(title: str, *, volume_kind: str = "story") -> str:
    text = compact_text(title)
    if volume_kind == "meta":
        return "meta"
    if volume_kind == "ngoai":
        return "ngoai"
    if not text:
        return "story"
    tl = text.casefold()
    if re.search(r"(?:^|\b)(?:thông\s*báo|notice|announcement)(?:\b|$)", tl):
        return "notice"
    if re.search(r"(?:^|\b)(?:quảng\s*bá|promo|teaser)(?:\b|$)", tl):
        return "promo"
    if _META_CHAPTER_TITLE.search(text):
        return "meta"
    if _NGOAI_VOLUME_TITLE.search(text):
        return "ngoai"
    return "story"


def is_readable_chapter(kind: str, *, include_ngoai: bool = True) -> bool:
    if kind == "story":
        return True
    if kind == "ngoai":
        return include_ngoai
    return False


def safe_slug(value: str) -> str:
    return _safe_slug(value, fallback="docln-story")


def story_slug(story_url: str, title: str = "") -> str:
    parts = [part for part in urlparse(story_url).path.split("/") if part]
    if parts:
        return safe_slug(parts[-1])
    return safe_slug(title)


def fetch_html(
    url: str,
    timeout: int = 30,
    retries: int = 3,
    retry_sleep: float = 2.0,
    *,
    session: "Session | None" = None,
) -> str:
    return _fetch_html_base(url, timeout, retries, retry_sleep, label="docln", session=session)


def parse_chapter_number(title: str, url: str, fallback: int) -> int:
    return _parse_chapter_number(title, url, fallback)


def parse_chapter_id(url: str, fallback: int) -> str:
    parts = [part for part in urlparse(url).path.split("/") if part]
    return parts[-1] if parts else str(fallback)


def looks_locked(text: str) -> bool:
    return looks_blocked(
        text,
        extra_patterns=(
            "mở khóa chương",
            "dùng linh thạch",
            "không đủ linh thạch",
            "chương VIP",
        ),
    )


def extract_tags(soup: BeautifulSoup) -> list[str]:
    tags: list[str] = []
    for selector in [
        ".series-gernes a",
        ".series-genres a",
        "a[href*='/the-loai/']",
        "a[href*='/the-loai']",
    ]:
        for node in soup.select(selector):
            text = compact_text(node.get_text(" ", strip=True))
            if text and text.casefold() not in {"danh sách", "thể loại"}:
                tags.append(text)
    return list(dict.fromkeys(tags))


def extract_description(soup: BeautifulSoup) -> str:
    for selector in [
        ".summary-content",
        ".series-summary .summary-content",
        ".series-summary",
        ".summary",
        ".description",
        ".scontent",
        "#series-summary",
    ]:
        node = soup.select_one(selector)
        if node:
            text = compact_text(node.get_text(" ", strip=True))
            if text and len(text) > 20:
                return text
    meta_desc = soup.select_one("meta[name='description'], meta[property='og:description']")
    return compact_text(meta_desc.get("content") if meta_desc else "")


def extract_status(soup: BeautifulSoup) -> str:
    for node in soup.select(".info-item, .series-information .info-item, li"):
        label = compact_text(node.get_text(" ", strip=True))
        if re.search(r"(?:tình trạng|trạng thái|status)\s*[:：]", label, flags=re.IGNORECASE):
            # Value often sits after the label text or in a child span/a.
            value_node = node.select_one("a, span, .info-value")
            if value_node:
                value = compact_text(value_node.get_text(" ", strip=True))
                if value and not re.search(r"(?:tình trạng|trạng thái|status)", value, flags=re.IGNORECASE):
                    return value
            match = re.search(
                r"(?:tình trạng|trạng thái|status)\s*[:：]?\s*(.+)$",
                label,
                flags=re.IGNORECASE,
            )
            if match:
                return compact_text(match.group(1))
    page_text = compact_text(soup.get_text(" ", strip=True))
    match = re.search(
        r"(?:Tình trạng|Trạng thái|Status)\s*[:：]?\s*(Đang tiến hành|Đã hoàn thành|Tạm ngưng|Hoàn thành)",
        page_text,
        flags=re.IGNORECASE,
    )
    return compact_text(match.group(1)) if match else ""


def extract_author(soup: BeautifulSoup) -> str:
    for selector in [
        ".series-owner_name",
        "a[href*='/tac-gia/']",
        "a[href*='/author/']",
        ".series-author a",
        ".author a",
        ".info-item a[href*='/thanh-vien/']",
    ]:
        node = soup.select_one(selector)
        if node:
            text = compact_text(node.get_text(" ", strip=True))
            if text:
                return text
    return ""


def _is_same_host(story_url: str, candidate_url: str) -> bool:
    story_host = urlparse(story_url).netloc.lower().removeprefix("www.")
    cand_host = urlparse(candidate_url).netloc.lower().removeprefix("www.")
    # Allow docln.net ↔ docln.sbs / hako.vn mirror hops for same series pages.
    if not story_host or not cand_host:
        return False
    if story_host == cand_host:
        return True
    related = ("docln.net", "docln.sbs", "hako.vn", "ln.hako.vn")
    return story_host in related and cand_host in related


def _anchor_to_chapter(
    anchor,
    *,
    story_url: str,
    seen: set[str],
    volume: str = "",
    volume_kind: str = "story",
) -> DocLNChapter | None:
    href = anchor.get("href") or ""
    url = urljoin(story_url, href).split("#", 1)[0].rstrip("/")
    parsed = urlparse(url)
    if not _is_same_host(story_url, url):
        return None
    if not _CHAPTER_HREF.search(parsed.path):
        return None
    text = compact_text(anchor.get("title") or anchor.get_text(" ", strip=True))
    if not text:
        return None
    if _SKIP_CHAPTER_TITLE.search(text):
        return None
    if url in seen:
        return None
    seen.add(url)
    kind = classify_chapter_title(text, volume_kind=volume_kind)
    li = anchor.find_parent("li")
    locked_hint = compact_text((li or anchor).get_text(" ", strip=True))
    locked = looks_locked(locked_hint)
    lock_reason = None
    if kind in {"meta", "notice", "promo"}:
        locked = True
        lock_reason = f"docln_{kind}"
    elif locked:
        lock_reason = "locked_or_premium"
    return DocLNChapter(
        number=0,
        title=text,
        url=url,
        source_chapter_id=parse_chapter_id(url, 0),
        is_locked=locked,
        volume=volume,
        volume_kind=volume_kind,
        kind=kind,
        lock_reason=lock_reason,
    )


def extract_volume_sections(soup: BeautifulSoup) -> list[tuple[str, str, list]]:
    """Return [(volume_id, volume_title, chapter_anchors), ...] from DocLN TOC."""
    headers = soup.select("header.sect-header[id^=volume_]")
    if not headers:
        return []
    sections: list[tuple[str, str, list]] = []
    for header in headers:
        vol_id = str(header.get("id") or "")
        title_node = header.select_one(".sect-title")
        title = compact_text(
            title_node.get_text(" ", strip=True) if title_node else header.get_text(" ", strip=True)
        )
        anchors: list = []
        for sib in header.find_next_siblings():
            if (
                getattr(sib, "name", None) == "header"
                and "sect-header" in (sib.get("class") or [])
                and str(sib.get("id") or "").startswith("volume_")
            ):
                break
            if hasattr(sib, "select"):
                anchors.extend(
                    sib.select(
                        "ul.list-chapters a[href], .list-chapters a[href], .chapter-name a[href]"
                    )
                )
        sections.append((vol_id, title, anchors))
    return sections


def extract_chapters(
    soup: BeautifulSoup,
    story_url: str,
    *,
    include_ngoai: bool = True,
    include_meta: bool = False,
) -> list[DocLNChapter]:
    """Extract DocLN TOC chapters.

    Prefer volume-aware parse (`header.sect-header#volume_*`). Meta volumes
    (Minh họa / Cảnh giới / glossary / FAQ…) are excluded from the readable
    list by default so chapter_number aligns with story reading order.
    """
    chapters: list[DocLNChapter] = []
    seen: set[str] = set()
    meta_skipped = 0

    sections = extract_volume_sections(soup)
    if sections:
        for _vol_id, volume_title, anchors in sections:
            volume_kind = classify_volume_title(volume_title)
            for anchor in anchors:
                chapter = _anchor_to_chapter(
                    anchor,
                    story_url=story_url,
                    seen=seen,
                    volume=volume_title,
                    volume_kind=volume_kind,
                )
                if chapter is None:
                    continue
                if not include_meta and not is_readable_chapter(
                    chapter.kind, include_ngoai=include_ngoai
                ):
                    meta_skipped += 1
                    continue
                if not include_ngoai and chapter.kind == "ngoai":
                    meta_skipped += 1
                    continue
                chapters.append(chapter)
    else:
        toc_anchors = soup.select(
            "ul.list-chapters a[href], .list-chapters a[href], .chapter-name a[href]"
        )
        from_toc = bool(toc_anchors)
        anchors = toc_anchors or soup.select("a[href]")
        for anchor in anchors:
            if not from_toc:
                text = compact_text(anchor.get("title") or anchor.get_text(" ", strip=True))
                href = anchor.get("href") or ""
                if not _CHAPTER_TITLE_HINT.search(f"{text} {href}"):
                    continue
            chapter = _anchor_to_chapter(
                anchor,
                story_url=story_url,
                seen=seen,
                volume="",
                volume_kind="story",
            )
            if chapter is None:
                continue
            if not include_meta and not is_readable_chapter(
                chapter.kind, include_ngoai=include_ngoai
            ):
                meta_skipped += 1
                continue
            chapters.append(chapter)

    for index, chapter in enumerate(chapters, start=1):
        chapter.number = index
        if not chapter.source_chapter_id or chapter.source_chapter_id == "0":
            chapter.source_chapter_id = parse_chapter_id(chapter.url, index)

    if meta_skipped:
        print(
            f"[docln] skipped {meta_skipped} meta/notice TOC entries; readable={len(chapters)}",
            flush=True,
        )
    return chapters


def parse_catalog(
    story_url: str,
    timeout: int = 30,
    retries: int = 3,
    retry_sleep: float = 2.0,
    *,
    session: "Session | None" = None,
) -> dict:
    html = fetch_html(story_url, timeout, retries, retry_sleep, session=session)
    soup = BeautifulSoup(html, "html.parser")
    title_node = soup.select_one("span.series-name, h1.series-name, h1, .series-title")
    title = compact_text(title_node.get_text(" ", strip=True)) if title_node else story_slug(story_url)
    author = extract_author(soup)
    cover_node = soup.select_one(
        "meta[property='og:image'], .series-cover img, .content-image img, .cover img"
    )
    cover_image_url = ""
    if cover_node:
        cover_image_url = cover_node.get("content") or cover_node.get("data-src") or cover_node.get("src") or ""
        cover_image_url = urljoin(story_url, cover_image_url) if cover_image_url else ""
    chapters = extract_chapters(soup, story_url)
    return {
        "source": "docln",
        "source_story_id": story_slug(story_url, title),
        "story_url": story_url.rstrip("/"),
        "slug": story_slug(story_url, title),
        "title": title,
        "author": author,
        "description": extract_description(soup),
        "status": extract_status(soup),
        "tags": extract_tags(soup),
        "cover_image_url": cover_image_url,
        "total_chapters": len(chapters),
        "chapters": [asdict(chapter) for chapter in chapters],
    }


def extract_chapter_text(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    for removable in soup.select("script, style, noscript, iframe, nav, header, footer, form, .ads, .advertisement, .note-reg"):
        removable.decompose()

    title_node = soup.select_one("h2.title-item, h4.title-item, h1, .chapter-title, .title")
    title = compact_text(title_node.get_text(" ", strip=True)) if title_node else ""

    protected = soup.select_one("#chapter-c-protected[data-c]")
    if protected is None:
        content_node = soup.select_one("#chapter-content")
        if content_node is not None:
            protected = content_node.select_one("[data-c]")

    if protected is not None:
        text = decode_hako_protected_content(protected)
        if looks_locked(text) or len(text) < 80:
            # Paywalled chapters often still emit a tiny protected stub.
            page_hint = compact_text(soup.get_text(" ", strip=True))
            if looks_locked(page_hint) or len(text) < 80:
                raise PermissionError("DocLN chapter is locked or requires login.")
        if title and not text.startswith(title):
            return f"{title}\n\n{text}".strip()
        return text

    content_node = (
        soup.select_one("#chapter-content")
        or soup.select_one(".chapter-content")
        or soup.select_one(".rd-article")
        or soup.select_one("#rd-content")
        or soup.select_one("article")
    )
    if content_node is None:
        raise ValueError("Cannot find DocLN chapter content.")
    # Strip remaining encrypted stub / footer notes before get_text fallback.
    for node in content_node.select("#chapter-c-protected, [data-c], .note-reg"):
        node.decompose()
    text = clean_text(content_node.get_text("\n", strip=True))
    if looks_locked(text):
        raise PermissionError("DocLN chapter is locked or requires login.")
    if len(text) < 80:
        raise PermissionError("DocLN chapter content is empty or locked.")
    if title and not text.startswith(title):
        return f"{title}\n\n{text}".strip()
    return text


def fetch_chapter_text(url: str, timeout: int = 30, retries: int = 3, retry_sleep: float = 2.0) -> str:
    return extract_chapter_text(fetch_html(url, timeout, retries, retry_sleep))


_STORY_CHAPTER_TITLE = re.compile(
    r"(?:^|\b)(?:chương|chuong|chapter|chap|tự\s*\(|tự\b|prologue|ngoại\s*truyện|ngoai\s*truyen)(?:\b|$)",
    flags=re.IGNORECASE,
)
_NGOAI_TITLE = re.compile(r"(?:^|\b)(?:ngoại\s*truyện|ngoai\s*truyen)\b", flags=re.IGNORECASE)


def verify_chapter_samples(
    catalog: dict,
    *,
    sample_count: int = 5,
    min_chars: int = 200,
    timeout: int = 30,
    retries: int = 3,
    retry_sleep: float = 2.0,
) -> list[dict]:
    """Fetch scattered story-chapter samples (incl. ngoại truyện). Skip image-only TOC stubs."""
    chapters = [c for c in (catalog.get("chapters") or []) if not c.get("is_locked")]
    if not chapters:
        raise RuntimeError("No unlockable chapters to verify.")

    storyish = [c for c in chapters if _STORY_CHAPTER_TITLE.search(str(c.get("title") or ""))]
    pool = storyish or chapters
    n = len(pool)
    candidates: list[dict] = []
    # Always try ngoại truyện first when present (user reader asked for side stories).
    for ch in chapters:
        if _NGOAI_TITLE.search(str(ch.get("title") or "")):
            candidates.append(ch)
            break
    for frac in (0.05, 0.25, 0.5, 0.75, 0.93):
        candidates.append(pool[min(n - 1, max(0, int(n * frac)))])

    ordered: list[dict] = []
    seen_urls: set[str] = set()
    for ch in candidates:
        url = str(ch.get("url") or "")
        if not url or url in seen_urls:
            continue
        seen_urls.add(url)
        ordered.append(ch)

    results: list[dict] = []
    errors: list[str] = []
    for chapter in ordered:
        if len(results) >= max(sample_count, 1):
            break
        try:
            text = fetch_chapter_text(
                chapter["url"],
                timeout=timeout,
                retries=retries,
                retry_sleep=retry_sleep,
            )
        except Exception as exc:
            errors.append(f"#{chapter.get('number')} {chapter.get('title')}: {exc}")
            time.sleep(retry_sleep)
            continue
        if len(text) < min_chars:
            errors.append(
                f"#{chapter.get('number')} {chapter.get('title')}: only {len(text)} chars"
            )
            continue
        row = {
            "number": chapter.get("number"),
            "title": chapter.get("title"),
            "url": chapter.get("url"),
            "chars": len(text),
            "preview": text[:180].replace("\n", " "),
        }
        results.append(row)
        print(
            f"[VERIFY OK] #{row['number']} chars={row['chars']} | {row['title']}",
            flush=True,
        )
        print(f"  {row['preview']}", flush=True)
        time.sleep(retry_sleep)

    if len(results) < min(3, max(sample_count, 1)):
        raise RuntimeError(
            "Verify failed: not enough readable samples. "
            f"ok={len(results)} errors={errors[:5]}"
        )
    has_ngoai_toc = any(_NGOAI_TITLE.search(str(c.get("title") or "")) for c in chapters)
    ngoai_ok = any(_NGOAI_TITLE.search(str(r.get("title") or "")) for r in results)
    if has_ngoai_toc and not ngoai_ok:
        raise RuntimeError(
            "Verify failed: ngoại truyện is in TOC but sample fetch failed. "
            f"errors={errors[:5]}"
        )
    return results


def import_catalog_to_db(
    catalog: dict,
    *,
    title: str | None = None,
    skip_dedup: bool = True,
    chapter_delay: float = 1.2,
    max_chapters: int = 0,
    start_chapter: int = 1,
    min_chars: int = 80,
    timeout: int = 30,
    retries: int = 3,
    retry_sleep: float = 2.0,
) -> dict:
    """Upsert story + download all chapter texts into DB (DB-only, no polish enqueue)."""
    from story_db.story_pipeline_db import repository as repo

    story_title = (title or catalog.get("title") or catalog.get("slug") or "docln-story").strip()
    slug = catalog.get("slug") or story_slug(catalog.get("story_url") or "", story_title)
    repo.upsert_source("docln", "DocLN", "https://docln.net")
    story = repo.upsert_story(
        "docln",
        {
            "source_story_id": catalog.get("source_story_id") or slug,
            "title": story_title,
            "original_title": story_title,
            "display_title": story_title,
            "author": catalog.get("author") or None,
            "category": ", ".join(catalog.get("tags") or []) or None,
            "status": catalog.get("status") or None,
            "language": "vi",
            "source_url": catalog.get("story_url"),
            "catalog_url": catalog.get("story_url"),
            "description": catalog.get("description") or None,
            "cover_image_url": catalog.get("cover_image_url") or None,
            "total_chapters": catalog.get("total_chapters") or len(catalog.get("chapters") or []),
            "locked_chapters": sum(1 for c in (catalog.get("chapters") or []) if c.get("is_locked")),
            "is_completed": completed_from_status(catalog.get("status")),
            "skip_dedup": skip_dedup,
            "metadata": {
                "slug": slug,
                "source": "docln",
                "tags": catalog.get("tags") or [],
                "accept_duplicate": True,
                "docln_path": urlparse(catalog.get("story_url") or "").path,
            },
        },
    )
    print(
        f"[DB] story id={story.get('id')} new={story.get('is_new_insert')} "
        f"title={story_title!r}",
        flush=True,
    )

    chapters = list(catalog.get("chapters") or [])
    start_chapter = max(1, int(start_chapter or 1))
    if start_chapter > 1:
        chapters = [c for c in chapters if int(c.get("number") or 0) >= start_chapter]
    if max_chapters:
        chapters = chapters[:max_chapters]

    ok = failed = locked = skipped = 0
    for index, chapter in enumerate(chapters, start=1):
        number = int(chapter.get("number") or (start_chapter + index - 1))
        title_text = str(chapter.get("title") or f"Chương {number}")
        chapter_url = str(chapter.get("url") or "")
        source_chapter_id = str(chapter.get("source_chapter_id") or number)

        if chapter.get("is_locked"):
            repo.upsert_chapter(
                story["id"],
                {
                    "source_chapter_id": source_chapter_id,
                    "chapter_number": number,
                    "title": title_text,
                    "source_url": chapter_url,
                    "volume": chapter.get("volume") or None,
                    "is_locked": True,
                    "lock_reason": "toc_locked",
                    "raw_language": "vi",
                    "is_downloaded": False,
                },
            )
            locked += 1
            continue

        # Resume: keep existing non-empty raw text.
        existing = repo.get_chapter_by_story_number(story["id"], number)
        if existing and existing.get("is_downloaded") and (existing.get("raw_text_content") or "").strip():
            skipped += 1
            if index % 50 == 0 or index == len(chapters):
                print(
                    f"[PROGRESS] {index}/{len(chapters)} ok={ok} skip={skipped} "
                    f"locked={locked} fail={failed}",
                    flush=True,
                )
            continue

        try:
            content = fetch_chapter_text(
                chapter_url,
                timeout=timeout,
                retries=retries,
                retry_sleep=retry_sleep,
            )
            if len(content) < min_chars:
                raise ValueError(f"short content ({len(content)} chars)")
            text = content
            if title_text and not text.startswith(title_text):
                text = f"{title_text}\n\n{content}".strip()
            repo.upsert_chapter(
                story["id"],
                {
                    "source_chapter_id": source_chapter_id,
                    "chapter_number": number,
                    "title": title_text,
                    "source_url": chapter_url,
                    "volume": chapter.get("volume") or None,
                    "raw_language": "vi",
                    "raw_text_content": text,
                    "is_downloaded": True,
                    "is_locked": False,
                },
            )
            ok += 1
        except PermissionError as exc:
            repo.upsert_chapter(
                story["id"],
                {
                    "source_chapter_id": source_chapter_id,
                    "chapter_number": number,
                    "title": title_text,
                    "source_url": chapter_url,
                    "volume": chapter.get("volume") or None,
                    "raw_language": "vi",
                    "is_locked": True,
                    "lock_reason": str(exc)[:200],
                    "is_downloaded": False,
                },
            )
            locked += 1
            print(f"[LOCKED] #{number} {title_text}: {exc}", flush=True)
        except Exception as exc:
            failed += 1
            print(f"[FAIL] #{number} {title_text}: {exc}", flush=True)

        if index % 25 == 0 or index == len(chapters):
            print(
                f"[PROGRESS] {index}/{len(chapters)} ok={ok} skip={skipped} "
                f"locked={locked} fail={failed}",
                flush=True,
            )
        time.sleep(chapter_delay)

    summary = {
        "story_id": str(story.get("id")),
        "title": story_title,
        "ok": ok,
        "skipped": skipped,
        "locked": locked,
        "failed": failed,
        "total": len(chapters),
    }
    print(f"[DONE] {summary}", flush=True)
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Crawl DocLN story catalog / import to DB.")
    parser.add_argument("story_url")
    parser.add_argument("--output", default="")
    parser.add_argument("--timeout", type=int, default=30)
    parser.add_argument("--retries", type=int, default=3)
    parser.add_argument("--retry-sleep", type=float, default=2.0)
    parser.add_argument("--title", default="", help="Override story title for DB import.")
    parser.add_argument(
        "--fetch-first-chapter",
        action="store_true",
        help="Also fetch+print first unlocked chapter text length (smoke test).",
    )
    parser.add_argument(
        "--verify-samples",
        type=int,
        default=0,
        help="Fetch N scattered samples (incl. ngoại truyện if present) before optional DB import.",
    )
    parser.add_argument(
        "--import-db",
        action="store_true",
        help="After verify (if requested), download all chapters into PostgreSQL.",
    )
    parser.add_argument(
        "--skip-dedup",
        action="store_true",
        default=True,
        help="Allow duplicate vs other-language copies (default on for --import-db).",
    )
    parser.add_argument("--no-skip-dedup", action="store_true", help="Disable skip_dedup.")
    parser.add_argument("--chapter-delay", type=float, default=1.2)
    parser.add_argument("--max-chapters", type=int, default=0)
    parser.add_argument(
        "--start-chapter",
        type=int,
        default=1,
        help="Resume import from this TOC chapter_number (1-based DOM order).",
    )
    parser.add_argument("--min-chars", type=int, default=80)
    parser.add_argument(
        "--allow-import-without-verify",
        action="store_true",
        help="Allow --import-db after a prior successful verify (resume).",
    )
    args = parser.parse_args()

    catalog = parse_catalog(args.story_url, args.timeout, args.retries, args.retry_sleep)
    if args.title:
        catalog["title"] = args.title.strip()
    output_path = Path(args.output) if args.output else Path("story_data/catalogs/docln") / catalog["slug"] / "chapters.json"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(catalog, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    chapters = catalog.get("chapters") or []
    ngoai = sum(1 for c in chapters if _NGOAI_TITLE.search(str(c.get("title") or "")))
    print(f"Đã lưu catalog: {output_path}")
    print(
        f"Story: {catalog['title']} | chapters={len(chapters)} | ngoai_truyen_titles={ngoai}",
        flush=True,
    )

    if args.fetch_first_chapter and not args.verify_samples:
        args.verify_samples = 1

    if args.verify_samples:
        verify_chapter_samples(
            catalog,
            sample_count=args.verify_samples,
            min_chars=max(args.min_chars, 200),
            timeout=args.timeout,
            retries=args.retries,
            retry_sleep=args.retry_sleep,
        )
        print("[VERIFY] all samples passed", flush=True)

    if args.import_db:
        if not args.verify_samples and not args.allow_import_without_verify:
            raise SystemExit(
                "Refusing --import-db without --verify-samples N "
                "(or --allow-import-without-verify after a prior verify)."
            )
        import_catalog_to_db(
            catalog,
            title=args.title or catalog.get("title"),
            skip_dedup=not args.no_skip_dedup,
            chapter_delay=args.chapter_delay,
            max_chapters=args.max_chapters,
            start_chapter=args.start_chapter,
            min_chars=args.min_chars,
            timeout=args.timeout,
            retries=args.retries,
            retry_sleep=args.retry_sleep,
        )


if __name__ == "__main__":
    main()
