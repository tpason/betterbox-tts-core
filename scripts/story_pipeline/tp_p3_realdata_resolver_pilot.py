#!/usr/bin/env python3
"""TP P1-Beta.1 — bounded real-data resolver pilot (GPT-approved budget).

Resolver-ONLY. No translate/polish, no DB writes, no prompt tuning. Runs the REAL resolver on a
bounded slice of REAL source (Regressor + Soldier), caps total LLM calls, and dumps predicted
per-segment bindings for offline R0/R1/R2 scoring against INDEPENDENT source labels.

  --mode inspect : CPU-only. Segment the bounded source slices and print segments (for labeling).
  --mode run     : run the resolver on the selected chunks (≤ MAX_CALLS), dump predictions JSON.

Budget (GPT): Regressor+Soldier, 24–36 segments, qwen3:14b, ≤6 LLM calls incl retry, ≤30 min,
0 translate/polish. Preflight numbers are logged before any inference.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, ".")
sys.path.insert(0, "scripts/story_pipeline")
sys.path.insert(0, "scripts/story_pipeline/novel_translation")
sys.path.insert(0, "story_db")

from novel_translation.context import load_story_context  # noqa: E402
from novel_translation.segmenter import segment_text  # noqa: E402
from novel_translation.resolver import apply_resolution_to_chunk, run_resolver  # noqa: E402

# per story: (story_id, genre, chapter chosen for dialogue density, slice chars)
PILOT = {
    "regressor": ("1a1af87a-e85e-476f-87b7-1aeac2dadb1d", "korean_cultivation", 1, 4200),
    "soldier":   ("0f3e3695-cb82-4e51-bc60-9d766c206f4e", "western_fantasy", 3, 3843),
}
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434")
MODEL = "qwen3:14b"
MAX_CALLS = 6
CHUNKS_PER_STORY = int(os.environ.get("PILOT_CHUNKS_PER_STORY", "3"))
OUT = Path(".agent/pilot_realdata")


def _char_map(story_id: str) -> str:
    from story_db.story_pipeline_db.db import connect
    with connect() as c, c.cursor() as cur:
        cur.execute("select metadata from stories where id=%s", (story_id,))
        md = (cur.fetchone() or {}).get("metadata") or {}
        cm = md.get("char_map_content")
        return cm if isinstance(cm, str) else (json.dumps(cm, ensure_ascii=False) if cm else "")


def _source_slice(story_id: str, chapter: int, slice_chars: int) -> str:
    from story_db.story_pipeline_db.db import connect
    with connect() as c, c.cursor() as cur:
        cur.execute(
            "select raw_text_content from chapters where story_id=%s and chapter_number=%s",
            (story_id, chapter))
        row = cur.fetchone()
        return (row["raw_text_content"] or "")[:slice_chars] if row else ""


def _has_dialogue(chunk) -> bool:
    return any(getattr(s, "kind", "") == "dialogue" for s in chunk.segments)


def _prep(key: str):
    story_id, genre, chapter, slice_chars = PILOT[key]
    cm = _char_map(story_id)
    ctx = load_story_context(story_id=story_id, slug=f"pilot-{key}", genre=genre,
                             memory_dir=None, char_map_raw=cm)
    text = _source_slice(story_id, chapter, slice_chars)
    s2k = {s: c.key for c in ctx.characters for s in getattr(c, "all_surfaces", []) if s}
    chunks = segment_text(text=text, chapter_id=f"pilot_{key}_ch{chapter:04d}",
                          character_surface_to_key=s2k, max_chars=2000)
    # prefer dialogue-bearing chunks (resolver has real speaker work), cap per story
    dlg = [c for c in chunks if _has_dialogue(c)] or chunks
    return ctx, chapter, dlg[:CHUNKS_PER_STORY]


def inspect() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    total_segs = total_chunks = 0
    manifest = {}
    for key in PILOT:
        ctx, ch_no, chunks = _prep(key)
        print(f"\n===== {key} (genre={ctx.genre}, chapter={ch_no}, chars={ctx.story_id[:8]}) =====")
        print(f"  characters in ctx: {len(ctx.characters)}  relationships: {len(ctx.relationships)}")
        story_segs = []
        for ch in chunks:
            total_chunks += 1
            print(f"  -- chunk {ch.chunk_id}  risk={ch.risk}  active={ch.active_characters}")
            for s in ch.segments:
                total_segs += 1
                story_segs.append({"line_id": s.line_id, "kind": s.kind, "text": s.text})
                print(f"     [{s.line_id}] ({s.kind}) {s.text[:120]}")
        manifest[key] = {"chapter": ch_no, "chunks": [c.chunk_id for c in chunks],
                         "segments": story_segs}
    (OUT / "segments_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n[INSPECT] stories=2 chunks={total_chunks} segments={total_segs} "
          f"(resolver calls if run = {total_chunks}, budget {MAX_CALLS})")
    print(f"[WROTE] {OUT/'segments_manifest.json'}")


def run() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    # Preflight log (before any inference)
    pre = {
        "ollama_url": OLLAMA_URL, "model": MODEL, "max_calls": MAX_CALLS,
        "chunks_per_story": CHUNKS_PER_STORY,
        "per_story_slice": {k: {"chapter": v[2], "slice_chars": v[3]} for k, v in PILOT.items()},
        "flags": {k: os.environ.get(k, "") for k in
                  ("POLISH_SAFE_REGISTER_MOP", "POLISH_BINDING_AWARE_REGISTER")},
        "adapter_invoked_in_scoring": True,  # apply_contract_to_bindings used in the scorer
        "translate_calls": 0, "polish_calls": 0,
    }
    plan = []
    preps = {}
    planned_calls = 0
    for key in PILOT:
        ctx, ch_no, chunks = _prep(key)
        preps[key] = (ctx, ch_no, chunks)
        for ch in chunks:
            planned_calls += 1
            plan.append({"story": key, "chunk_id": ch.chunk_id, "risk": ch.risk,
                         "n_segments": len(ch.segments)})
    pre["planned_resolver_calls"] = planned_calls
    print("[PREFLIGHT]", json.dumps(pre, ensure_ascii=False))
    print("[PLAN]", json.dumps(plan, ensure_ascii=False))
    if planned_calls > MAX_CALLS:
        print(f"[ABORT] planned calls {planned_calls} > budget {MAX_CALLS}. "
              f"Reduce PILOT_CHUNKS_PER_STORY. Not running.")
        sys.exit(2)

    calls = 0
    t0 = time.monotonic()
    results = {"preflight": pre, "stories": {}}
    for key, (ctx, ch_no, chunks) in preps.items():
        srows = []
        for ch in chunks:
            if calls >= MAX_CALLS:
                print(f"[STOP] hit MAX_CALLS={MAX_CALLS}")
                break
            calls += 1
            t_call = time.monotonic()
            resolution = run_resolver(ch, ctx, OLLAMA_URL, model=MODEL,
                                      current_chapter=ch_no, num_ctx=8192, timeout=180)
            dt = time.monotonic() - t_call
            ch2 = apply_resolution_to_chunk(ch, resolution)
            for s in ch2.segments:
                srows.append({
                    "line_id": s.line_id, "kind": s.kind, "text": s.text,
                    "speaker": getattr(s, "speaker", ""), "addressee": getattr(s, "addressee", ""),
                    "self_pronoun_vi": getattr(s, "self_pronoun_vi", ""),
                    "you_pronoun_vi": getattr(s, "you_pronoun_vi", ""),
                    "scene_register": getattr(s, "scene_register", ""),
                    "matrix_locked": bool(getattr(s, "matrix_locked", False)),
                })
            print(f"[CALL {calls}/{MAX_CALLS}] {ch.chunk_id} risk={ch.risk} "
                  f"segs={len(ch2.segments)} {dt:.1f}s")
        results["stories"][key] = {"chapter": ch_no, "segments": srows}
    results["wall_time_s"] = round(time.monotonic() - t0, 1)
    results["resolver_calls"] = calls
    (OUT / "resolver_predictions.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n[DONE] calls={calls} wall={results['wall_time_s']}s "
          f"→ {OUT/'resolver_predictions.json'}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=("inspect", "run"), default="inspect")
    args = ap.parse_args()
    (inspect if args.mode == "inspect" else run)()


if __name__ == "__main__":
    main()
