#!/usr/bin/env python3
"""Bootstrap + crawl for 《我靠直播算命，成为满级修仙者！》.

Default source: Fanqie official (226 ch, zh) with font decrypt.
Fallback VN convert: TruyenUp / TruyenFull.win (110 ch only).
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from story_db.story_pipeline_db import repository as repo
from scripts.story_pipeline.crawl_fanqie_catalog import parse_catalog as crawl_fanqie_catalog


FANQIE_BOOK_URL = "https://fanqienovel.com/page/7021084072755596302"
FANQIE_BOOK_ID = "7021084072755596302"

VN_SOURCES = {
    "truyenup": {
        "name": "TruyenUp",
        "base_url": "https://truyenup.com",
        "story_url": "https://truyenup.com/ta-dua-vao-truc-tiep-doan-menh-tro-thanh-max-cap-nguoi-tu-tien/",
        "title": "Ta Dựa Vào Trực Tiếp Đoán Mệnh, Trở Thành Max Cấp Người Tu Tiên!",
        "author": "Cật Hỏa Oa Đại Chung",
    },
    "truyenfull_win": {
        "name": "TruyenFull Win",
        "base_url": "https://truyenfull.win",
        "story_url": "https://truyenfull.win/ta-dua-vao-truc-tiep-doan-menh-tro-thanh-max-cap-nguoi-tu-tien/",
        "title": "Ta Dựa Vào Trực Tiếp Đoán Mệnh, Trở Thành Max Cấp Người Tu Tiên!",
        "author": "Cật Hỏa Oa Đại Chung",
    },
}


def save_fanqie_catalog(output_root: Path, timeout: int, retries: int, retry_sleep: float) -> Path:
    catalog = crawl_fanqie_catalog(FANQIE_BOOK_URL, timeout, retries, retry_sleep)
    output_path = output_root / "fanqie" / "catalogs" / FANQIE_BOOK_ID / "chapters.json"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(catalog, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return output_path


def register_fanqie_story(catalog: dict) -> dict:
    repo.upsert_source("fanqie", "Fanqie", "https://fanqienovel.com")
    return repo.upsert_story(
        "fanqie",
        {
            "source_story_id": catalog.get("book_id") or FANQIE_BOOK_ID,
            "title": catalog.get("title") or "我靠直播算命，成为满级修仙者！",
            "original_title": "我靠直播算命，成为满级修仙者！",
            "author": catalog.get("author") or "吃火锅的大钟",
            "category": "都市",
            "status": catalog.get("status") or "已完结",
            "language": "zh",
            "source_url": catalog.get("book_url") or FANQIE_BOOK_URL,
            "catalog_url": catalog.get("book_url") or FANQIE_BOOK_URL,
            "description": catalog.get("description") or "",
            "cover_image_url": catalog.get("cover_image_url") or "",
            "total_chapters": catalog.get("total_chapters") or 226,
            "is_completed": True,
            "metadata": {
                "fanqie_book_id": FANQIE_BOOK_ID,
                "slug": catalog.get("slug"),
            },
        },
    )


def register_vn_story(source_code: str) -> dict:
    source = VN_SOURCES[source_code]
    repo.upsert_source(source_code, source["name"], source["base_url"])
    return repo.upsert_story(
        source_code,
        {
            "source_story_id": "ta-dua-vao-truc-tiep-doan-menh-tro-thanh-max-cap-nguoi-tu-tien",
            "title": source["title"],
            "author": source["author"],
            "category": "Đô Thị",
            "status": "Đang cập nhật",
            "language": "vi",
            "source_url": source["story_url"].rstrip("/"),
            "catalog_url": source["story_url"].rstrip("/"),
            "description": (
                "Trịnh Chuẩn truyền thừa Thần Toán môn, dựa vào trực tiếp đoán mệnh tiến hành tu tiên. "
                f"Fanqie gốc: {FANQIE_BOOK_URL}"
            ),
            "metadata": {
                "fanqie_book_id": FANQIE_BOOK_ID,
                "fanqie_book_url": FANQIE_BOOK_URL,
                "original_title_zh": "我靠直播算命，成为满级修仙者！",
                "original_author_zh": "吃火锅的大钟",
            },
        },
    )


def run_db_crawl(source_code: str, story_url: str, extra_args: list[str]) -> int:
    cmd = [
        str(ROOT / "viterbox/venv/bin/python"),
        str(ROOT / "scripts/story_pipeline/crawl_stories_from_db.py"),
        "--sources",
        source_code,
        "--story-url",
        story_url.rstrip("/"),
        *extra_args,
    ]
    print("[RUN]", " ".join(cmd))
    return subprocess.call(cmd, cwd=ROOT)


def main() -> None:
    parser = argparse.ArgumentParser(description="Bootstrap + crawl truyện Đoán Mệnh / Fanqie.")
    parser.add_argument(
        "--source",
        choices=["fanqie", *sorted(VN_SOURCES)],
        default="fanqie",
        help="fanqie = 226 ch zh (mặc định). truyenup/truyenfull_win = 110 ch vi.",
    )
    parser.add_argument("--catalog-only", action="store_true", help="Chỉ lưu Fanqie catalog, không crawl.")
    parser.add_argument("--skip-catalog", action="store_true", help="Bỏ qua bước lưu Fanqie catalog.")
    parser.add_argument("--register-only", action="store_true", help="Chỉ upsert story vào DB, không crawl.")
    parser.add_argument("--emit-polish-job", action="store_true", help="Enqueue polish job sau khi crawl.")
    parser.add_argument("--max-chapters", type=int, default=0)
    parser.add_argument("--overwrite", action="store_true")
    parser.add_argument("--catalog-output-root", default="story_data")
    parser.add_argument("--timeout", type=int, default=30)
    parser.add_argument("--retries", type=int, default=3)
    parser.add_argument("--retry-sleep", type=float, default=2.0)
    args = parser.parse_args()

    catalog = None
    if args.source == "fanqie" and not args.skip_catalog:
        catalog_path = save_fanqie_catalog(
            Path(args.catalog_output_root),
            args.timeout,
            args.retries,
            args.retry_sleep,
        )
        catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
        print(f"[OK] Fanqie catalog: {catalog['title']} | chapters={catalog['total_chapters']} | {catalog_path}")

    if args.catalog_only:
        return

    if args.source == "fanqie":
        if catalog is None:
            catalog = crawl_fanqie_catalog(FANQIE_BOOK_URL, args.timeout, args.retries, args.retry_sleep)
        story = register_fanqie_story(catalog)
        story_url = catalog.get("book_url") or FANQIE_BOOK_URL
    else:
        vn = VN_SOURCES[args.source]
        story = register_vn_story(args.source)
        story_url = vn["story_url"]

    print(f"[OK] DB story_id={story['id']} source={args.source} url={story_url}")

    if args.register_only:
        return

    extra_args: list[str] = []
    if args.emit_polish_job:
        extra_args.append("--emit-polish-job")
    if args.max_chapters:
        extra_args.extend(["--max-chapters", str(args.max_chapters)])
    if args.overwrite:
        extra_args.append("--overwrite")

    exit_code = run_db_crawl(args.source, story_url, extra_args)
    if exit_code != 0:
        raise SystemExit(exit_code)


if __name__ == "__main__":
    main()
