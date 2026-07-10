#!/usr/bin/env python3
"""Re-download specific chapters for stories already in DB (gaps + stub raw text)."""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.story_pipeline.crawl_royalroad_chapters import (  # noqa: E402
    fetch_chapter_text as fetch_royalroad_text,
    parse_catalog as crawl_royalroad_catalog,
    parse_chapter_number_from_title,
    safe_slug as royalroad_safe_slug,
)
from scripts.story_pipeline.crawl_stories_from_db import (  # noqa: E402
    chapter_path,
    enqueue_polish_for_args,
    upsert_downloaded_chapter,
    write_if_needed,
)
from scripts.story_pipeline.crawl_truyenfull_today_chapters import (  # noqa: E402
    fetch_chapter_text as fetch_truyenfull_today_text,
    parse_catalog as crawl_truyenfull_today_catalog,
)
from scripts.story_pipeline.crawl_utils import looks_blocked  # noqa: E402
from story_db.story_pipeline_db import repository as repo  # noqa: E402
from story_db.story_pipeline_db.db import connect  # noqa: E402

RR_BOILER = re.compile(
    r"originates from Royal Road|Ensure the author gets the support",
    re.I,
)

SOURCE_HANDLERS = {
    "truyenfull_today": {
        "catalog": crawl_truyenfull_today_catalog,
        "fetch": fetch_truyenfull_today_text,
        "raw_language": "vi",
        "text_root": "story_data/text",
    },
    "royalroad": {
        "catalog": crawl_royalroad_catalog,
        "fetch": fetch_royalroad_text,
        "raw_language": "en",
        "text_root": "story_data/raw_en",
    },
}


def _body_len(text: str | None) -> int:
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    if lines and re.match(r"(?i)^chapter\s+\d+", lines[0]):
        lines = lines[1:]
    return len("\n".join(lines))


def _is_stub_raw(text: str | None, *, median_len: int = 0) -> bool:
    bl = _body_len(text)
    if RR_BOILER.search(text or "") and bl < 600:
        return True
    if median_len >= 500 and bl < max(120, int(median_len * 0.08)):
        return True
    return False


def discover_targets(*, max_gaps: int = 30) -> dict[str, set[int]]:
    from statistics import median

    from story_db.story_pipeline_db.db import connect

    targets: dict[str, set[int]] = {}
    with connect() as conn:
        stories = conn.execute(
            """
            SELECT s.id::text AS id
            FROM stories s
            """
        ).fetchall()
        for story in stories:
            sid = story["id"]
            rows = conn.execute(
                """
                SELECT chapter_number, raw_text_content, is_downloaded
                FROM chapters
                WHERE story_id = %s::uuid
                ORDER BY chapter_number
                """,
                (sid,),
            ).fetchall()
            if not rows:
                continue
            nums = [int(r["chapter_number"]) for r in rows]
            gaps: list[int] = []
            for i in range(len(nums) - 1):
                if nums[i + 1] - nums[i] > 1:
                    for missing in range(nums[i] + 1, nums[i + 1]):
                        gaps.append(missing)
            if gaps and len(gaps) <= max_gaps:
                targets.setdefault(sid, set()).update(gaps)

            story_meta = conn.execute(
                "SELECT total_chapters FROM stories WHERE id = %s::uuid",
                (sid,),
            ).fetchone()
            total_chapters = int((story_meta or {}).get("total_chapters") or 0)
            if nums and total_chapters > nums[-1]:
                tail_missing = list(range(nums[-1] + 1, min(total_chapters, nums[-1] + max_gaps) + 1))
                if tail_missing and len(tail_missing) <= max_gaps:
                    targets.setdefault(sid, set()).update(tail_missing)

            for row in rows:
                raw = row["raw_text_content"] or ""
                if row.get("is_downloaded") and len(raw) < 80:
                    targets.setdefault(sid, set()).add(int(row["chapter_number"]))
                elif not row.get("is_downloaded") and int(row["chapter_number"]) > 0:
                    targets.setdefault(sid, set()).add(int(row["chapter_number"]))

            downloaded = [r for r in rows if r["raw_text_content"]]
            if len(downloaded) >= 20:
                lens = [_body_len(r["raw_text_content"]) for r in downloaded]
                med = int(median([x for x in lens if x > 0]) or 0)
                for row in downloaded:
                    if _is_stub_raw(row["raw_text_content"], median_len=med):
                        targets.setdefault(sid, set()).add(int(row["chapter_number"]))
    return targets


