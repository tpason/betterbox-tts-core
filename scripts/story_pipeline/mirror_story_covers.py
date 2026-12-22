#!/usr/bin/env python3
"""Download external story cover URLs into story_data/covers/ and rewrite DB paths.

Default is dry-run. Pass --write to save files and update stories.cover_image_url
to site-relative /covers/{story_id}-{slug}.{ext} (same convention as ComfyUI covers).
"""
from __future__ import annotations

import argparse
import mimetypes
import re
import sys
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import requests
from psycopg.types.json import Jsonb

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from story_db.story_pipeline_db.db import connect

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from cover_variants import write_cover_variants  # noqa: E402
from cover_r2 import upload_canonical  # noqa: E402

CANONICAL_DIR = ROOT / "story_data" / "covers"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
}

REFERER_BY_HOST = {
    "www.royalroadcdn.com": "https://www.royalroad.com/",
    "royalroadcdn.com": "https://www.royalroad.com/",
    "static.truyenfull.live": "https://truyenfull.live/",
    "truyenfull.live": "https://truyenfull.live/",
    "img.truyenmoi.cloud": "https://truyenmoi.cloud/",
    "i2.hako.vip": "https://ln.hako.vn/",
    "lh3.googleusercontent.com": "https://www.google.com/",
}

EXT_FROM_CT = {
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "image/avif": ".avif",
}


def slugify_piece(value: str) -> str:
    text = (value or "").strip().lower()
    text = re.sub(r"[^a-z0-9]+", "-", text)
    return text.strip("-")[:80] or "story"


def cover_basename(story_id: str, source_story_id: str | None, title: str | None) -> str:
    piece = slugify_piece(source_story_id or "") or slugify_piece(title or "story")
    return f"{story_id}-{piece}"


def normalize_source_url(url: str) -> str:
    raw = (url or "").strip()
    if raw.startswith("//"):
        return "https:" + raw
    return raw


