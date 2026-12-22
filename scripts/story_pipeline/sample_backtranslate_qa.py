#!/usr/bin/env python3
"""Phase E — sample back-translation QA (Scriveno-lite).

For 1/N polished chapters: take a short VI excerpt, ask Ollama for EN back-translate,
check locked entity / GPT-dict surfaces still "present" in the EN side (soft warn).

Env:
  BACKTRANSLATE_EVERY_N=0 (default off) — when >0, only chapters where
  chapter_number % N == 0 are checked.
  Never blocks bulk; logs [BACKTRANSLATE] only.

Usage:
  BACKTRANSLATE_EVERY_N=25 viterbox/venv/bin/python \\
    scripts/story_pipeline/sample_backtranslate_qa.py \\
    --story-id 1a1af87a-e85e-476f-87b7-1aeac2dadb1d --from-chapter 1 --to-chapter 40
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = Path(__file__).resolve().parent
for p in (str(ROOT), str(SCRIPT_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

STORY_ID = "1a1af87a-e85e-476f-87b7-1aeac2dadb1d"


def _every_n() -> int:
    try:
        return max(0, int(os.environ.get("BACKTRANSLATE_EVERY_N", "0") or "0"))
    except ValueError:
        return 0


def _excerpt(text: str, max_chars: int = 900) -> str:
    t = (text or "").strip()
    if len(t) <= max_chars:
        return t
    return t[:max_chars].rsplit(" ", 1)[0]


def backtranslate_excerpt(
    vi_text: str,
    *,
    ollama_url: str,
    model: str,
    timeout: int = 120,
) -> str:
    import requests

    url = ollama_url.rstrip("/") + "/api/chat"
    payload = {
        "model": model,
        "stream": False,
        "messages": [
            {
                "role": "system",
                "content": (
                    "Back-translate Vietnamese fiction to English. "
                    "Keep proper names and cultivation terms recognizable. "
                    "Output English only."
                ),
            },
            {"role": "user", "content": "/no_think\n\n" + vi_text},
        ],
        "options": {"temperature": 0.1, "num_ctx": 4096},
    }
    r = requests.post(url, json=payload, timeout=timeout)
    r.raise_for_status()
    return str(r.json().get("message", {}).get("content") or "").strip()


def check_entity_presence(en_text: str, surfaces: list[str]) -> list[str]:
    missing = []
    en_l = en_text.lower()
    for s in surfaces:
        if not s or len(s) < 3:
            continue
        # Accept if any ascii token from source aliases appears
        token = s.lower()
        if token not in en_l and s not in en_text:
            missing.append(s)
    return missing


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--story-id", default=STORY_ID)
    ap.add_argument("--from-chapter", type=int, default=1)
    ap.add_argument("--to-chapter", type=int, default=50)
    ap.add_argument("--genre", default="korean_cultivation")
    ap.add_argument("--ollama-url", default=os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434"))
    ap.add_argument("--model", default=os.environ.get("BACKTRANSLATE_MODEL", "qwen3:14b"))
    ap.add_argument("--force", action="store_true", help="Ignore EVERY_N and check all in range")
    args = ap.parse_args()

    n = _every_n()
    if n <= 0 and not args.force:
        print("[BACKTRANSLATE] skipped (BACKTRANSLATE_EVERY_N=0). Use --force or set N>0.")
        return 0

    from entity_placeholders import load_entities
    from story_db.story_pipeline_db.db import connect

    ents = load_entities(genre=args.genre, story_id=args.story_id)
    # Prefer EN source surfaces for presence check
    probe_surfaces: list[str] = []
    for e in ents[:20]:
        probe_surfaces.extend(e.source_surfaces[:2])
    probe_surfaces = list(dict.fromkeys(probe_surfaces))[:24]

    checked = 0
    drifts = 0
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT chapter_number, polished_text_content
            FROM chapters
            WHERE story_id = %s::uuid
              AND chapter_number BETWEEN %s AND %s
              AND is_polished = TRUE
              AND polished_text_content IS NOT NULL
            ORDER BY chapter_number
            """,
            (args.story_id, args.from_chapter, args.to_chapter),
        ).fetchall()

    for row in rows:
        ch = int(row["chapter_number"])
        if not args.force and n > 0 and (ch % n) != 0:
            continue
        vi = _excerpt(row["polished_text_content"] or "")
        if len(vi) < 200:
            continue
        try:
            en = backtranslate_excerpt(vi, ollama_url=args.ollama_url, model=args.model)
        except Exception as exc:  # noqa: BLE001
            print(f"[BACKTRANSLATE] ch{ch} error={exc}")
            continue
        missing = check_entity_presence(en, probe_surfaces) if probe_surfaces else []
        # Soft: only report when many probes missing relative to VI entities present
        checked += 1
        if missing and len(missing) >= max(3, len(probe_surfaces) // 3):
            drifts += 1
            print(f"[BACKTRANSLATE] ch{ch} drift={missing[:8]}")
        else:
            print(f"[BACKTRANSLATE] ch{ch} ok missing={len(missing)}")

    print(f"[SUMMARY] checked={checked} drift_chapters={drifts} every_n={n}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