def _parse_chapter_list(raw: str) -> set[int]:
    out: set[int] = set()
    for part in raw.replace(" ", "").split(","):
        if not part:
            continue
        value = int(part)
        if value > 0:
            out.add(value)
    return out


def _chapter_lookup_maps(chapters: list[dict[str, Any]]) -> tuple[dict[int, dict], dict[int, dict]]:
    by_seq: dict[int, dict] = {}
    by_title_num: dict[int, dict] = {}
    for ch in chapters:
        seq = int(ch.get("number") or 0)
        if seq > 0:
            by_seq[seq] = ch
        title_num = parse_chapter_number_from_title(ch.get("title") or "", seq)
        if title_num > 0:
            by_title_num[title_num] = ch
    return by_seq, by_title_num


def _lookup_chapter(by_seq: dict[int, dict], by_title_num: dict[int, dict], number: int) -> dict | None:
    chapter = by_title_num.get(number)
    if chapter is not None:
        return chapter
    seq = by_seq.get(number)
    if seq is None:
        return None
    # RR table index != fiction chapter number when the catalog window starts mid-story.
    if parse_chapter_number_from_title(seq.get("title") or "", number) == number:
        return seq
    return None


def _lnpub_slug_candidates(story_row: dict[str, Any], catalog_slug: str) -> list[str]:
    metadata = story_row.get("metadata") or {}
    raw = [
        metadata.get("slug") or "",
        catalog_slug or "",
        royalroad_safe_slug(story_row.get("title") or ""),
    ]
    out: list[str] = []
    seen: set[str] = set()
    for slug in raw:
        slug = (slug or "").strip().strip("/")
        if slug and slug not in seen:
            seen.add(slug)
            out.append(slug)
    return out


def _fetch_lightnovelpub_chapter(
    slug_candidates: list[str],
    chapter_number: int,
    args: argparse.Namespace,
) -> tuple[str | None, dict[str, Any] | None, str]:
    from scripts.story_pipeline.crawl_lightnovelpub_chapters import (
        fetch_chapter_text as fetch_lnpub_text,
        parse_catalog as parse_lnpub_catalog,
    )

    errors: list[str] = []
    for slug in slug_candidates:
        alt_url = f"https://lightnovelpub.org/novel/{slug}/"
        try:
            catalog = parse_lnpub_catalog(
                alt_url,
                timeout=args.timeout,
                retries=2,
                retry_sleep=args.retry_sleep,
                max_catalog_pages=20,
            )
            chapter = next(
                (ch for ch in (catalog.get("chapters") or []) if int(ch.get("number") or 0) == chapter_number),
                None,
            )
            if chapter is None:
                errors.append(f"{slug}:not_in_catalog")
                continue
            content = fetch_lnpub_text(
                chapter.get("url") or "",
                timeout=args.timeout,
                retries=args.retries,
                retry_sleep=args.retry_sleep,
            )
            if content and len(content) >= args.min_text_chars:
                return content, chapter, alt_url
            errors.append(f"{slug}:empty")
        except Exception as exc:
            errors.append(f"{slug}:{exc}")
    return None, None, "; ".join(errors)


def _fetch_freewebnovel_chapter(
    slug_candidates: list[str],
    chapter_number: int,
    args: argparse.Namespace,
) -> tuple[str | None, dict[str, Any] | None, str]:
    from scripts.story_pipeline.crawl_story_alternate_sources import (
        fetch_text_for_source,
        parse_freewebnovel_catalog,
    )

    errors: list[str] = []
    fwn_args = argparse.Namespace(
        timeout=args.timeout,
        retries=min(2, args.retries),
        retry_sleep=args.retry_sleep,
        latest_chapter=chapter_number,
        from_chapter=1,
        to_chapter=chapter_number,
        max_chapters=0,
    )
    for slug in slug_candidates:
        alt_url = f"https://freewebnovel.com/novel/{slug}/"
        try:
            catalog = parse_freewebnovel_catalog(alt_url, fwn_args)
            chapter = next(
                (ch for ch in (catalog.get("chapters") or []) if int(ch.get("number") or 0) == chapter_number),
                None,
            )
            if chapter is None:
                errors.append(f"{slug}:not_in_catalog")
                continue
            content = fetch_text_for_source("freewebnovel", chapter.get("url") or "", fwn_args)
            if content and len(content) >= args.min_text_chars:
                return content, chapter, alt_url
            errors.append(f"{slug}:empty")
        except Exception as exc:
            errors.append(f"{slug}:{exc}")
    return None, None, "; ".join(errors)