def is_external_cover(url: str | None) -> bool:
    u = (url or "").strip()
    if not u or u.startswith("/covers/"):
        return False
    if u.startswith("//"):
        return True
    parsed = urlparse(u)
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def sniff_ext(content_type: str | None, url: str, body: bytes) -> str:
    ct = (content_type or "").split(";")[0].strip().lower()
    if ct in EXT_FROM_CT:
        return EXT_FROM_CT[ct]
    path = urlparse(url).path.lower()
    for ext in (".jpg", ".jpeg", ".png", ".webp", ".gif", ".avif"):
        if path.endswith(ext):
            return ".jpg" if ext == ".jpeg" else ext
    guess, _ = mimetypes.guess_type(path)
    if guess in EXT_FROM_CT:
        return EXT_FROM_CT[guess]
    if body[:3] == b"\xff\xd8\xff":
        return ".jpg"
    if body[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    if body[:4] == b"RIFF" and body[8:12] == b"WEBP":
        return ".webp"
    if body[:6] in (b"GIF87a", b"GIF89a"):
        return ".gif"
    return ".jpg"


def looks_like_image(content_type: str | None, body: bytes) -> bool:
    ct = (content_type or "").split(";")[0].strip().lower()
    if ct.startswith("image/"):
        return True
    if body[:3] == b"\xff\xd8\xff":
        return True
    if body[:8] == b"\x89PNG\r\n\x1a\n":
        return True
    if body[:4] == b"RIFF" and body[8:12] == b"WEBP":
        return True
    if body[:6] in (b"GIF87a", b"GIF89a"):
        return True
    return False


def list_stories(limit: int, hosts: list[str]) -> list[dict[str, Any]]:
    host_clause = ""
    params: list[Any] = []
    if hosts:
        # Match host substring in URL (covers protocol-relative too).
        parts = []
        for host in hosts:
            parts.append("s.cover_image_url ILIKE %s")
            params.append(f"%{host}%")
        host_clause = " AND (" + " OR ".join(parts) + ")"
    params.append(limit)
    with connect() as conn:
        rows = conn.execute(
            f"""
            SELECT
                s.id::text AS id,
                s.source_story_id,
                s.title,
                s.display_title,
                s.cover_image_url,
                s.metadata
            FROM stories s
            WHERE s.is_active = TRUE
              AND s.cover_image_url IS NOT NULL
              AND btrim(s.cover_image_url) <> ''
              AND s.cover_image_url NOT LIKE '/covers/%%'
              AND (
                    s.cover_image_url ~* '^https?://'
                 OR s.cover_image_url LIKE '//%%'
              )
              {host_clause}
            ORDER BY s.updated_at DESC NULLS LAST, s.created_at DESC
            LIMIT %s
            """,
            params,
        ).fetchall()
    return [dict(row) for row in rows]


def update_db(story_id: str, cover_url: str, source_url: str) -> bool:
    meta = {
        "cover_mirrored_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "cover_mirror_source_url": source_url,
        "cover_source": "mirrored",
    }
    with connect() as conn:
        row = conn.execute(
            """
            UPDATE stories
            SET cover_image_url = %s,
                metadata = COALESCE(metadata, '{}'::jsonb) || %s::jsonb,
                updated_at = now()
            WHERE id = %s
            RETURNING id
            """,
            (cover_url, Jsonb(meta), story_id),
        ).fetchone()
    return row is not None


def download(url: str, timeout: int) -> tuple[bytes, str | None]:
    headers = dict(HEADERS)
    host = urlparse(url).netloc.lower()
    referer = REFERER_BY_HOST.get(host)
    if referer:
        headers["Referer"] = referer
    resp = requests.get(url, headers=headers, timeout=timeout, stream=True)
    resp.raise_for_status()
    # Cap ~8 MiB — covers should be small.
    chunks: list[bytes] = []
    total = 0
    for chunk in resp.iter_content(64 * 1024):
        if not chunk:
            continue
        total += len(chunk)
        if total > 8 * 1024 * 1024:
            raise ValueError("image larger than 8 MiB")
        chunks.append(chunk)
    body = b"".join(chunks)
    if not body:
        raise ValueError("empty body")
    if not looks_like_image(resp.headers.get("Content-Type"), body):
        raise ValueError(f"not an image (ct={resp.headers.get('Content-Type')!r})")
    return body, resp.headers.get("Content-Type")


def process_one(
    story: dict[str, Any],
    *,
    write: bool,
    overwrite: bool,
    timeout: int,
) -> str:
    name = story.get("display_title") or story.get("title") or story["id"]
    raw_url = (story.get("cover_image_url") or "").strip()
    source_url = normalize_source_url(raw_url)
    meta = story.get("metadata") if isinstance(story.get("metadata"), dict) else {}

    if meta.get("cover_source") == "comfyui" and not overwrite:
        return f"SKIP comfyui | {name}"

    if not is_external_cover(raw_url):
        return f"SKIP not-external | {name} | {raw_url[:80]}"

    base = cover_basename(story["id"], story.get("source_story_id"), story.get("title"))

    if not write:
        return f"DRY {name} | {source_url[:100]} -> /covers/{base}.?"

    body, content_type = download(source_url, timeout)
    ext = sniff_ext(content_type, source_url, body)
    dest = CANONICAL_DIR / f"{base}{ext}"
    if dest.exists() and not overwrite:
        # File present but DB may still point remote — still rewrite URL.
        cover_url = f"/covers/{base}{ext}"
        upload_canonical(dest)
        update_db(story["id"], cover_url, source_url)
        return f"LINK existing | {name} | {cover_url}"

    CANONICAL_DIR.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    tmp.write_bytes(body)
    tmp.replace(dest)
    try:
        variants = write_cover_variants(dest)
        print(
            f"[VARIANTS] {base} thumb={variants['thumb'].stat().st_size}B "
            f"card={variants['card'].stat().st_size}B"
        )
    except Exception as exc:  # noqa: BLE001
        print(f"[WARN] variants failed for {dest.name}: {exc}", file=sys.stderr)
    upload_canonical(dest)
    print(f"[R2] {dest.name}")
    cover_url = f"/covers/{base}{ext}"
    update_db(story["id"], cover_url, source_url)
    return f"OK {name} | {cover_url} ({len(body)} bytes)"


def main() -> None:
    parser = argparse.ArgumentParser(description="Mirror external story covers into story_data/covers/")
    parser.add_argument("--limit", type=int, default=500, help="Max stories to process")
    parser.add_argument("--timeout", type=int, default=25)
    parser.add_argument("--delay", type=float, default=0.25, help="Sleep between downloads")
    parser.add_argument("--hosts", nargs="*", default=[], help="Optional host filters, e.g. royalroadcdn googleusercontent")
    parser.add_argument("--write", action="store_true", help="Download files and update DB (default dry-run)")
    parser.add_argument("--overwrite", action="store_true", help="Overwrite existing local files / comfy covers")
    args = parser.parse_args()

    stories = list_stories(args.limit, args.hosts)
    if not stories:
        print("No external covers to mirror.", flush=True)
        return

    print(
        f"candidates={len(stories)} write={args.write} overwrite={args.overwrite} "
        f"hosts={','.join(args.hosts) if args.hosts else 'all'} out={CANONICAL_DIR}",
        flush=True,
    )
    ok = skip = fail = 0
    for i, story in enumerate(stories, start=1):
        try:
            msg = process_one(story, write=args.write, overwrite=args.overwrite, timeout=args.timeout)
            print(f"[{i}/{len(stories)}] {msg}", flush=True)
            if msg.startswith("OK") or msg.startswith("LINK"):
                ok += 1
            elif msg.startswith("SKIP") or msg.startswith("DRY"):
                skip += 1
            else:
                ok += 1
        except Exception as exc:
            fail += 1
            title = story.get("display_title") or story.get("title") or story["id"]
            print(f"[{i}/{len(stories)}] FAIL {title} | {type(exc).__name__}: {exc}", flush=True)
        if args.write and args.delay > 0:
            time.sleep(args.delay)

    print(f"Done. ok={ok} skipped_or_dry={skip} failed={fail} dry_run={not args.write}", flush=True)
    if fail:
        sys.exit(1)


if __name__ == "__main__":
    main()
