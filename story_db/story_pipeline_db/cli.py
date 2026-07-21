from __future__ import annotations

import argparse
import json
from pathlib import Path

from . import repository as repo


def import_qidian_survey(path: Path) -> None:
    data = json.loads(path.read_text(encoding="utf-8"))
    books = data.get("books") or []
    for book in books:
        story = repo.upsert_story(
            "qidian",
            {
                "source_story_id": book.get("book_id"),
                "title": book.get("catalog_title") or book.get("title"),
                "original_title": book.get("catalog_title") or book.get("title"),
                "author": book.get("author"),
                "category": book.get("category"),
                "status": book.get("status"),
                "language": "zh",
                "source_url": book["book_url"],
                "catalog_url": book.get("catalog_url"),
                "description": book.get("intro"),
                "rank_name": book.get("rank"),
                "rank_position": book.get("rank_position"),
                "total_chapters": book.get("total_chapters"),
                "free_chapters": book.get("free_chapters"),
                "locked_chapters": book.get("vip_chapters"),
                "is_completed": (book.get("status") or "").lower() in {"完结", "completed"},
            },
        )
        print(f"imported story: {story['title']}")


def import_qidian_catalog(path: Path) -> None:
    data = json.loads(path.read_text(encoding="utf-8"))
    story = repo.upsert_story(
        "qidian",
        {
            "source_story_id": data.get("book_id"),
            "title": data.get("title"),
            "original_title": data.get("title"),
            "author": data.get("author"),
            "language": "zh",
            "source_url": data.get("book_url"),
            "catalog_url": data.get("catalog_url"),
            "total_chapters": data.get("total_chapters"),
            "free_chapters": data.get("free_chapters"),
            "locked_chapters": data.get("vip_chapters"),
        },
    )

    for chapter in data.get("chapters") or []:
        repo.upsert_chapter(
            story["id"],
            {
                "source_chapter_id": str(chapter.get("position")),
                "chapter_number": chapter["position"],
                "title": chapter["title"],
                "source_url": chapter["url"],
                "volume": chapter.get("volume"),
                "is_locked": chapter.get("is_vip") or False,
                "lock_reason": "vip" if chapter.get("is_vip") else None,
                "raw_language": "zh",
            },
        )
    print(f"imported catalog: {story['title']} ({len(data.get('chapters') or [])} chapters)")


def import_qidian_download_report(path: Path) -> None:
    data = json.loads(path.read_text(encoding="utf-8"))
    manifest_path = Path(data["manifest"])
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    story = repo.upsert_story(
        "qidian",
        {
            "source_story_id": manifest.get("book_id"),
            "title": manifest.get("title"),
            "original_title": manifest.get("title"),
            "author": manifest.get("author"),
            "language": "zh",
            "source_url": manifest.get("book_url"),
            "catalog_url": manifest.get("catalog_url"),
            "total_chapters": manifest.get("total_chapters"),
            "free_chapters": manifest.get("free_chapters"),
            "locked_chapters": manifest.get("vip_chapters"),
        },
    )

    for item in data.get("saved") or []:
        repo.upsert_chapter(
            story["id"],
            {
                "source_chapter_id": str(item.get("position")),
                "chapter_number": item["position"],
                "title": item["title"],
                "source_url": item["url"],
                "is_locked": False,
                "raw_language": "zh",
                "raw_text_path": item.get("target_path"),
                "raw_text_content": Path(item["target_path"]).read_text(encoding="utf-8")
                if item.get("target_path") and Path(item["target_path"]).exists()
                else None,
                "is_downloaded": True,
            },
        )

    for item in data.get("skipped") or []:
        reason = item.get("reason") or ""
        is_locked = any(token in reason.lower() for token in ("vip", "lock", "login", "pay", "权限", "订阅", "付费"))
        repo.upsert_chapter(
            story["id"],
            {
                "source_chapter_id": str(item.get("position")),
                "chapter_number": item["position"],
                "title": item.get("title") or f"chapter{item['position']}",
                "source_url": item.get("url") or "",
                "is_locked": is_locked,
                "lock_reason": reason,
                "raw_language": "zh",
            },
        )
    print(f"imported download report: {story['title']}")


def print_rows(rows: list[dict]) -> None:
    print(json.dumps(rows, ensure_ascii=False, indent=2, default=str))


