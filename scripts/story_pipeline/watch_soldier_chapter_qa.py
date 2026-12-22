#!/usr/bin/env python3
"""Continuous Soldier chapter QA: mop + Tier0 + surface scan after each save.

Watches gated bulk progress JSONL. On saved_clean (and catch-up of polished
chapters already in DB), runs glossary mop (CAS) then quality checks.
Writes per-chapter results to a summary JSONL for monitoring.

Usage:
  setsid nohup viterbox/venv/bin/python -u scripts/story_pipeline/watch_soldier_chapter_qa.py \\
    </dev/null >>/tmp/soldier_chapter_qa_watch.log 2>&1 &

Env:
  SOLDIER_GATED_PROGRESS  progress jsonl (default /tmp/soldier_bulk_gated_full_progress.jsonl)
  SOLDIER_QA_SUMMARY      summary jsonl (default /tmp/soldier_chapter_qa_summary.jsonl)
  SOLDIER_QA_STATE        processed chapter set (default /tmp/soldier_chapter_qa.state)
  SOLDIER_QA_FROM         catch-up from chapter (default 46)
  CATCH_UP=1              mop+qa all polished >= FROM not yet in state (default 1)
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = Path(__file__).resolve().parent
sys.path[:0] = [str(ROOT), str(SCRIPT), str(ROOT / "story_db")]

SID = os.environ.get("SOLDIER_STORY_ID", "0f3e3695-cb82-4e51-bc60-9d766c206f4e")
PROGRESS = Path(
    os.environ.get(
        "SOLDIER_GATED_PROGRESS", "/tmp/soldier_bulk_gated_full_progress.jsonl"
    )
)
SUMMARY = Path(
    os.environ.get("SOLDIER_QA_SUMMARY", "/tmp/soldier_chapter_qa_summary.jsonl")
)
STATE = Path(os.environ.get("SOLDIER_QA_STATE", "/tmp/soldier_chapter_qa.state"))
FROM_CH = int(os.environ.get("SOLDIER_QA_FROM", "46"))
CATCH_UP = os.environ.get("CATCH_UP", "1") == "1"
POLL_IDLE = float(os.environ.get("SOLDIER_QA_POLL", "2"))

os.environ.setdefault(
    "STORY_DATABASE_URL",
    "postgresql://betterbox:betterbox@127.0.0.1:54329/betterbox_story",
)
os.environ.setdefault("QUALITY_GATE_MODE", "bulk")
os.environ.setdefault(
    "PYTHONPATH",
    f".:scripts/story_pipeline:story_db{os.environ.get('PYTHONPATH', '') and ':' + os.environ['PYTHONPATH']}",
)


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _load_state() -> set[int]:
    if not STATE.is_file():
        return set()
    out: set[int] = set()
    for tok in STATE.read_text().split():
        if tok.isdigit():
            out.add(int(tok))
    return out


def _save_state(done: set[int]) -> None:
    STATE.write_text("\n".join(str(c) for c in sorted(done)) + ("\n" if done else ""))


def _append_summary(rec: dict) -> None:
    SUMMARY.parent.mkdir(parents=True, exist_ok=True)
    with SUMMARY.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def _surfaces(text: str) -> list[str]:
    hits = []
    for name, pat in [
        ("thieu_ta", r"(?i)thiếu\s*tá"),
        ("trung_ta", r"(?i)trung\s*tá"),
        ("author_edit", r"Tôi đã chỉnh sửa"),
        ("march_mixed", r"(?i)March của"),
        ("affinity_long", r"khả năng liên kết nguyên tố"),
        ("placeholder", r"⟦|__ENTITY_|【E\d+】"),
    ]:
        n = len(re.findall(pat, text or ""))
        if n:
            hits.append(f"{name}×{n}")
    return hits


def qa_one(ch: int) -> dict:
    """Mop then Tier0 + surfaces. Returns summary record."""
    from mop_soldier_glossary import mop_chapter_by_number
    import psycopg
    from check_translation_quality import run_full_quality_check
    from soft_voice import soft_voice_quality_issues
    from novel_translation.ship_killers import append_ship_killer_codes
    from novel_translation.story_contract import load_story_contract_file
    from quality_gate_policy import partition_issues_for_gate_mode

    mop_tags = mop_chapter_by_number(SID, ch)
    contract = load_story_contract_file(SID)
    with psycopg.connect(os.environ["STORY_DATABASE_URL"]) as conn:
        row = conn.execute(
            """
            SELECT title, raw_text_content, polished_text_content,
                   (SELECT metadata FROM stories WHERE id=%s) AS meta
            FROM chapters WHERE story_id=%s AND chapter_number=%s
            """,
            (SID, SID, ch),
        ).fetchone()
    if not row or not (row[2] or "").strip():
        return {
            "ts": _now(),
            "ch": ch,
            "status": "EMPTY",
            "mop": mop_tags,
            "block": ["empty_polished"],
            "warn": [],
            "surf": [],
        }
    title, raw, text, meta = row
    if isinstance(meta, str):
        meta = json.loads(meta)
    char_map = (meta or {}).get("char_map_content") or ""
    b, w = run_full_quality_check(
        text, genre="xuyen_khong", char_map=char_map, story_id=SID, source_text=raw or ""
    )
    soft = soft_voice_quality_issues(text, genre="xuyen_khong")
    b2, w2 = append_ship_killer_codes(
        text,
        source=raw or "",
        story_id=SID,
        genre="xuyen_khong",
        char_map=char_map,
        contract=contract,
        blocking=list(b),
        warnings=list(w) + soft,
    )
    b2, w2 = partition_issues_for_gate_mode(b2, w2)
    # Genuine Major in EN → "Thiếu tá" is correct; suppress glossary FP.
    has_major = bool(re.search(r"\bmajors?\b", raw or "", re.I))
    if has_major:
        w2 = [
            x
            for x in w2
            if "Thiếu tá" not in str(x) and "thiếu tá" not in str(x).casefold()
        ]
        b2 = [
            x
            for x in b2
            if "Thiếu tá" not in str(x) and "thiếu tá" not in str(x).casefold()
        ]
        surf = [s for s in _surfaces(text) if not s.startswith("thieu_ta")]
    else:
        surf = _surfaces(text)
    slang_only = bool(w2) and all(
        str(x).startswith("untranslated_slang:") for x in w2
    ) and not b2 and not surf
    if b2:
        status = "STOP"
    elif surf or (w2 and not slang_only):
        status = "WARN"
    elif w2:
        status = "WARN_SLANG"
    else:
        status = "PASS"
    rec = {
        "ts": _now(),
        "ch": ch,
        "title": (title or "")[:80],
        "status": status,
        "mop": mop_tags,
        "block": b2,
        "warn": w2,
        "surf": surf,
        "ratio": round(len(text) / max(len(raw or ""), 1), 2),
    }
    flag = "!" if status in {"STOP", "WARN"} else "."
    print(
        f"[{_now()}] {flag} ch{ch} {status} mop={mop_tags or '-'} "
        f"warn={len(w2)} surf={surf or '-'}",
        flush=True,
    )
    _append_summary(rec)
    return rec


def polished_pending(done: set[int]) -> list[int]:
    import psycopg

    with psycopg.connect(os.environ["STORY_DATABASE_URL"]) as conn:
        rows = conn.execute(
            """
            SELECT chapter_number FROM chapters
            WHERE story_id=%s::uuid
              AND chapter_number >= %s
              AND is_polished
              AND coalesce(polished_text_content,'') <> ''
            ORDER BY chapter_number
            """,
            (SID, FROM_CH),
        ).fetchall()
    return [int(r[0]) for r in rows if int(r[0]) not in done]


def follow_progress(done: set[int]) -> None:
    """Tail progress file for new saved_clean lines."""
    PROGRESS.touch()
    with PROGRESS.open("r", encoding="utf-8") as f:
        f.seek(0, os.SEEK_END)
        while True:
            line = f.readline()
            if not line:
                # also catch DB polished that missed jsonl (crash remakes)
                time.sleep(POLL_IDLE)
                for ch in polished_pending(done)[:3]:
                    print(f"[{_now()}] catch-up polished ch{ch}", flush=True)
                    qa_one(ch)
                    done.add(ch)
                    _save_state(done)
                continue
            try:
                o = json.loads(line)
            except json.JSONDecodeError:
                continue
            if o.get("outcome") != "saved_clean" or not o.get("ch"):
                continue
            ch = int(o["ch"])
            if ch in done:
                continue
            # small delay so CAS sees committed polish
            time.sleep(0.5)
            qa_one(ch)
            done.add(ch)
            _save_state(done)


def main() -> int:
    os.chdir(ROOT)
    print(
        f"[{_now()}] soldier chapter QA watch sid={SID} progress={PROGRESS} "
        f"summary={SUMMARY} from={FROM_CH}",
        flush=True,
    )
    done = _load_state()
    if CATCH_UP:
        pending = polished_pending(done)
        print(f"[{_now()}] catch-up {len(pending)} chapters", flush=True)
        for ch in pending:
            qa_one(ch)
            done.add(ch)
            _save_state(done)
    follow_progress(done)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
