#!/usr/bin/env python3
"""TP G1.3 — Targeted Gender Binding GPU experiment (user-approved GPU run).

8 LLM calls, qwen3:14b, Regressor ch3 anchors. Only variable = GENDER_BINDING_OVERLAY
(OFF baseline / ON treatment). Per GPT's pre-conditions:
  A. no unverified fields (overlay carries only evidenced identity+gender; role is structural),
  B. per-call logging of CHARACTER block + overlay activation + matched aliases + model + flags + tokens,
  C. predefined control stages (Director Kim = Translate; Chief Oh unknown = Translate; both arms same stage).
Hard guard: stop before 13 min wall; no tuning/repeat after results; baseline-no-repro => inconclusive.
No DB write, no commit, no full-chapter rerun.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))          # scripts/story_pipeline
ROOT = os.path.dirname(os.path.dirname(HERE))              # repo root
sys.path.insert(0, HERE)                                    # flat deps (ollama_context, story_db pkg)
sys.path.insert(0, os.path.join(HERE, "novel_translation"))  # flat internal (segmenter, etc.)
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "story_db"))

from story_db.story_pipeline_db.db import connect  # noqa: E402
# import via the package so translator/polisher relative imports (`.context`) resolve consistently
from novel_translation.context import load_story_context  # noqa: E402
import novel_translation.gender_binding_overlay as gbo  # noqa: E402
from novel_translation.segmenter import segment_text  # noqa: E402
from novel_translation.translator import run_translator, extract_translated_text  # noqa: E402
from novel_translation.polisher import run_polisher  # noqa: E402

SID = "1a1af87a-e85e-476f-87b7-1aeac2dadb1d"
OLLAMA = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434")
MODEL = "qwen3:14b"
WALL_GUARD_S = 13 * 60
OUT = os.path.join(ROOT, ".agent", "TP_G1_3_results.json")

# ---- anchor spans (EN source, ch3) ----
KIM_YEON_SRC = (
    "Manager Kim suddenly turned her head.\n\n"
    "\"Manager Kim, what's wrong?\"\n\n"
    "Director Kim asked Manager Kim Yeon. Seeing her trembling lips, "
    "I guessed that the time had come."
)
# frozen gender-correct VI draft for the polish arm (cô ấy = she; must be PRESERVED by polish)
KIM_YEON_FROZEN_VI = [
    "Quản lý Kim đột nhiên quay đầu lại.",
    "\"Quản lý Kim, có chuyện gì vậy?\"",
    "Giám đốc Kim hỏi Quản lý Kim Yeon. Nhìn đôi môi run rẩy của cô ấy, tôi đoán thời khắc đã đến.",
]
DIRECTOR_KIM_SRC = (
    "Director Kim spoke with a grimace. Indeed, it was actually a kidnapping.\n\n"
    "We stayed close to each other as we gathered herbs and fruits together."
)
CHIEF_OH_SRC = (
    "While eating the fruits, we chatted to hide the sadness of parting with "
    "Chief Oh, Section Chief Jeon, Deputy Manager Kang, and Deputy Manager Oh.\n\n"
    "Sometimes laughing heartily, sometimes snickering quietly."
)

MALE = re.compile(r"\b(ông|anh|hắn|gã|y|cậu|chàng|lão)\b", re.I)
FEMALE = re.compile(r"\b(cô|bà|nàng|chị)\b", re.I)


def _flags_snapshot() -> dict:
    keys = ["GENDER_BINDING_OVERLAY", "ENTITY_PLACEHOLDERS", "POLISH_SAFE_REGISTER_MOP",
            "POLISH_SAFE_TERMINOLOGY_MOP", "TRANSLATE_VOICE_DRAFT"]
    return {k: os.environ.get(k, "") for k in keys}


def _make_ctx(cm: str, overlay_on: bool):
    if overlay_on:
        os.environ["GENDER_BINDING_OVERLAY"] = "1"
    else:
        os.environ.pop("GENDER_BINDING_OVERLAY", None)
    ctx = load_story_context(story_id=SID, slug="regressor", genre="korean_cultivation", char_map_raw=cm)
    added = gbo.apply_overlay(ctx)
    return ctx, added


def _char_block_for(ctx, src: str):
    rel = ctx.relevant_characters(src)
    block = ctx.format_characters_for_prompt(rel) or "(no character data)"
    matched = []
    for c in ctx.characters:
        for s in c.all_surfaces:
            if s and s.lower() in src.lower():
                matched.append(f"{c.key}:{s}")
    return block, [c.key for c in rel], matched


def _gender_flag_near_kim(text: str) -> dict:
    """Heuristic: look at windows around 'Kim' for male vs female markers (human adjudicates finally)."""
    hits = {"male_near_kim": [], "female_near_kim": []}
    for m in re.finditer(r"Kim", text):
        w = text[max(0, m.start() - 25): m.start() + 25]
        if MALE.search(w):
            hits["male_near_kim"].append(w.strip())
        if FEMALE.search(w):
            hits["female_near_kim"].append(w.strip())
    return hits


def _one_translate(cm, overlay_on, src, chapter=3):
    ctx, added = _make_ctx(cm, overlay_on)
    block, rel_keys, matched = _char_block_for(ctx, src)
    chunk = segment_text(src, chapter_id="ch3", chunk_index=0)
    if isinstance(chunk, list):
        chunk = chunk[0]
    t0 = time.time()
    res = run_translator(chunk, ctx, {}, OLLAMA, model=MODEL, current_chapter=chapter, timeout=600)
    dt = time.time() - t0
    out = extract_translated_text(res)
    return {
        "char_block": block, "overlay_added": added, "relevant_keys": rel_keys,
        "matched_surfaces": matched, "flags": _flags_snapshot(), "model": MODEL,
        "wall_s": round(dt, 1), "output": out, "gender_scan": _gender_flag_near_kim(out),
        "translator_flags": res.get("translator_flags"),
    }


def _one_polish(cm, overlay_on, src, frozen_vi, chapter=3):
    ctx, added = _make_ctx(cm, overlay_on)
    block, rel_keys, matched = _char_block_for(ctx, src)
    chunk = segment_text(src, chapter_id="ch3", chunk_index=0)
    if isinstance(chunk, list):
        chunk = chunk[0]
    tlines = []
    for i, seg in enumerate(chunk.segments):
        tlines.append({"line_id": seg.line_id, "text_vi": frozen_vi[i] if i < len(frozen_vi) else seg.text})
    t0 = time.time()
    polished, warns = run_polisher(chunk, tlines, ctx, OLLAMA, model=MODEL, timeout=300)
    dt = time.time() - t0
    out = "\n\n".join((l.get("text_vi") or "").strip() for l in polished if (l.get("text_vi") or "").strip())
    return {
        "char_block": block, "overlay_added": added, "relevant_keys": rel_keys,
        "matched_surfaces": matched, "flags": _flags_snapshot(), "model": MODEL,
        "wall_s": round(dt, 1), "frozen_input": "\n\n".join(frozen_vi), "output": out,
        "gender_scan": _gender_flag_near_kim(out), "polish_warnings": warns,
    }


def main():
    # fixed effective flags except the intervention
    for k in ["ENTITY_PLACEHOLDERS", "POLISH_SAFE_REGISTER_MOP", "POLISH_SAFE_TERMINOLOGY_MOP",
              "TRANSLATE_VOICE_DRAFT"]:
        os.environ.pop(k, None)
    with connect() as c, c.cursor() as cur:
        cur.execute("select metadata->>'char_map_content' cm from stories where id=%s", (SID,))
        cm = cur.fetchone()["cm"]

    plan = [
        ("kim_yeon_translate", "translate", KIM_YEON_SRC, None),
        ("director_kim_translate_control", "translate", DIRECTOR_KIM_SRC, None),
        ("chief_oh_unknown_translate_control", "translate", CHIEF_OH_SRC, None),
        ("kim_yeon_polish", "polish", KIM_YEON_SRC, KIM_YEON_FROZEN_VI),
    ]
    results = {"model": MODEL, "story_id": SID, "chapter": 3, "calls": [], "started": time.time()}
    t_start = time.time()
    for case, stage, src, frozen in plan:
        for overlay_on in (False, True):
            if time.time() - t_start > WALL_GUARD_S:
                results["aborted_wall_guard"] = True
                break
            label = f"{case}::{'ON' if overlay_on else 'OFF'}"
            print(f"[{round(time.time()-t_start)}s] running {label} ...", flush=True)
            if stage == "translate":
                rec = _one_translate(cm, overlay_on, src)
            else:
                rec = _one_polish(cm, overlay_on, src, frozen)
            rec.update({"case": case, "stage": stage, "overlay_on": overlay_on, "label": label})
            results["calls"].append(rec)
            print(f"    done {rec['wall_s']}s | overlay_added={rec['overlay_added']} "
                  f"| male_near_kim={rec['gender_scan']['male_near_kim']} "
                  f"female_near_kim={rec['gender_scan']['female_near_kim']}", flush=True)
        else:
            continue
        break
    results["total_wall_s"] = round(time.time() - t_start, 1)
    results["n_calls"] = len(results["calls"])
    with open(OUT, "w") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)
    print(f"\nWROTE {OUT} | n_calls={results['n_calls']} | total={results['total_wall_s']}s")


if __name__ == "__main__":
    main()
