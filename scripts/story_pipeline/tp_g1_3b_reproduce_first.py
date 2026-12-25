#!/usr/bin/env python3
"""TP G1.3b — Reproduce-first targeted gender experiment (user-approved GPU, <=4 calls).

Uses the ACTUAL production error spans (CPU-located in DB ch3), which — unlike the G1.3 anchor —
carry NO local gender cue for Manager Kim, so the baseline can reproduce the stored error:
  - translate span: "...I gave warming herbs to Director Kim and Manager Kim, who were shivering..."
    stored error: "ông Kim Quản lý" (Manager Kim -> male).
  - polish span: "Manager Kim, try this. Director Kim, you too." on a frozen gender-correct VI draft;
    stored error: "Quản lý Kim, anh ..." (Kim Yeon addressed as male).
Treatment (overlay ON) runs ONLY if the matching baseline reproduces the error. If baseline does not
reproduce, STOP that arm (inconclusive). Only variable = GENDER_BINDING_OVERLAY. No DB write, no commit,
no full-chapter rerun, no tuning/repeat after results.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "novel_translation"))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "story_db"))

from story_db.story_pipeline_db.db import connect  # noqa: E402
from novel_translation.context import load_story_context  # noqa: E402
import novel_translation.gender_binding_overlay as gbo  # noqa: E402
from novel_translation.segmenter import segment_text  # noqa: E402
from novel_translation.translator import run_translator, extract_translated_text  # noqa: E402
from novel_translation.polisher import run_polisher  # noqa: E402

SID = "1a1af87a-e85e-476f-87b7-1aeac2dadb1d"
OLLAMA = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434")
MODEL = "qwen3:14b"
OUT = os.path.join(ROOT, ".agent", "TP_G1_3b_results.json")

TRANSLATE_SRC = (
    "\"Try chewing on this herb. It will warm your body.\"\n\n"
    "After the rain, I gave warming herbs to Director Kim and Manager Kim, "
    "who were shivering in the cold air."
)
POLISH_SRC = (
    "And after a while, I retrieved the fruits from the fire using a branch.\n\n"
    "\"Manager Kim, try this. Director Kim, you too.\"\n\n"
    "\"...Thank you, Deputy Manager Seo.\""
)
# frozen gender-CORRECT VI draft for the polish arm (Kim Yeon = cô/female; Director Kim = ông/male)
POLISH_FROZEN_VI = [
    "Và sau một lúc, tôi dùng một cành cây lấy trái cây từ trong lửa ra.",
    "\"Quản lý Kim, cô thử cái này xem. Giám đốc Kim, ông cũng vậy.\"",
    "\"···Cảm ơn, Phó Quản lý Seo.\"",
]


def _make_ctx(cm, overlay_on):
    if overlay_on:
        os.environ["GENDER_BINDING_OVERLAY"] = "1"
    else:
        os.environ.pop("GENDER_BINDING_OVERLAY", None)
    ctx = load_story_context(story_id=SID, slug="regressor", genre="korean_cultivation", char_map_raw=cm)
    added = gbo.apply_overlay(ctx)
    return ctx, added


def _flags():
    return {k: os.environ.get(k, "") for k in
            ["GENDER_BINDING_OVERLAY", "ENTITY_PLACEHOLDERS", "POLISH_SAFE_REGISTER_MOP",
             "POLISH_SAFE_TERMINOLOGY_MOP", "TRANSLATE_VOICE_DRAFT"]}


def _char_block(ctx, src):
    rel = ctx.relevant_characters(src)
    return (ctx.format_characters_for_prompt(rel) or "(no character data)"), [c.key for c in rel]


# reproduce detectors — "Manager Kim" rendered male ("Quản lý" surface near a male honorific)
_MALE_NEAR_QL = re.compile(r"(ông|Ông)\s+\w*\s*Quản lý|Quản lý\s+Kim[^.]{0,15}?\b(anh|ông|hắn|cậu)\b|\bÔng Kim Quản")
_POLISH_MALE_ADDR = re.compile(r"Quản lý Kim,?\s+(anh|ông|cậu)|Kim,\s+(anh|ông|cậu)\b")


def _repro_translate(txt):
    return bool(_MALE_NEAR_QL.search(txt)), _MALE_NEAR_QL.findall(txt)


def _repro_polish(txt):
    return bool(_POLISH_MALE_ADDR.search(txt)), _POLISH_MALE_ADDR.findall(txt)


def _translate_call(cm, overlay_on):
    ctx, added = _make_ctx(cm, overlay_on)
    block, keys = _char_block(ctx, TRANSLATE_SRC)
    chunk = segment_text(TRANSLATE_SRC, chapter_id="ch3", chunk_index=0)[0]
    t0 = time.time()
    res = run_translator(chunk, ctx, {}, OLLAMA, model=MODEL, current_chapter=3, timeout=600)
    out = extract_translated_text(res)
    repro, hits = _repro_translate(out)
    return {"stage": "translate", "overlay_on": overlay_on, "overlay_added": added, "char_block": block,
            "relevant_keys": keys, "flags": _flags(), "wall_s": round(time.time() - t0, 1),
            "output": out, "reproduced_error": repro, "repro_hits": hits}


def _polish_call(cm, overlay_on):
    ctx, added = _make_ctx(cm, overlay_on)
    block, keys = _char_block(ctx, POLISH_SRC)
    chunk = segment_text(POLISH_SRC, chapter_id="ch3", chunk_index=0)[0]
    tlines = [{"line_id": seg.line_id, "text_vi": POLISH_FROZEN_VI[i] if i < len(POLISH_FROZEN_VI) else seg.text}
              for i, seg in enumerate(chunk.segments)]
    t0 = time.time()
    polished, warns = run_polisher(chunk, tlines, ctx, OLLAMA, model=MODEL, timeout=300)
    out = "\n\n".join((l.get("text_vi") or "").strip() for l in polished if (l.get("text_vi") or "").strip())
    repro, hits = _repro_polish(out)
    return {"stage": "polish", "overlay_on": overlay_on, "overlay_added": added, "char_block": block,
            "relevant_keys": keys, "flags": _flags(), "wall_s": round(time.time() - t0, 1),
            "frozen_input": "\n\n".join(POLISH_FROZEN_VI), "output": out,
            "reproduced_error": repro, "repro_hits": hits, "polish_warnings": warns}


def main():
    for k in ["ENTITY_PLACEHOLDERS", "POLISH_SAFE_REGISTER_MOP", "POLISH_SAFE_TERMINOLOGY_MOP",
              "TRANSLATE_VOICE_DRAFT"]:
        os.environ.pop(k, None)
    with connect() as c, c.cursor() as cur:
        cur.execute("select metadata->>'char_map_content' cm from stories where id=%s", (SID,))
        cm = cur.fetchone()["cm"]

    results = {"model": MODEL, "story_id": SID, "chapter": 3, "design": "reproduce-first <=4 calls",
               "calls": []}
    t0 = time.time()

    # ---- Translate arm ----
    print("[translate] baseline OFF ...", flush=True)
    tb = _translate_call(cm, False)
    results["calls"].append(tb)
    print(f"  reproduced={tb['reproduced_error']} hits={tb['repro_hits']} ({tb['wall_s']}s)", flush=True)
    print("  OUT:", tb["output"][:200], flush=True)
    if tb["reproduced_error"]:
        print("[translate] treatment ON (baseline reproduced) ...", flush=True)
        tt = _translate_call(cm, True)
        results["calls"].append(tt)
        print(f"  overlay_added={tt['overlay_added']} reproduced={tt['reproduced_error']} ({tt['wall_s']}s)", flush=True)
        print("  OUT:", tt["output"][:200], flush=True)
    else:
        results["translate_note"] = "baseline did NOT reproduce -> STOP translate arm (inconclusive)"

    # ---- Polish arm ----
    print("[polish] baseline OFF (frozen gender-correct VI) ...", flush=True)
    pb = _polish_call(cm, False)
    results["calls"].append(pb)
    print(f"  reproduced={pb['reproduced_error']} hits={pb['repro_hits']} ({pb['wall_s']}s)", flush=True)
    print("  OUT:", pb["output"][:200], flush=True)
    if pb["reproduced_error"]:
        print("[polish] treatment ON (baseline reproduced) ...", flush=True)
        pt = _polish_call(cm, True)
        results["calls"].append(pt)
        print(f"  overlay_added={pt['overlay_added']} reproduced={pt['reproduced_error']} ({pt['wall_s']}s)", flush=True)
        print("  OUT:", pt["output"][:200], flush=True)
    else:
        results["polish_note"] = "baseline did NOT reproduce -> STOP polish arm (inconclusive)"

    results["n_calls"] = len(results["calls"])
    results["total_wall_s"] = round(time.time() - t0, 1)
    with open(OUT, "w") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)
    print(f"\nWROTE {OUT} | n_calls={results['n_calls']} | total={results['total_wall_s']}s")


if __name__ == "__main__":
    main()
