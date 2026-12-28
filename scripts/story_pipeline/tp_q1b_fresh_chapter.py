#!/usr/bin/env python3
"""TP Q1-B — fresh-chapter register-mop reading benchmark (bounded GPU, no DB writes).

GPT TP Q1 Track C: ONE chapter outside the mop-replay anchors, using the EXISTING translated snapshot,
a SINGLE shared Polish LLM pass, then split Q0 (legacy mop) vs Q1 (POLISH_SAFE_REGISTER_MOP=1)
DETERMINISTICALLY after the shared polish. Budget: qwen3:14b, <=14 model invocations incl retries,
<=60 min, zero fresh translate calls, no DB writes, no downstream jobs. Logs chapter length / chunk
count / expected calls / token estimate BEFORE running; aborts if the plan exceeds budget.

Chapter: Regressor ch3 (korean_cultivation) — NOT ch1 (benchmark) / ch2 (mop anchor).
"""
from __future__ import annotations

import os
import re
import sys
import time
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / "novel_translation"))
sys.path.insert(0, "story_db")

from novel_translation.segmenter import segment_text  # noqa: E402
from novel_translation.context import load_story_context  # noqa: E402
from novel_translation.polisher import run_polisher  # noqa: E402
import check_translation_quality as ctq  # noqa: E402

STORY_ID = "1a1af87a-e85e-476f-87b7-1aeac2dadb1d"
CHAPTER = 3
GENRE = "korean_cultivation"
MODEL = os.environ.get("PILOT_MODEL", "qwen3:14b")
OLLAMA = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434")
MAX_CALLS = int(os.environ.get("Q1B_MAX_CALLS", "14"))
MAX_WALL_S = int(os.environ.get("Q1B_MAX_WALL_S", "3600"))
OUT = Path(".agent/q1_chapters")


def _translated():
    from story_db.story_pipeline_db.db import connect
    with connect() as c, c.cursor() as cur:
        cur.execute("select translated_text_content from chapters where story_id=%s and chapter_number=%s",
                    (STORY_ID, CHAPTER))
        return cur.fetchone()["translated_text_content"] or ""


