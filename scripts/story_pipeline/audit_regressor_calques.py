#!/usr/bin/env python3
"""Batch-scan Regressor polished text for stiff EN calques + poisoned glossary.

Read-only by default. Report: pattern × chapter hit counts + glossary red flags.

  PYTHONPATH=. viterbox/venv/bin/python scripts/story_pipeline/audit_regressor_calques.py
  PYTHONPATH=. viterbox/venv/bin/python scripts/story_pipeline/audit_regressor_calques.py --json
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
GLOSSARY = (
    ROOT
    / "story_data/story_memory"
    / f"{STORY_ID}-a-regressors-tale-of-cultivation"
    / "glossary.json"
)

# (id, pattern, suggested, severity) — severity: bad | prefer
CALQUES: list[tuple[str, str, str, str]] = [
    ("luyen_hach", r"luyện\s+hạch|đạo\s+nhân\s+luyện\s+hạch", "Kim Đan / tu sĩ Kim Đan", "bad"),
    ("hinh_thanh_hon_cot", r"Hình\s+Thành\s+Hồn\s+Cốt|hình\s+thành\s+hồn\s+cốt", "Kim Đan / Kết Đan", "bad"),
    ("hach_hanh", r"Hạch\s+Hành", "Kim Đan", "bad"),
    ("nang_luong_kiem", r"năng\s+lượng\s+kiếm", "kiếm khí", "bad"),
    ("the_gioi_toi_cao", r"[Tt]hế\s+[Gg]iới\s+[Tt]ối\s+[Cc]ao", "Thượng Giới", "bad"),
    ("y_thuc_khong_gian", r"ý\s+thức\s+không\s+gian", "thần thức không gian / không gian cảm ứng", "bad"),
    ("dang_cap_nhat_cap_thap", r"đẳng\s+cấp\s+nhất\s+cấp\s+thấp", "nhất phẩm hạ / sơ nhập nhất phẩm", "bad"),
    ("dang_cap_nhat_pham", r"đẳng\s+cấp\s+nhất\s+phẩm", "nhất phẩm", "prefer"),
    ("dang_cap_nhat", r"đẳng\s+cấp\s+nhất(?!\s+phẩm)", "nhất phẩm", "prefer"),
    ("manh_nhat_duoi_troi", r"mạnh\s+nhất\s+dưới\s+trời", "thiên hạ đệ nhất nhân", "prefer"),
    ("thien_chien_si", r"Thiên\s+Chiến\s+Sĩ", "Thiên Võ Giả / giữ EN title nếu đúng lore", "prefer"),
    ("nang_luong_linh", r"năng\s+lượng\s+(?:linh|tinh\s+thần|tu\s+luyện)", "linh khí / chân khí", "bad"),
    ("the_gioi_kiem", r"[Tt]hế\s+[Gg]iới\s+(?:của\s+)?[Kk]iếm", "kiếm cảnh / cảnh giới kiếm", "prefer"),
    ("cap_thap_tu_si", r"tu\s+sĩ\s+cấp\s+thấp", "tu sĩ tầng thấp / luyện khí sơ", "prefer"),
    ("vo_lam_yanguo", r"Võ\s+Lâm\s+Yanguo", "Võ Lâm nước Yan", "prefer"),
    ("tra_ve", r"trở\s+về\s+lại\s+quá\s+khứ|trọng\s+sinh", "Hồi Quy (golden)", "bad"),
]


def _load_glossary_entries() -> list[dict]:
    if not GLOSSARY.is_file():
        return []
    data = json.loads(GLOSSARY.read_text(encoding="utf-8"))
    if isinstance(data, list):
        return data
    for key in ("terms", "entries", "glossary"):
        if isinstance(data.get(key), list):
            return data[key]
    return []


_POISON_RX = re.compile(
    r"Hình\s+Thành|Hồn\s+Cốt|Hạch\s+Hành|luyện\s+hạch|năng\s+lượng\s+kiếm|"
    r"Thiên\s+Chiến\s+Sĩ|đẳng\s+cấp\s+nhất",
    re.I,
)


def audit_glossary() -> list[dict]:
    bad: list[dict] = []
    for e in _load_glossary_entries():
        canon = str(e.get("canonical_vi") or "")
        sources = e.get("source_terms") or e.get("source") or []
        if isinstance(sources, str):
            sources = [sources]
        blob = canon + " " + " ".join(str(s) for s in sources)
        if _POISON_RX.search(canon) or (
            any("core formation" in str(s).lower() for s in sources)
            and not re.search(r"Kim\s+Đan|Kết\s+Đan", canon, re.I)
        ):
            bad.append(
                {
                    "id": e.get("id"),
                    "canonical_vi": canon,
                    "source_terms": list(sources)[:4],
                }
            )
    return bad


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--story-id", default=STORY_ID)
    ap.add_argument("--from-chapter", type=int, default=1)
    ap.add_argument("--to-chapter", type=int, default=100)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--top", type=int, default=40)
    args = ap.parse_args()

    from story_db.story_pipeline_db.db import connect

    compiled = [(i, re.compile(p, re.I), sug, sev) for i, p, sug, sev in CALQUES]
    per_pat: dict[str, dict] = {
        i: {"id": i, "suggested": sug, "severity": sev, "chapters": [], "hits": 0}
        for i, _p, sug, sev in CALQUES
    }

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

    ch_scores: dict[int, int] = defaultdict(int)
    for row in rows:
        ch = int(row["chapter_number"])
        text = row["polished_text_content"] or ""
        for pid, rx, _sug, sev in compiled:
            n = len(rx.findall(text))
            if not n:
                continue
            per_pat[pid]["hits"] += n
            per_pat[pid]["chapters"].append(ch)
            ch_scores[ch] += n * (3 if sev == "bad" else 1)

    glossary_bad = audit_glossary()
    ranked_pats = sorted(per_pat.values(), key=lambda x: (-x["hits"], x["id"]))
    worst_chs = sorted(ch_scores.items(), key=lambda x: -x[1])[: args.top]

    report = {
        "scanned": len(rows),
        "from": args.from_chapter,
        "to": args.to_chapter,
        "patterns": [
            {
                **p,
                "chapters": sorted(set(p["chapters"]))[:30],
                "chapter_count": len(set(p["chapters"])),
            }
            for p in ranked_pats
            if p["hits"]
        ],
        "worst_chapters": [{"ch": c, "score": s} for c, s in worst_chs],
        "glossary_poison": glossary_bad[:40],
        "glossary_poison_count": len(glossary_bad),
    }

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0

    print(f"[CALQUE_AUDIT] scanned={report['scanned']} ch{args.from_chapter}-{args.to_chapter}")
    print(f"  glossary_poison_entries={report['glossary_poison_count']}")
    print("\n## Patterns (hits → suggested)")
    for p in report["patterns"]:
        chs = ",".join(str(c) for c in p["chapters"][:12])
        more = "" if p["chapter_count"] <= 12 else f"+{p['chapter_count'] - 12}"
        print(
            f"  [{p['severity']}] {p['id']}: hits={p['hits']} ch=[{chs}{more}] "
            f"→ {p['suggested']}"
        )
    print("\n## Worst chapters (weighted)")
    for item in report["worst_chapters"][:15]:
        print(f"  ch{item['ch']}: score={item['score']}")
    if report["glossary_poison"]:
        print("\n## Glossary poison (sample)")
        for g in report["glossary_poison"][:12]:
            print(f"  {g.get('id')}: {g.get('canonical_vi')!r} ← {g.get('source_terms')}")
    print(
        "\nNext: expand soft_voice_surfaces.json + fix glossary canonicals, "
        "then APPLY surface mop on worst chapters."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
