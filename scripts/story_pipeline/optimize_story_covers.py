#!/usr/bin/env python3
"""Backfill progressive JPEG cover variants (thumb + card) from existing files.

Reads ``story_data/covers/*`` (skips ``*.thumb.jpg`` / ``*.card.jpg``).
Default dry-run. Pass ``--write`` to generate.

Examples::

  viterbox/venv/bin/python scripts/story_pipeline/optimize_story_covers.py --limit 5
  viterbox/venv/bin/python scripts/story_pipeline/optimize_story_covers.py --write --skip-existing
  viterbox/venv/bin/python scripts/story_pipeline/optimize_story_covers.py --write --publish
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from cover_variants import (  # noqa: E402
    is_variant_path,
    publish_variants_to,
    variant_paths,
    write_cover_variants,
)

CANONICAL_DIR = ROOT / "story_data" / "covers"
READER_PUBLIC_DIR = ROOT / "story_reader" / "public" / "covers"
SOURCE_GLOBS = ("*.png", "*.jpg", "*.jpeg", "*.webp")


def iter_sources(directory: Path) -> list[Path]:
    found: list[Path] = []
    for pattern in SOURCE_GLOBS:
        for path in directory.glob(pattern):
            if path.is_file() and not is_variant_path(path):
                found.append(path)
    return sorted(found, key=lambda p: p.name.lower())


def main() -> int:
    p = argparse.ArgumentParser(description="Generate thumb/card JPEG cover variants.")
    p.add_argument("--dir", type=Path, default=CANONICAL_DIR, help="Source covers directory")
    p.add_argument("--write", action="store_true", help="Write variant files (default dry-run)")
    p.add_argument(
        "--publish",
        action="store_true",
        help="Also copy variants into story_reader/public/covers/",
    )
    p.add_argument("--limit", type=int, default=0, help="Max files (0 = all)")
    p.add_argument("--skip-existing", action="store_true", help="Skip when both variants exist")
    args = p.parse_args()

    directory = args.dir
    if not directory.is_dir():
        print(f"[ERROR] missing directory: {directory}", file=sys.stderr)
        return 2

    sources = iter_sources(directory)
    if args.limit > 0:
        sources = sources[: args.limit]

    print(f"[COVERS] dir={directory} count={len(sources)} write={args.write} publish={args.publish}")
    ok = 0
    skipped = 0
    errors = 0
    bytes_in = 0
    bytes_out = 0

    for src in sources:
        try:
            vpaths = variant_paths(src)
            if args.skip_existing and all(path.is_file() for path in vpaths.values()):
                skipped += 1
                continue

            bytes_in += src.stat().st_size
            if not args.write:
                print(f"[DRY] {src.name} → {vpaths['thumb'].name}, {vpaths['card'].name}")
                ok += 1
                continue

            written = write_cover_variants(src, overwrite=True)
            for wp in written.values():
                bytes_out += wp.stat().st_size
            if args.publish:
                publish_variants_to(READER_PUBLIC_DIR, src, written)
            ok += 1
            if ok <= 5 or ok % 50 == 0:
                print(
                    f"[OK] {src.name} "
                    f"thumb={written['thumb'].stat().st_size}B "
                    f"card={written['card'].stat().st_size}B"
                )
        except Exception as exc:  # noqa: BLE001 — batch resilience
            errors += 1
            print(f"[ERR] {src.name}: {exc}", file=sys.stderr)

    print(
        f"[DONE] ok={ok} skipped={skipped} errors={errors} "
        f"in≈{bytes_in // 1024}KB out≈{bytes_out // 1024}KB"
    )
    return 1 if errors and not ok else 0


if __name__ == "__main__":
    raise SystemExit(main())