def _char_map():
    from story_db.story_pipeline_db.db import connect
    with connect() as c, c.cursor() as cur:
        cur.execute("select metadata from stories where id=%s", (STORY_ID,))
        md = (cur.fetchone() or {}).get("metadata") or {}
        cm = md.get("char_map_content")
        return cm if isinstance(cm, str) else (json.dumps(cm, ensure_ascii=False) if cm else "")


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    txt = _translated()
    chunks = segment_text(text=txt, chapter_id=f"q1b_regressor_ch{CHAPTER:04d}",
                          character_surface_to_key={}, max_chars=2000)
    est_in = int(sum(len(c.source_text) for c in chunks) / 3.2)
    # BUDGET LOG (GPT: log before execution, abort if over budget)
    plan = {"chapter": f"regressor_ch{CHAPTER}", "genre": GENRE, "translated_chars": len(txt),
            "chunks": len(chunks), "expected_polish_calls": len(chunks),
            "est_input_tokens": est_in, "est_output_tokens": est_in,
            "budget": {"max_calls": MAX_CALLS, "max_wall_s": MAX_WALL_S, "fresh_translate_calls": 0,
                       "db_writes": 0, "downstream_jobs": 0}}
    print("[Q1-B BUDGET]", json.dumps(plan, ensure_ascii=False))
    if len(chunks) > MAX_CALLS:
        print(f"[BLOCKER] {len(chunks)} chunks > MAX_CALLS {MAX_CALLS}; STOP.")
        sys.exit(2)

    ctx = load_story_context(story_id=STORY_ID, slug="q1b-regressor", genre=GENRE,
                             memory_dir=None, char_map_raw=_char_map())
    calls = 0
    t0 = time.monotonic()
    polished_parts = []
    for ch in chunks:
        if calls >= MAX_CALLS or (time.monotonic() - t0) > MAX_WALL_S:
            print(f"[STOP] budget reached calls={calls} wall={time.monotonic()-t0:.0f}s")
            sys.exit(2)
        tlines = [{"id": s.line_id, "text_vi": s.text} for s in ch.segments]
        calls += 1
        tc = time.monotonic()
        plines, warns = run_polisher(ch, tlines, ctx, OLLAMA, model=MODEL, timeout=300, num_ctx=16384)
        dt = time.monotonic() - tc
        polished_parts.append("\n".join((l.get("text_vi") or "") for l in plines))
        print(f"[CALL {calls}/{MAX_CALLS}] {ch.chunk_id} lines={len(plines)} {dt:.1f}s warns={len(warns)}")
    wall = round(time.monotonic() - t0, 1)
    shared = "\n\n".join(polished_parts)

    # shared deterministic pre-register fixes (narrator pronouns) applied to BOTH equally
    from strip_pipeline_artifacts import fix_narrator_pronouns_outside_quotes
    shared, _ = ctq._fix_pronouns_in_text(shared)
    shared, _ = fix_narrator_pronouns_outside_quotes(shared)

    # split Q0/Q1 ONLY by the register mop flag (deterministic, post shared LLM)
    os.environ.pop("POLISH_SAFE_REGISTER_MOP", None)
    q0, n0 = ctq.fix_western_register_in_text(shared)
    os.environ["POLISH_SAFE_REGISTER_MOP"] = "1"
    q1, n1 = ctq.fix_western_register_in_text(shared)
    os.environ.pop("POLISH_SAFE_REGISTER_MOP", None)

    (OUT / f"regressor_ch{CHAPTER}_Q0_legacy.txt").write_text(q0, encoding="utf-8")
    (OUT / f"regressor_ch{CHAPTER}_Q1_safe.txt").write_text(q1, encoding="utf-8")
    cnt = lambda t, p: len(re.findall(p, t, re.I))
    q0l, q1l = q0.splitlines(), q1.splitlines()
    changes = [{"line": i + 1, "Q0": a.strip(), "Q1": b.strip()}
               for i, (a, b) in enumerate(zip(q0l, q1l)) if a != b]
    summary = {"chapter": f"regressor_ch{CHAPTER}", "genre": GENRE, "model": MODEL,
               "resolver_calls": 0, "polish_calls": calls, "wall_time_s": wall,
               "shared_polish_then_split": True, "identical_Q0_Q1": q0 == q1,
               "register_mop_applied": {"Q0_legacy": n0, "Q1_safe": n1},
               "wrong_pronoun_gate": {"Q0": ctq._count_wrong_pronouns(q0), "Q1": ctq._count_wrong_pronouns(q1)},
               "may_count": {"Q0": cnt(q0, r"\bmày\b"), "Q1": cnt(q1, r"\bmày\b")},
               "nguoi_count": {"Q0": cnt(q0, r"\bngươi\b"), "Q1": cnt(q1, r"\bngươi\b")},
               "changed_line_count": len(changes), "changed_passages": changes}
    (OUT / f"regressor_ch{CHAPTER}_Q1B_diff.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n[DONE] polish_calls={calls} wall={wall}s")
    print(f"  mop applied: Q0(legacy)={n0} Q1(safe)={n1} | mày Q0={summary['may_count']['Q0']}→Q1={summary['may_count']['Q1']}"
          f" | ngươi Q0={summary['nguoi_count']['Q0']}→Q1={summary['nguoi_count']['Q1']}")
    print(f"  wrong_pronoun gate Q0={summary['wrong_pronoun_gate']['Q0']} Q1={summary['wrong_pronoun_gate']['Q1']}")
    print(f"  changed lines={len(changes)}")
    print(f"[WROTE] {OUT}/regressor_ch{CHAPTER}_{{Q0_legacy,Q1_safe}}.txt + _Q1B_diff.json")


if __name__ == "__main__":
    main()