def _fetch_alternate_chapter(
    slug_candidates: list[str],
    chapter_number: int,
    args: argparse.Namespace,
) -> tuple[str | None, dict[str, Any] | None, str, str]:
    content, chapter, err = _fetch_lightnovelpub_chapter(slug_candidates, chapter_number, args)
    if content and chapter:
        return content, chapter, "lightnovelpub", ""
    content, chapter, err2 = _fetch_freewebnovel_chapter(slug_candidates, chapter_number, args)
    if content and chapter:
        return content, chapter, "freewebnovel", ""
    return None, None, "", f"lnpub={err}; fwn={err2}"


def _save_chapter(
    *,
    story: dict[str, Any],
    source_code: str,
    slug: str,
    number: int,
    chapter: dict[str, Any],
    content: str,
    chapter_url: str,
    raw_language: str,
    text_root: Path,
    args: argparse.Namespace,
    via: str,
) -> int:
    title = chapter.get("title") or f"Chapter {number}"
    text = f"{title}\n\n{content}".strip() + "\n"
    raw_path = chapter_path(text_root, slug, number)
    write_if_needed(raw_path, text, overwrite=True)
    db_chapter = upsert_downloaded_chapter(
        story,
        source_chapter_id=str(chapter.get("source_chapter_id") or number),
        chapter_number=number,
        title=title,
        source_url=chapter_url,
        raw_language=raw_language,
        raw_path=raw_path,
        raw_text_content=text,
    )
    enqueue_polish_for_args(source_code, story, db_chapter, slug, raw_path, raw_language, args)
    print(f"[OK] {via} {slug} ch{number} ({len(content)} chars)", flush=True)
    return number


def _source_url_owner(story_id: str, source_url: str) -> int | None:
    if not source_url:
        return None
    with connect() as conn:
        row = conn.execute(
            """
            SELECT chapter_number
            FROM chapters
            WHERE story_id = %s::uuid AND source_url = %s
            LIMIT 1
            """,
            (story_id, source_url),
        ).fetchone()
    return int(row["chapter_number"]) if row else None


def _reclaim_source_url(story_id: str, source_url: str, target_number: int) -> None:
    owner = _source_url_owner(story_id, source_url)
    if owner is None or owner == target_number:
        return
    with connect() as conn:
        conn.execute(
            """
            UPDATE chapters
            SET source_url = %(placeholder)s, updated_at = now()
            WHERE story_id = %(story_id)s::uuid AND chapter_number = %(owner)s
            """,
            {
                "story_id": story_id,
                "owner": owner,
                "placeholder": f"orphan:{story_id}:{owner}",
            },
        )