def main() -> None:
    parser = argparse.ArgumentParser(description="Story pipeline DB helper.")
    subparsers = parser.add_subparsers(dest="command", required=True)

    p = subparsers.add_parser("import-qidian-survey")
    p.add_argument("path")

    p = subparsers.add_parser("import-qidian-catalog")
    p.add_argument("path")

    p = subparsers.add_parser("import-qidian-download-report")
    p.add_argument("path")

    p = subparsers.add_parser("pending-locked")
    p.add_argument("--limit", type=int, default=50)

    p = subparsers.add_parser("audio-pending")
    p.add_argument("--limit", type=int, default=50)

    p = subparsers.add_parser("jobs")
    p.add_argument("--status", default="pending")
    p.add_argument("--limit", type=int, default=50)

    p = subparsers.add_parser("set-pending-translate-jobs-copy")
    p.add_argument("--story-id", default="")
    p.add_argument("--source", nargs="*", default=[])
    p.add_argument("--apply", action="store_true")

    p = subparsers.add_parser("story-claims")
    p.add_argument("--limit", type=int, default=100)

    p = subparsers.add_parser("clear-story-claims")
    p.add_argument("--worker-id", default="", help="Chỉ clear claim của worker này. Bỏ trống = clear tất cả claim.")

    p = subparsers.add_parser("categories")
    p.add_argument("--limit", type=int, default=100)

    p = subparsers.add_parser("stories")
    p.add_argument("--source", nargs="*", default=[])
    p.add_argument("--only-incomplete", action="store_true")
    p.add_argument("--min-catalog-check-hours", type=int, default=0)
    p.add_argument("--limit", type=int, default=50)

    p = subparsers.add_parser("find-stories")
    p.add_argument("--title", default="")
    p.add_argument("--source-url", default="")
    p.add_argument("--source", nargs="*", default=[])
    p.add_argument("--limit", type=int, default=20)

    p = subparsers.add_parser(
        "bilingual-ready",
        help="EN-source stories with polished VI + raw EN on the same chapter (bilingual reader).",
    )
    p.add_argument("--source", nargs="*", default=[], help="Filter source codes (default: all EN learning sources).")
    p.add_argument("--min-polished", type=int, default=1, help="Minimum polished chapters per story.")
    p.add_argument("--min-bilingual", type=int, default=1, help="Minimum chapters with both raw EN and polished VI.")
    p.add_argument("--limit", type=int, default=50)

    p = subparsers.add_parser(
        "db-maintenance",
        help="Phase 1 DB maintenance: report sizes/bloat, or VACUUM FULL reclaim. "
        "Pass flags through, e.g. db-maintenance --vacuum-full --writers-stopped --pg-dump-to PATH.",
    )
    p.add_argument("rest", nargs=argparse.REMAINDER)

    args = parser.parse_args()

    if args.command == "import-qidian-survey":
        import_qidian_survey(Path(args.path))
    elif args.command == "import-qidian-catalog":
        import_qidian_catalog(Path(args.path))
    elif args.command == "import-qidian-download-report":
        import_qidian_download_report(Path(args.path))
    elif args.command == "pending-locked":
        print_rows(repo.list_pending_locked(args.limit))
    elif args.command == "audio-pending":
        print_rows(repo.list_audio_pending(args.limit))
    elif args.command == "jobs":
        print_rows(repo.list_story_jobs(args.status, args.limit))
    elif args.command == "set-pending-translate-jobs-copy":
        count = repo.update_pending_translate_jobs_post_translate(
            story_id=args.story_id or None,
            source_codes=args.source or None,
            post_translate="copy",
            dry_run=not args.apply,
        )
        print(f"{'would_update' if not args.apply else 'updated'}={count}")
    elif args.command == "story-claims":
        print_rows(repo.list_story_claims(args.limit))
    elif args.command == "clear-story-claims":
        count = repo.clear_story_claims(worker_id=args.worker_id or None)
        print(f"cleared_story_claims={count}")
    elif args.command == "categories":
        print_rows(repo.list_categories(args.limit))
    elif args.command == "stories":
        print_rows(
            repo.list_active_stories(
                source_codes=args.source or None,
                only_incomplete=args.only_incomplete,
                min_catalog_check_hours=args.min_catalog_check_hours,
                limit=args.limit,
            )
        )
    elif args.command == "find-stories":
        print_rows(
            repo.find_stories(
                title_contains=args.title or None,
                source_url=args.source_url or None,
                source_codes=args.source or None,
                limit=args.limit,
            )
        )
    elif args.command == "bilingual-ready":
        print_rows(
            repo.list_bilingual_ready_stories(
                source_codes=args.source or None,
                min_polished=args.min_polished,
                min_bilingual_chapters=args.min_bilingual,
                limit=args.limit,
            )
        )
    elif args.command == "db-maintenance":
        import subprocess
        import sys

        script = Path(__file__).resolve().parents[2] / "scripts" / "story_pipeline" / "db_maintenance.py"
        raise SystemExit(subprocess.call([sys.executable, str(script), *args.rest]))


if __name__ == "__main__":
    main()
