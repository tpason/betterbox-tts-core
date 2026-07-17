#!/usr/bin/env python3
"""Report BetterBox Regressor chapter index ↔ DocLN prose URL alignment."""
from __future__ import annotations

import argparse
import hashlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = Path(__file__).resolve().parent
for path in (ROOT, SCRIPT_DIR, ROOT / "story_db"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from compare_docln_regressor_style import (  # noqa: E402
    REGRESSOR_STORY_ID,
    fetch_docln_chapter,
    load_bb_chapter,
    load_docln_chapter_url_map,
)

_MARKERS = {
    1: ("workshop", "Đang yên đang lành"),
    3: ("Giám đốc Kim", "thảo dược"),
}


def _excerpt_hash(text: str, n: int = 400) -> str:
    body = (text or "").strip()
    if len(body) <= n:
        chunk = body
    else:
        chunk = body[len(body) // 4 : len(body) // 4 + n]
    return hashlib.sha256(chunk.encode("utf-8")).hexdigest()[:12]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--from-chapter", type=int, default=1)
    parser.add_argument("--to-chapter", type=int, default=20)
    parser.add_argument("--force-refresh", action="store_true")
    args = parser.parse_args()

    url_map = load_docln_chapter_url_map(force=args.force_refresh)
    ok = True
    print(f"{'BB':>4}  {'docln_url_tail':40}  markers  bb_pol  docln")
    for ch in range(args.from_chapter, args.to_chapter + 1):
        url = url_map.get(ch, "")
        tail = url.rsplit("/", 1)[-1][:40] if url else "MISSING"
        try:
            bb = load_bb_chapter(REGRESSOR_STORY_ID, ch)
            doc = fetch_docln_chapter(ch, url_map=url_map, sleep_s=0)
        except Exception as exc:
            print(f"{ch:4d}  {tail:40}  ERROR {exc}")
            ok = False
            continue
        pol_len = len(bb.get("polished") or "")
        doc_len = len(doc)
        markers = _MARKERS.get(ch, ())
        hit = all(m.lower() in doc.lower() for m in markers) if markers else True
        if markers and not hit:
            ok = False
        flag = "OK" if hit else "MISMATCH"
        print(f"{ch:4d}  {tail:40}  {flag:8}  {pol_len:6d}  {doc_len:6d}  h={_excerpt_hash(doc)}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