def recrawl_story(
    story_row: dict[str, Any],
    chapter_numbers: set[int],
    args: argparse.Namespace,
) -> dict[str, Any]:
    source_code = story_row["source_code"]
    handler = SOURCE_HANDLERS.get(source_code)
    if handler is None:
        return {"ok": False, "error": f"unsupported source {source_code}"}

    catalog = handler["catalog"](
        story_row["source_url"],
        timeout=args.timeout,
        retries=args.retries,
        retry_sleep=args.retry_sleep,
    )
    slug = (story_row.get("metadata") or {}).get("slug") or catalog.get("slug") or royalroad_safe_slug(
        catalog.get("title") or story_row["title"]
    )
    story = repo.get_story_by_id(story_row["id"]) or story_row
    by_seq, by_title_num = _chapter_lookup_maps(catalog.get("chapters") or [])

    text_root = Path(handler["text_root"])
    raw_language = handler["raw_language"]
    fetch_fn = handler["fetch"]
    lnpub_slugs = _lnpub_slug_candidates(story_row, slug)

    ok: list[int] = []
    skipped: list[dict[str, Any]] = []
    for number in sorted(chapter_numbers):
        chapter = _lookup_chapter(by_seq, by_title_num, number)
        if not chapter:
            if getattr(args, "try_alternate", False) and source_code == "royalroad":
                alt_content, alt_chapter, alt_via, alt_err = _fetch_alternate_chapter(lnpub_slugs, number, args)
                if alt_content and alt_chapter:
                    ok.append(
                        _save_chapter(
                            story=story,
                            source_code=source_code,
                            slug=slug,
                            number=number,
                            chapter=alt_chapter,
                            content=alt_content,
                            chapter_url=alt_chapter.get("url") or "",
                            raw_language=raw_language,
                            text_root=text_root,
                            args=args,
                            via=alt_via,
                        )
                    )
                    time.sleep(args.chapter_delay)
                    continue
                skipped.append({"chapter": number, "reason": f"not_in_catalog; alternate={alt_err}"})
            else:
                skipped.append({"chapter": number, "reason": "not_in_catalog"})
            continue
        chapter_url = chapter.get("url") or ""
        owner = _source_url_owner(str(story["id"]), chapter_url)
        if owner is not None and owner != number:
            existing = repo.get_chapter_by_story_number(str(story["id"]), number)
            existing_raw = (existing or {}).get("raw_text_content") or ""
            existing_url = str((existing or {}).get("source_url") or "")
            has_usable_row = (
                existing is not None
                and len(existing_raw) >= args.min_text_chars
                and not existing_url.startswith("orphan:")
            )
            if has_usable_row:
                skipped.append(
                    {
                        "chapter": number,
                        "reason": f"source_url_already_on_ch{owner}",
                    }
                )
                continue
            _reclaim_source_url(str(story["id"]), chapter_url, number)
        content: str | None = None
        try:
            content = fetch_fn(
                chapter_url,
                timeout=args.timeout,
                retries=args.retries,
                retry_sleep=args.retry_sleep,
            )
        except Exception as exc:
            if getattr(args, "try_alternate", False) and source_code == "royalroad":
                alt_content, alt_chapter, alt_via, alt_err = _fetch_alternate_chapter(lnpub_slugs, number, args)
                if alt_content and alt_chapter:
                    ok.append(
                        _save_chapter(
                            story=story,
                            source_code=source_code,
                            slug=slug,
                            number=number,
                            chapter=alt_chapter,
                            content=alt_content,
                            chapter_url=alt_chapter.get("url") or "",
                            raw_language=raw_language,
                            text_root=text_root,
                            args=args,
                            via=alt_via,
                        )
                    )
                    time.sleep(args.chapter_delay)
                    continue
                skipped.append({"chapter": number, "reason": f"fetch_error: {exc}; alternate={alt_err}"})
            else:
                skipped.append({"chapter": number, "reason": f"fetch_error: {exc}"})
            continue

        if not content or len(content) < args.min_text_chars:
            skipped.append({"chapter": number, "reason": "empty"})
            continue
        if looks_blocked(content):
            if getattr(args, "try_alternate", False) and source_code == "royalroad":
                alt_content, alt_chapter, alt_via, alt_err = _fetch_alternate_chapter(lnpub_slugs, number, args)
                if alt_content and alt_chapter:
                    ok.append(
                        _save_chapter(
                            story=story,
                            source_code=source_code,
                            slug=slug,
                            number=number,
                            chapter=alt_chapter,
                            content=alt_content,
                            chapter_url=alt_chapter.get("url") or "",
                            raw_language=raw_language,
                            text_root=text_root,
                            args=args,
                            via=alt_via,
                        )
                    )
                    time.sleep(args.chapter_delay)
                    continue
                skipped.append({"chapter": number, "reason": f"blocked; alternate={alt_err}"})
            else:
                skipped.append({"chapter": number, "reason": "blocked"})
            upsert_downloaded_chapter(
                story,
                source_chapter_id=str(chapter.get("source_chapter_id") or number),
                chapter_number=number,
                title=chapter.get("title") or f"Chapter {number}",
                source_url=chapter_url,
                raw_language=raw_language,
                raw_path=None,
                raw_text_content=None,
                is_locked=True,
                lock_reason="locked_or_paywall",
            )
            continue

        ok.append(
            _save_chapter(
                story=story,
                source_code=source_code,
                slug=slug,
                number=number,
                chapter=chapter,
                content=content,
                chapter_url=chapter_url,
                raw_language=raw_language,
                text_root=text_root,
                args=args,
                via=source_code,
            )
        )
        time.sleep(args.chapter_delay)

    return {"ok": True, "fixed": ok, "skipped": skipped}


