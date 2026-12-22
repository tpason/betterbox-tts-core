#!/usr/bin/env python3
"""Publish story covers to Cloudflare R2 and point DB rows at /covers/<file>.

The object key is the filename the reader already requests. Bytes are a 320px
JPEG even when the name still ends in .png. Thumb/card siblings are not uploaded.

  viterbox/venv/bin/python scripts/story_pipeline/cover_r2.py --upload path.png
  viterbox/venv/bin/python scripts/story_pipeline/cover_r2.py --upload-dir story_data/covers
  find covers -type f -printf '%f\\n' | viterbox/venv/bin/python scripts/story_pipeline/cover_r2.py --sync-db-sql
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from cover_variants import is_variant_path, write_r2_jpeg  # noqa: E402

BUCKET = os.environ.get("COVER_R2_BUCKET", "linhquyen-covers")
UUID_RE = re.compile(
    r"^([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})-",
    re.I,
)


def cover_score(name: str) -> int:
    """Prefer the canonical file that was uploaded, not a thumb."""
    lower = name.lower()
    if ".thumb." in lower or lower.endswith(".thumb.jpg") or lower.endswith(".thumb.jpeg"):
        return 0
    if lower.endswith(".card.jpg") or lower.endswith(".card.jpeg"):
        return 10
    if lower.endswith(".png"):
        return 30
    if lower.endswith(".webp") or lower.endswith(".avif"):
        return 25
    if lower.endswith(".jpg") or lower.endswith(".jpeg"):
        return 20
    return 1


def choose_cover_key(names: list[str]) -> str | None:
    ranked = [name for name in names if cover_score(name) > 0]
    if not ranked:
        return None
    return max(ranked, key=lambda name: (cover_score(name), len(name), name.lower()))


def group_cover_urls(names: list[str]) -> list[tuple[str, str]]:
    grouped: dict[str, list[str]] = {}
    for name in names:
        match = UUID_RE.match(name.strip())
        if not match:
            continue
        grouped.setdefault(match.group(1).lower(), []).append(name.strip())
    rows: list[tuple[str, str]] = []
    for story_id, group in sorted(grouped.items()):
        key = choose_cover_key(group)
        if key:
            rows.append((story_id, f"/covers/{key}"))
    return rows


def sync_db_sql(names: list[str]) -> str:
    rows = group_cover_urls(names)
    if not rows:
        return "SELECT 0;\n"
    values = []
    for story_id, url in rows:
        safe_url = url.replace("'", "''")
        values.append(f"('{story_id}'::uuid, '{safe_url}')")
    body = ",\n".join(values)
    return f"""UPDATE stories AS s
SET cover_image_url = v.url
FROM (VALUES
{body}
) AS v(id, url)
WHERE s.id = v.id
  AND (
    s.cover_image_url IS NULL
    OR btrim(s.cover_image_url) = ''
    OR s.cover_image_url LIKE '/covers/%'
  )
  AND s.cover_image_url IS DISTINCT FROM v.url;
"""


def _wrangler(*args: str) -> None:
    cmd = ["npx", "--yes", "wrangler", *args]
    subprocess.run(cmd, check=True)


def upload_canonical(path: Path) -> str:
    """Resize ``path`` and put it on R2 under the same filename. Returns the key."""
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(path)
    if is_variant_path(path):
        raise ValueError(f"refusing to upload a variant as canonical: {path.name}")
    key = path.name
    with tempfile.TemporaryDirectory(prefix="cover-r2-") as tmp:
        dest = Path(tmp) / key
        write_r2_jpeg(path, dest)
        _wrangler(
            "r2",
            "object",
            "put",
            f"{BUCKET}/{key}",
            "--file",
            str(dest),
            "--remote",
            "--content-type",
            "image/jpeg",
            "--cache-control",
            "public, max-age=604800",
            "--force",
        )
    return key


def upload_dir(directory: Path) -> int:
    directory = Path(directory)
    files = sorted(
        p for p in directory.iterdir()
        if p.is_file() and not p.name.startswith(".") and not is_variant_path(p)
    )
    if not files:
        print(f"[R2] no canonical covers in {directory}")
        return 0
    manifest = []
    with tempfile.TemporaryDirectory(prefix="cover-r2-") as tmp:
        tmp_path = Path(tmp)
        for src in files:
            dest = tmp_path / src.name
            write_r2_jpeg(src, dest)
            manifest.append({"key": src.name, "file": str(dest)})
        manifest_path = tmp_path / "manifest.json"
        import json
        manifest_path.write_text(json.dumps(manifest))
        print(f"[R2] uploading {len(manifest)} covers to {BUCKET}")
        _wrangler(
            "r2",
            "bulk",
            "put",
            BUCKET,
            "--filename",
            str(manifest_path),
            "--remote",
            "--force",
            "--content-type",
            "image/jpeg",
            "--cache-control",
            "public, max-age=604800",
            "--concurrency",
            "8",
        )
    return len(files)


def main() -> int:
    parser = argparse.ArgumentParser(description="Publish covers to R2 or emit DB sync SQL.")
    parser.add_argument("--upload", type=Path, help="Upload one canonical cover")
    parser.add_argument("--upload-dir", type=Path, help="Upload every canonical cover in a directory")
    parser.add_argument("--sync-db-sql", action="store_true", help="Read filenames on stdin, print UPDATE SQL")
    args = parser.parse_args()
    if args.upload:
        key = upload_canonical(args.upload)
        print(f"[R2] {key}")
        return 0
    if args.upload_dir:
        upload_dir(args.upload_dir)
        return 0
    if args.sync_db_sql:
        names = [line.strip() for line in sys.stdin if line.strip()]
        sys.stdout.write(sync_db_sql(names))
        return 0
    parser.error("pass --upload, --upload-dir, or --sync-db-sql")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
