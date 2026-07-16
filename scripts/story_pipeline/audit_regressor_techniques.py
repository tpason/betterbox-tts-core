#!/usr/bin/env python3
"""EN↔VI technique-announcement audit for A Regressor's Tale.

Pairs martial-move lines in EN raw with expected Hán Việt canon, then flags
polished chapters where the canon is missing or known calques remain.

  PYTHONPATH=. viterbox/venv/bin/python scripts/story_pipeline/audit_regressor_techniques.py
  PYTHONPATH=. viterbox/venv/bin/python scripts/story_pipeline/audit_regressor_techniques.py \\
    --from-chapter 14 --to-chapter 40 --json
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = Path(__file__).resolve().parent
for p in (str(ROOT), str(SCRIPT_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

STORY_ID = "1a1af87a-e85e-476f-87b7-1aeac2dadb1d"
SEED = ROOT / "story_data" / "seed_glossaries" / "korean_cultivation.json"

# Fallback canon when seed row missing (prefer CJK from EN parens when present).
MOVE_FALLBACK: dict[str, str] = {
    "transcending peaks": "Việt Nhạc",
    "entering mountain": "Nhập Sơn",
    "flowing ridge": "Lưu Lăng",
    "bouldered cliff": "Khối Nham",
    "strange stone": "Kỳ Thạch",
    "deep mountain": "Thâm Sơn",
    "secluded valley": "U Cốc",
    "landscape painting": "Sơn Thủy Họa",
    "echoing valley": "Hưởng Cốc",
    "mountain echoes, valley responds": "Sơn Minh Cốc Ứng",
    "mountain echoes, valley respond": "Sơn Minh Cốc Ứng",
    "mountain tiger": "Sơn Hổ",
    "heavenly lake": "Thiên Hồ",
    "severing mountain": "Đoạn Sơn",
    "mountain wind": "Sơn Phong",
    "mountain scream": "Sơn Khiếu",
    "dragon's mound": "Long Khâu",
    "dragons mound": "Long Khâu",
    "dragon mound": "Long Khâu",
    "grand white": "Thái Bạch",
    "nine mountains, eight seas": "Cửu Sơn Bát Hải",
    "nine mountains eight seas": "Cửu Sơn Bát Hải",
    "cliff edge": "Nhai Phong",
    "mountain bird": "Sơn Tước",
    "mountain echo": "Sơn Hưởng",
    "mountain opening": "Sơn Khai",
    "mountain sound": "Sơn Âm",
    "mountain force": "Sơn Lực",
    "mountain spirit": "Sơn Linh",
    "mountain unfolding": "Sơn Triển",
    "mountain presence": "Sơn Thế",
    "middle mountain": "Trung Sơn",
    "endless mountains beyond mountains": "Sơn Ngoại Hữu Sơn",
    "seven lights emerging from the peak": "Thất Quang Xuất Phong",
    "forty-nine lights emerging peak": "Tứ Thập Cửu Quang Nhật Xuất Phong",

    "qi mountain, heart heaven": "Khí Sơn Tâm Thiên",
    "qi mountain heart heaven": "Khí Sơn Tâm Thiên",
}

ART_CANON = {
    "severing mountain swordsmanship": "Đoạn Sơn Kiếm Pháp",
    "severing vein saber method": "Đoạn Mạch Đao Pháp",
    "severing vein saber": "Đoạn Mạch Đao Pháp",
}

ORDINAL = {
    "first": 1,
    "second": 2,
    "third": 3,
    "fourth": 4,
    "fifth": 5,
    "sixth": 6,
    "seventh": 7,
    "eighth": 8,
    "ninth": 9,
    "tenth": 10,
    "eleventh": 11,
    "twelfth": 12,
    "thirteenth": 13,
    "fourteenth": 14,
    "fifteenth": 15,
    "sixteenth": 16,
    "seventeenth": 17,
    "eighteenth": 18,
    "nineteenth": 19,
    "twentieth": 20,
    "twenty-first": 21,
    "twenty-second": 22,
    "twenty-third": 23,
    "twenty-fourth": 24,
}

VI_ORD = {
    1: "thứ nhất",
    2: "thứ hai",
    3: "thứ ba",
    4: "thứ tư",
    5: "thứ năm",
    6: "thứ sáu",
    7: "thứ bảy",
    8: "thứ tám",
    9: "thứ chín",
    10: "thứ mười",
    11: "thứ mười một",
    12: "thứ mười hai",
    13: "thứ mười ba",
    14: "thứ mười bốn",
    15: "thứ mười lăm",
    16: "thứ mười sáu",
    17: "thứ mười bảy",
    18: "thứ mười tám",
    19: "thứ mười chín",
    20: "thứ hai mươi",
    21: "thứ hai mươi mốt",
    22: "thứ hai mươi hai",
    23: "thứ hai mươi ba",
    24: "thứ hai mươi tư",
}

# Announcement: Art, [Nth Move,] Name[(CJK)]
# Require comma after art name so prose ("…Swordsmanship seemed") is skipped.
_ANN_RX = re.compile(
    r"(?P<art>Severing Mountain Swordsmanship|Severing Vein Saber(?: Method)?)"
    r",\s*"
    r"(?:(?P<ord>"
    + "|".join(sorted(ORDINAL, key=len, reverse=True))
    + r"|\d+(?:st|nd|rd|th)?)\s+Move,\s*)?"
    r"(?P<name>[A-Z][A-Za-z][^.\n\"!]{0,50}?)"
    r"(?:\s*\((?P<cjk>[^)]+)\))?"
    r"(?=[.!\"]|\s*$)",
    re.I | re.M,
)

_BAD_VI = [
    (re.compile(r"Phương\s+Pháp\s+Dao\s+Mạch", re.I), "Phương Pháp Dao Mạch"),
    (re.compile(r"Công\s+Pháp\s+Dao\s+Mạch", re.I), "Công Pháp Dao Mạch"),
    (re.compile(r"Phá\s+Mạch\s+Kiếm\s+Pháp", re.I), "Phá Mạch Kiếm Pháp"),
    (re.compile(r"Núi\s+Rồng", re.I), "Núi Rồng"),
    (re.compile(r"Gió\s+Núi", re.I), "Gió Núi"),
    (re.compile(r"Động\s+\d+", re.I), "Động N"),
    (re.compile(r"Động\s+[Tt]ác", re.I), "Động Tác"),
    (re.compile(r"Động\s+thứ", re.I), "Động thứ"),
    (re.compile(r"Biến\s+Hóa\s+Núi\s+Rừng", re.I), "Biến Hóa Núi Rừng"),
    (re.compile(r"Vang\s+Sơn", re.I), "Vang Sơn"),
    (re.compile(r"Thuật\s+Phá\s+Sơn", re.I), "Thuật Phá Sơn"),
    (re.compile(r"Phương\s+Pháp\s+Dao\s+Mổ", re.I), "Phương Pháp Dao Mổ"),
    (re.compile(r"Chín\s+Núi\s+Tám\s+Biển", re.I), "Chín Núi Tám Biển"),
    (re.compile(r"Thuật\s+Đoạn\s+Sơn", re.I), "Thuật Đoạn Sơn"),
]


def _load_move_canon() -> dict[str, str]:
    out = dict(MOVE_FALLBACK)
    if not SEED.is_file():
        return out
    data = json.loads(SEED.read_text(encoding="utf-8"))
    entries = data if isinstance(data, list) else data.get("terms") or data.get("entries") or []
    if isinstance(data, dict) and not entries:
        for v in data.values():
            if isinstance(v, list) and v and isinstance(v[0], dict):
                entries = v
                break
    for e in entries:
        if not isinstance(e, dict):
            continue
        if (e.get("kind") or "") not in ("technique", "manual", ""):
            # still take technique-like source names
            pass
        canon = str(e.get("canonical_vi") or "").strip()
        if not canon:
            continue
        srcs = e.get("source_terms") or []
        if isinstance(srcs, str):
            srcs = [srcs]
        for s in srcs:
            key = re.sub(r"\s+", " ", str(s).strip().casefold())
            if not key or key.isascii() is False and len(key) < 2:
                continue
            # Prefer explicit EN names over CJK keys for lookup
            if re.search(r"[A-Za-z]", key):
                out.setdefault(key, canon)
    return out


def _norm_name(name: str) -> str:
    name = re.sub(r"\s*\([^)]*\)\s*", " ", name)
    name = re.sub(r"[!'\"]+$", "", name.strip())
    name = re.sub(r"\s+", " ", name).strip()
    return name.casefold()


def extract_announcements(raw: str, move_canon: dict[str, str] | None = None) -> list[dict]:
    move_canon = move_canon or {}
    found: list[dict] = []
    seen: set[tuple[str, str, int | None]] = set()
    skip_heads = {
        "so",
        "i",
        "again",
        "has",
        "in",
        "or",
        "and",
        "of",
        "while",
        "each",
        "a",
        "the",
        "had",
        "is",
        "was",
        "were",
        "kim",
        "method",
    }
    for m in _ANN_RX.finditer(raw or ""):
        art = re.sub(r"\s+", " ", m.group("art").strip())
        name = _norm_name(m.group("name"))
        if not name or len(name) < 3:
            continue
        if name.split()[0] in skip_heads:
            continue
        ord_raw = (m.group("ord") or "").strip().casefold()
        n = None
        if ord_raw:
            if ord_raw in ORDINAL:
                n = ORDINAL[ord_raw]
            else:
                digits = re.sub(r"[^0-9]", "", ord_raw)
                n = int(digits) if digits else None
        if n is None and name not in move_canon and name not in MOVE_FALLBACK:
            continue
        key = (art.casefold(), name, n)
        if key in seen:
            continue
        seen.add(key)
        found.append(
            {
                "art_en": art,
                "art_vi": ART_CANON.get(art.casefold(), ""),
                "move_en": name,
                "move_n": n,
                "cjk": (m.group("cjk") or "").strip(),
                "span": m.group(0)[:120],
            }
        )
    return found


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--story-id", default=STORY_ID)
    ap.add_argument("--from-chapter", type=int, default=1)
    ap.add_argument("--to-chapter", type=int, default=80)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--top", type=int, default=40)
    args = ap.parse_args()

    from story_db.story_pipeline_db.db import connect

    move_canon = _load_move_canon()
    missing_canon: dict[str, int] = defaultdict(int)
    miss_rows: list[dict] = []
    bad_rows: list[dict] = []
    ok = 0
    checked = 0

    with connect() as conn:
        rows = conn.execute(
            """
            SELECT chapter_number, raw_text_content, polished_text_content
            FROM chapters
            WHERE story_id = %s::uuid
              AND chapter_number BETWEEN %s AND %s
              AND coalesce(raw_text_content, '') <> ''
              AND is_polished = TRUE
              AND polished_text_content IS NOT NULL
            ORDER BY chapter_number
            """,
            (args.story_id, args.from_chapter, args.to_chapter),
        ).fetchall()

    for row in rows:
        ch = int(row["chapter_number"])
        raw = row["raw_text_content"] or ""
        pol = row["polished_text_content"] or ""
        anns = extract_announcements(raw, move_canon)
        for ann in anns:
            move_key = ann["move_en"]
            canon = move_canon.get(move_key, "")
            if not canon:
                missing_canon[move_key] += 1
                continue
            ann["move_vi"] = canon
            checked += 1
            art_ok = (not ann["art_vi"]) or (ann["art_vi"].casefold() in pol.casefold())
            move_ok = canon.casefold() in pol.casefold()
            if art_ok and move_ok:
                ok += 1
            else:
                miss_rows.append(
                    {
                        "chapter": ch,
                        "en": ann["span"],
                        "expect_art": ann["art_vi"],
                        "expect_move": canon,
                        "art_present": art_ok,
                        "move_present": move_ok,
                        "suggest": (
                            f"{ann['art_vi']}, Thức {VI_ORD.get(ann['move_n'], '')}: {canon}".strip(
                                ", "
                            )
                            if ann["move_n"]
                            else f"{ann['art_vi']}, {canon}".strip(", ")
                        ),
                    }
                )
        for rx, label in _BAD_VI:
            n = len(rx.findall(pol))
            if n:
                bad_rows.append({"chapter": ch, "label": label, "hits": n})

    # Aggregate bad labels
    bad_agg: dict[str, dict] = {}
    for b in bad_rows:
        slot = bad_agg.setdefault(b["label"], {"label": b["label"], "hits": 0, "chapters": []})
        slot["hits"] += b["hits"]
        slot["chapters"].append(b["chapter"])

    report = {
        "scanned_chapters": len(rows),
        "announcements_checked": checked,
        "announcements_ok": ok,
        "announcements_missing_vi": len(miss_rows),
        "moves_without_canon": dict(sorted(missing_canon.items(), key=lambda x: -x[1])[: args.top]),
        "missing_samples": miss_rows[: args.top],
        "bad_patterns": [
            {
                **v,
                "chapters": sorted(set(v["chapters"]))[:20],
                "chapter_count": len(set(v["chapters"])),
            }
            for v in sorted(bad_agg.values(), key=lambda x: -x["hits"])
        ],
    }

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0

    print(
        f"[TECH_AUDIT] ch{args.from_chapter}-{args.to_chapter} "
        f"checked={checked} ok={ok} missing_vi={len(miss_rows)}"
    )
    print("\n## Bad VI patterns still in polished text")
    for p in report["bad_patterns"]:
        chs = ",".join(str(c) for c in p["chapters"][:10])
        print(f"  {p['label']}: hits={p['hits']} ch=[{chs}]")
    print("\n## EN announcements missing expected Hán Việt (sample)")
    for m in report["missing_samples"][:15]:
        print(
            f"  ch{m['chapter']}: expect move={m['expect_move']!r} "
            f"art_ok={m['art_present']} move_ok={m['move_present']}"
        )
        print(f"    EN: {m['en']}")
        print(f"    → {m['suggest']}")
    if report["moves_without_canon"]:
        print("\n## EN move names with no canon yet (add to korean_cultivation.json)")
        for name, n in list(report["moves_without_canon"].items())[:20]:
            print(f"  {name!r} ×{n}")
    print(
        "\nNext: fill seed glossary for missing moves → soft_voice mop → "
        "ENTITY lock on art/move names → restart worker so pack reloads."
    )
    return 0 if not miss_rows and not report["bad_patterns"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