def main() -> None:
    parser = argparse.ArgumentParser(description="Re-crawl missing/stub chapters for stories in DB.")
    parser.add_argument("--story-id", action="append", default=[], help="Repeatable story UUID filter.")
    parser.add_argument("--chapters", default="", help="Comma list, e.g. 108,109,110")
    parser.add_argument("--from-chapter", type=int, default=0)
    parser.add_argument("--to-chapter", type=int, default=0)
    parser.add_argument("--auto-discover", action="store_true", help="Scan DB for gaps + stub chapters.")
    parser.add_argument("--max-gap-chapters", type=int, default=30)
    parser.add_argument("--sources", nargs="*", default=["truyenfull_today", "royalroad"])
    parser.add_argument("--timeout", type=int, default=30)
    parser.add_argument("--retries", type=int, default=5)
    parser.add_argument("--retry-sleep", type=float, default=2.0)
    parser.add_argument("--chapter-delay", type=float, default=1.5)
    parser.add_argument("--min-text-chars", type=int, default=80)
    parser.add_argument("--requeue-done", action="store_true", help="Enqueue polish even if chapter already polished.")
    parser.add_argument("--no-enqueue-polish", action="store_true")
    parser.add_argument("--vi-model", default="qwen3:14b")
    parser.add_argument("--translate-model", default="qwen3:14b")
    parser.add_argument("--post-translate", choices=("polish", "copy"), default="polish")
    parser.add_argument("--polish-max-attempts", type=int, default=3)
    parser.add_argument("--allow-wide-range", action="store_true", help="Allow >50 chapter range with --from-chapter/--to-chapter.")
    parser.add_argument("--try-alternate", action="store_true", help="On RR failure, try LightNovelPub by story slug.")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    if args.auto_discover:
        targets = discover_targets(max_gaps=args.max_gap_chapters)
    else:
        targets = {}
        if not args.story_id:
            parser.error("Provide --story-id or use --auto-discover")
        nums = _parse_chapter_list(args.chapters)
        if args.from_chapter and args.to_chapter:
            if args.to_chapter - args.from_chapter > 50 and not getattr(args, "allow_wide_range", False):
                parser.error(
                    f"Chapter range too wide ({args.to_chapter - args.from_chapter + 1}). "
                    "Use --chapters or --auto-discover, or pass --allow-wide-range."
                )
            nums.update(range(args.from_chapter, args.to_chapter + 1))
        if not nums:
            parser.error("Provide --chapters or --from-chapter/--to-chapter")
        for sid in args.story_id:
            targets[sid] = set(nums)

    summary: list[dict[str, Any]] = []
    for sid, chapter_numbers in sorted(targets.items(), key=lambda item: len(item[1])):
        try:
            story = repo.get_story_by_id(sid)
        except ValueError:
            summary.append({"story_id": sid, "ok": False, "error": "story_not_found"})
            continue
        if story["source_code"] not in args.sources:
            continue
        print(f"\n[STORY] {story['source_code']}: {story['title']} | {len(chapter_numbers)} chapters", flush=True)
        result = recrawl_story(story, chapter_numbers, args)
        result["story_id"] = sid
        result["title"] = story["title"]
        summary.append(result)

    payload = {"stories": len(summary), "results": summary}
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        fixed = sum(len(r.get("fixed") or []) for r in summary)
        skipped = sum(len(r.get("skipped") or []) for r in summary)
        print(f"\n[DONE] fixed={fixed} skipped={skipped} stories={len(summary)}")


if __name__ == "__main__":
    main()
