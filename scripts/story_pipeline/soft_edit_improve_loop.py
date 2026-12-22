#!/usr/bin/env python3
"""Soft-edit pack improve loop: scan → propose → optional append → optional apply.

Taste catchup only (deterministic surfaces). Does not retranslate or full-polish.

Usage:
  # Propose only (default)
  viterbox/venv/bin/python scripts/story_pipeline/soft_edit_improve_loop.py \\
    --story-id <uuid> --from-chapter 20 --to-chapter 40

  # Append safe surfaces + apply deterministic fixes to DB
  ... --append-surfaces --apply-text --human-approved-overwrite
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = Path(__file__).resolve().parent
for path in (ROOT, SCRIPT_DIR, ROOT / "story_db"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from soft_edit_pass import count_stiff_hits  # noqa: E402
from soft_voice import (  # noqa: E402
    apply_post_polish_deterministic_fixes,
    load_soft_voice_pack,
)

REGRESSOR_ID = "1a1af87a-e85e-476f-87b7-1aeac2dadb1d"
_PACK_PATH = ROOT / "story_data" / "seed_glossaries" / "soft_voice_surfaces.json"

# "một cách" + 1–2 tokens; skip incomplete starters like "không" alone.
_MOT_CACH_RE = re.compile(
    r"(?i)\bmột cách\s+([\wÀ-ỹ]+(?:\s+[\wÀ-ỹ]+)?)",
)
_UNSAFE_FIRST = frozenset({"không", "chưa", "vẫn", "cũng", "rất", "quá"})
# Detector-only calques with a fixed soft replacement (when missing from pack).
_FIXED_CALQUES: dict[str, str] = {
    "phơi bày": "lộ ra",
    "các mày": "bọn mày",
    "hỗn loạn âm thanh": "tiếng ồn hỗn độn",
    "gò má lại": "nhíu mày",
    "nỗ lực che giấu": "cố che",
    "nỗ lực ép buộc": "cố",
    "xác định xem": "xem",
    "cảm thấy chút": "cảm thấy hơi",
    # Soldier literary dryness (2026-10-30)
    "điều này có nghĩa là": "nghĩa là",
    "tôi nghĩ rằng": "tôi nghĩ",
    "một cách rõ ràng": "rõ ràng",
    "một cách nhanh chóng": "nhanh chóng",
    "vào thời điểm đó": "lúc đó",
    "tại thời điểm này": "lúc này",
    "tiếp theo đó": "rồi",
}


def _norm(s: str) -> str:
    return (s or "").strip().casefold()


def existing_surface_froms(pack: dict[str, Any] | None = None) -> set[str]:
    pack = pack if pack is not None else load_soft_voice_pack()
    return {_norm(str(item.get("from") or "")) for item in (pack.get("surface_fixes") or []) if item.get("from")}


def propose_surface_for_phrase(phrase: str) -> dict[str, str] | None:
    """Return {from,to} if phrase is a safe auto-surface candidate."""
    raw = (phrase or "").strip()
    if not raw:
        return None
    key = _norm(raw)
    if key in _FIXED_CALQUES:
        return {"from": raw if raw[:1].islower() else raw, "to": _FIXED_CALQUES[key]}

    m = _MOT_CACH_RE.fullmatch(raw) or _MOT_CACH_RE.match(raw)
    if not m or _norm(m.group(0)) != key:
        # Accept bare capture body passed as "một cách X"
        m2 = re.match(r"(?i)^một cách\s+(.+)$", raw)
        if not m2:
            return None
        tail = m2.group(1).strip()
    else:
        tail = m.group(1).strip()
    if not tail:
        return None
    first = tail.split()[0].casefold()
    if first in _UNSAFE_FIRST and len(tail.split()) < 3:
        return None
    # Avoid tiny tails
    if len(tail) < 2:
        return None
    return {"from": f"một cách {tail}", "to": tail}


def scan_stiff_phrases(
    texts: list[str],
    *,
    existing: set[str] | None = None,
) -> tuple[Counter[str], dict[str, str]]:
    """Count stiff-ish phrases across texts. Returns (counts_by_norm, display_form)."""
    existing = existing if existing is not None else existing_surface_froms()
    counts: Counter[str] = Counter()
    display: dict[str, str] = {}
    for text in texts:
        body = text or ""
        for m in _MOT_CACH_RE.finditer(body):
            phrase = m.group(0).strip()
            key = _norm(phrase)
            if key in existing:
                continue
            counts[key] += 1
            display.setdefault(key, phrase)
        lower = body.casefold()
        for calque, _to in _FIXED_CALQUES.items():
            if calque in existing:
                continue
            n = lower.count(calque)
            if n:
                counts[calque] += n
                display.setdefault(calque, calque)
    return counts, display


def candidates_from_counts(
    counts: Counter[str],
    display: dict[str, str],
    *,
    min_count: int = 2,
    existing: set[str] | None = None,
) -> list[dict[str, Any]]:
    existing = existing if existing is not None else existing_surface_froms()
    out: list[dict[str, Any]] = []
    for key, hits in counts.most_common():
        if hits < min_count:
            continue
        if key in existing:
            continue
        proposed = propose_surface_for_phrase(display.get(key, key))
        if not proposed:
            continue
        if _norm(proposed["from"]) in existing:
            continue
        out.append({**proposed, "hits": hits})
    return out


def append_surfaces(
    candidates: list[dict[str, Any]],
    *,
    pack_path: Path | None = None,
) -> list[dict[str, str]]:
    """Append candidates to soft_voice_surfaces.json. Returns appended rows."""
    path = pack_path or _PACK_PATH
    pack = json.loads(path.read_text(encoding="utf-8"))
    fixes: list[dict[str, Any]] = list(pack.get("surface_fixes") or [])
    have = {_norm(str(x.get("from") or "")) for x in fixes}
    appended: list[dict[str, str]] = []
    for c in candidates:
        frm = str(c.get("from") or "").strip()
        to = str(c.get("to") or "").strip()
        if not frm or not to or _norm(frm) in have:
            continue
        row = {"from": frm, "to": to}
        fixes.append(row)
        have.add(_norm(frm))
        appended.append(row)
    if not appended:
        return []
    pack["surface_fixes"] = fixes
    try:
        pack["version"] = int(pack.get("version") or 0) + 1
    except (TypeError, ValueError):
        pack["version"] = 1
    pack["updated_at"] = datetime.now(timezone.utc).isoformat()
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(pack, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)
    load_soft_voice_pack.cache_clear()
    return appended


def apply_deterministic_to_chapters(
    story_id: str,
    chapter_rows: list[dict[str, Any]],
    *,
    genre: str,
    write: bool,
) -> dict[str, Any]:
    """Apply soft_voice deterministic fixes; optionally write polished_text_content."""
    from story_pipeline_db.db import connect

    written = 0
    scanned = 0
    skipped = 0
    details: list[dict[str, Any]] = []
    for row in chapter_rows:
        text = row.get("polished_text") or ""
        if not text.strip():
            continue
        before = count_stiff_hits(text)
        if before <= 0:
            continue
        scanned += 1
        fixed, corr = apply_post_polish_deterministic_fixes(
            text, genre=genre, story_id=story_id
        )
        after = count_stiff_hits(fixed)
        if after >= before or not corr:
            skipped += 1
            details.append(
                {
                    "chapter": row.get("chapter_number"),
                    "status": "skip",
                    "stiff": f"{before}->{after}",
                }
            )
            continue
        if write:
            with connect() as conn:
                conn.execute(
                    """
                    UPDATE chapters
                    SET polished_text_content = %s,
                        updated_at = now()
                    WHERE id = %s::uuid AND story_id = %s::uuid
                    """,
                    (fixed, row["chapter_id"], story_id),
                )
                conn.commit()
            written += 1
        details.append(
            {
                "chapter": row.get("chapter_number"),
                "status": "write" if write else "would_write",
                "stiff": f"{before}->{after}",
                "corrections": len(corr),
            }
        )
    return {
        "scanned_stiff": scanned,
        "written": written,
        "skipped": skipped,
        "details": details,
    }


def load_polished_rows(story_id: str, from_ch: int, to_ch: int) -> list[dict[str, Any]]:
    from story_pipeline_db.db import connect

    with connect() as conn:
        rows = conn.execute(
            """
            SELECT id AS chapter_id, chapter_number,
                   coalesce(polished_text_content, '') AS polished_text
            FROM chapters
            WHERE story_id = %s::uuid
              AND chapter_number BETWEEN %s AND %s
              AND is_polished = TRUE
              AND coalesce(polished_text_content, '') <> ''
            ORDER BY chapter_number
            """,
            (story_id, from_ch, to_ch),
        ).fetchall()
    return [dict(r) for r in rows]


def run_improve(
    *,
    story_id: str,
    from_chapter: int,
    to_chapter: int,
    min_count: int = 2,
    genre: str = "korean_cultivation",
    append_surfaces_flag: bool = False,
    apply_text: bool = False,
    pack_path: Path | None = None,
) -> dict[str, Any]:
    load_soft_voice_pack.cache_clear()
    rows = load_polished_rows(story_id, from_chapter, to_chapter)
    texts = [r["polished_text"] for r in rows]
    existing = existing_surface_froms()
    counts, display = scan_stiff_phrases(texts, existing=existing)
    cands = candidates_from_counts(
        counts, display, min_count=min_count, existing=existing
    )
    appended: list[dict[str, str]] = []
    if append_surfaces_flag and cands:
        appended = append_surfaces(cands, pack_path=pack_path)
        load_soft_voice_pack.cache_clear()
    apply_result: dict[str, Any] | None = None
    if apply_text or append_surfaces_flag:
        # Re-apply after pack growth even if apply_text alone.
        apply_result = apply_deterministic_to_chapters(
            story_id,
            rows,
            genre=genre,
            write=bool(apply_text),
        )
    report = {
        "story_id": story_id,
        "range": [from_chapter, to_chapter],
        "polished_chapters": len(rows),
        "phrase_counts": {
            display.get(k, k): n for k, n in counts.most_common(40)
        },
        "candidates": cands,
        "appended": appended,
        "append_surfaces": append_surfaces_flag,
        "apply_text": apply_text,
        "apply": apply_result,
        "at": datetime.now(timezone.utc).isoformat(),
    }
    return report


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--story-id", default=os.environ.get("STORY_ID", REGRESSOR_ID))
    p.add_argument("--from-chapter", type=int, required=True)
    p.add_argument("--to-chapter", type=int, required=True)
    p.add_argument("--min-count", type=int, default=int(os.environ.get("SOFT_EDIT_IMPROVE_MIN_COUNT", "2")))
    p.add_argument("--genre", default="korean_cultivation")
    p.add_argument(
        "--append-surfaces",
        action="store_true",
        help="Append safe candidates to soft_voice_surfaces.json",
    )
    p.add_argument(
        "--apply-text",
        action="store_true",
        help="Write deterministic soft-voice fixes to polished_text_content",
    )
    p.add_argument(
        "--human-approved-overwrite",
        action="store_true",
        help="Required with --apply-text (or set SOFT_EDIT_IMPROVE_APPLY_TEXT=1).",
    )
    p.add_argument("--json", action="store_true")
    args = p.parse_args(argv)

    if _env_bool("SOFT_EDIT_IMPROVE_APPEND_SURFACES"):
        args.append_surfaces = True
    if _env_bool("SOFT_EDIT_IMPROVE_APPLY_TEXT"):
        args.apply_text = True

    if args.apply_text and not args.human_approved_overwrite and not _env_bool(
        "SOFT_EDIT_IMPROVE_APPLY_TEXT", False
    ):
        print(
            "[refuse] --apply-text needs --human-approved-overwrite "
            "or SOFT_EDIT_IMPROVE_APPLY_TEXT=1",
            file=sys.stderr,
        )
        return 2

    report = run_improve(
        story_id=args.story_id,
        from_chapter=args.from_chapter,
        to_chapter=args.to_chapter,
        min_count=args.min_count,
        genre=args.genre,
        append_surfaces_flag=bool(args.append_surfaces),
        apply_text=bool(args.apply_text),
    )
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(
            f"[IMPROVE] ch{args.from_chapter}-{args.to_chapter} "
            f"polished={report['polished_chapters']} "
            f"candidates={len(report['candidates'])} "
            f"appended={len(report['appended'])}"
        )
        for c in report["candidates"][:20]:
            print(f"  + {c['from']!r} → {c['to']!r} (hits={c['hits']})")
        if report.get("apply"):
            a = report["apply"]
            print(
                f"[APPLY] scanned={a['scanned_stiff']} "
                f"written={a['written']} skipped={a['skipped']}"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
