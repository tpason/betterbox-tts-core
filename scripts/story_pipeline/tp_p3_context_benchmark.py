#!/usr/bin/env python3
"""TP P3 — paired Resolver Context Benchmark: C0 (existing context) vs C1 (chapter-safe identity).

GPT-approved OPTION 1 (strict identity-only). Isolates the value of chapter-safe IDENTITY context:
C1 differs from C0 ONLY by injecting the names of characters knowable at the benchmark chapter
(attributes stripped, relationships excluded, future/undated-unobserved identities removed).

Modes (resolver-only; no translate/polish; no DB writes):
  --mode preflight : CPU-ONLY. Verify chunk/line_id equivalence with the frozen C0 run, build the C1
                     identity context, log included/excluded, dump the C1 CHARACTER_RULES block, and
                     check the STOP condition (C1 must be a meaningful, non-empty treatment vs C0).
                     Writes c1_preflight.json. No GPU.
  --mode run       : re-runs the preflight gate, then runs the resolver on the FROZEN chunks with the
                     C1 context (<=4 calls). Writes c1_predictions.json. GPU.
  --mode score     : scores C0 and C1 vs the independent oracle labels (speaker/addressee/JOINT pair
                     accuracy + UNKNOWN + per-segment flips). Writes benchmark_scores.json. No GPU.

Budget (GPT, unchanged): qwen3:14b, <=4 C1 calls (<=6 incl retry), <=40k input / <=8k output tokens,
<=30 min wall, 0 translate/polish, no repeated runs.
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
from novel_translation.resolver import (  # noqa: E402
    apply_resolution_to_chunk, run_resolver, _build_resolver_prompt,
)
import seed_context_handoff as sch  # noqa: E402

# EXACT same pilot config as the frozen C0 run (tp_p3_realdata_resolver_pilot.py)
PILOT = {
    "regressor": ("1a1af87a-e85e-476f-87b7-1aeac2dadb1d", "korean_cultivation", 1, 4200),
    "soldier":   ("0f3e3695-cb82-4e51-bc60-9d766c206f4e", "western_fantasy", 3, 3843),
}
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434")
MODEL = "qwen3:14b"
MAX_CALLS = 6
CHUNKS_PER_STORY = int(os.environ.get("PILOT_CHUNKS_PER_STORY", "3"))
RD = Path(".agent/pilot_realdata")
C0_PRED = RD / "resolver_predictions.json"      # frozen C0 (existing context)
ORACLE = RD / "oracle_labels.json"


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


def _frozen_chunks(key: str):
    """Segment with an EMPTY surface map — reproduces the C0 segmentation exactly (C0 ran with
    ctx.characters=0, so its surface map was empty). Returns (chapter, chunks)."""
    story_id, genre, chapter, slice_chars = PILOT[key]
    text = _source_slice(story_id, chapter, slice_chars)
    chunks = segment_text(text=text, chapter_id=f"pilot_{key}_ch{chapter:04d}",
                          character_surface_to_key={}, max_chars=2000)
    dlg = [c for c in chunks if _has_dialogue(c)] or chunks
    return chapter, dlg[:CHUNKS_PER_STORY]


def _c1_context(key: str, chapter: int, source_text: str):
    """Build the C1 chapter-safe strict identity-only context for a story."""
    story_id, genre, _, _ = PILOT[key]
    cm = _char_map(story_id)
    os.environ["POLISH_SEED_CONTEXT_HANDOFF"] = "1"
    ctx = load_story_context(story_id=story_id, slug=f"pilot-{key}", genre=genre,
                             memory_dir=None, char_map_raw=cm)
    meta = getattr(ctx, "seed_context_meta", {}) or {}
    # surfaces observed in the available source slice (current/prior context for this benchmark)
    lower = source_text.lower()
    observed = {s for c in ctx.characters for s in getattr(c, "all_surfaces", [])
                if s and s.lower() in lower}
    identity, rep = sch.project_identity_only_context(
        ctx.characters, meta, chapter, observed_surfaces=observed)
    ctx.characters = identity
    ctx.relationships = []          # strict C1: no register pairs
    return ctx, rep


def _c0_line_ids() -> dict:
    d = json.loads(C0_PRED.read_text(encoding="utf-8"))
    return {k: [s["line_id"] for s in v["segments"]] for k, v in d["stories"].items()}


def _char_block(ctx, chunk) -> str:
    """Extract the CHARACTER_RULES block the resolver would send for this chunk."""
    msgs = _build_resolver_prompt(chunk, ctx, current_chapter=0)
    user = msgs[-1]["content"]
    if "CHARACTER_RULES:" not in user:
        return "(no character data)"
    seg = user.split("CHARACTER_RULES:", 1)[1]
    seg = seg.split("\nRELATIONSHIP_RULES:", 1)[0]
    return seg.strip()


def preflight(verbose=True) -> dict:
    RD.mkdir(parents=True, exist_ok=True)
    c0_ids = _c0_line_ids()
    out = {"model": MODEL, "budget": {"max_calls": MAX_CALLS}, "stories": {},
           "equivalence_ok": True, "meaningful_treatment": False, "planned_calls": 0}
    for key in PILOT:
        chapter, chunks = _frozen_chunks(key)
        source_text = _source_slice(*PILOT[key][:1], PILOT[key][2], PILOT[key][3]) \
            if False else _source_slice(PILOT[key][0], chapter, PILOT[key][3])
        # equivalence: frozen chunk line_ids must match the C0 run exactly
        ids = [s.line_id for ch in chunks for s in ch.segments]
        eq = ids == c0_ids.get(key, [])
        ctx, rep = _c1_context(key, chapter, source_text)
        block = _char_block(ctx, chunks[0]) if chunks else "(no character data)"
        meaningful = bool(ctx.characters) and block != "(no character data)"
        out["planned_calls"] += len(chunks)
        out["equivalence_ok"] = out["equivalence_ok"] and eq
        out["meaningful_treatment"] = out["meaningful_treatment"] or meaningful
        out["stories"][key] = {
            "chapter": chapter, "n_chunks": len(chunks), "n_segments": len(ids),
            "line_id_equivalence_with_C0": eq,
            "c0_segment_count": len(c0_ids.get(key, [])),
            "c1_identity_count": rep["identity_count"],
            "c1_included": rep["included"],
            "c1_excluded_undated_unobserved": rep["excluded_undated_unobserved"],
            "c1_future_dropped": rep["future_dropped"],
            "c1_char_block_chunk0": block,
            "c1_meaningful_treatment": meaningful,
        }
        if verbose:
            print(f"\n===== {key} ch{chapter} =====")
            print(f"  chunks={len(chunks)} segs={len(ids)} line_id≡C0={eq} "
                  f"(C0 segs={len(c0_ids.get(key, []))})")
            print(f"  C1 identity={rep['identity_count']} "
                  f"included={[i['key'] for i in rep['included']]}")
            print(f"  excluded_undated_unobserved={rep['excluded_undated_unobserved']}")
            print(f"  future_dropped={rep['future_dropped']}")
            print(f"  C1 CHARACTER_RULES (chunk0):\n    " + block.replace("\n", "\n    "))
    # STOP gate
    gate_ok = out["equivalence_ok"] and out["meaningful_treatment"] and out["planned_calls"] <= MAX_CALLS
    out["preflight_pass"] = gate_ok
    (RD / "c1_preflight.json").write_text(json.dumps(out, ensure_ascii=False, indent=2),
                                          encoding="utf-8")
    if verbose:
        print(f"\n[PREFLIGHT] equivalence_ok={out['equivalence_ok']} "
              f"meaningful_treatment={out['meaningful_treatment']} "
              f"planned_calls={out['planned_calls']}/{MAX_CALLS} => PASS={gate_ok}")
        print(f"[WROTE] {RD/'c1_preflight.json'}")
        if not gate_ok:
            print("[STOP] preflight did NOT pass — not spending GPU on equivalent/invalid inputs.")
    return out


def run() -> None:
    pre = preflight(verbose=True)
    if not pre["preflight_pass"]:
        sys.exit(2)
    print("\n[RUN] preflight passed — running C1 resolver on frozen chunks (GPU).")
    calls = 0
    t0 = time.monotonic()
    results = {"preflight": {"model": MODEL, "variant": "C1_strict_identity_only",
                             "flags": {"POLISH_SEED_CONTEXT_HANDOFF": "1"},
                             "translate_calls": 0, "polish_calls": 0},
               "stories": {}}
    for key in PILOT:
        chapter, chunks = _frozen_chunks(key)
        source_text = _source_slice(PILOT[key][0], chapter, PILOT[key][3])
        ctx, _rep = _c1_context(key, chapter, source_text)
        srows = []
        for ch in chunks:
            if calls >= MAX_CALLS:
                print(f"[STOP] hit MAX_CALLS={MAX_CALLS}")
                break
            calls += 1
            t_call = time.monotonic()
            resolution = run_resolver(ch, ctx, OLLAMA_URL, model=MODEL,
                                      current_chapter=chapter, num_ctx=8192, timeout=180)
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
            print(f"[CALL {calls}/{MAX_CALLS}] {ch.chunk_id} segs={len(ch2.segments)} {dt:.1f}s")
        results["stories"][key] = {"chapter": chapter, "segments": srows}
    results["wall_time_s"] = round(time.monotonic() - t0, 1)
    results["resolver_calls"] = calls
    (RD / "c1_predictions.json").write_text(json.dumps(results, ensure_ascii=False, indent=2),
                                            encoding="utf-8")
    print(f"\n[DONE] C1 calls={calls} wall={results['wall_time_s']}s → {RD/'c1_predictions.json'}")


# ---- scoring (reuse the pilot scorer's canon + per-segment compare, add joint + flips) --------
def _score(preds_path: Path) -> dict:
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "tp_p3_realdata_score", "scripts/story_pipeline/tp_p3_realdata_score.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    preds = json.loads(preds_path.read_text(encoding="utf-8"))
    oracle = json.loads(ORACLE.read_text(encoding="utf-8"))
    per = {}
    for story in ("regressor", "soldier"):
        if story in preds.get("stories", {}):
            per[story] = mod.score_story(story, preds, oracle)
    return per


def _joint_and_rows(score_story_result) -> dict:
    """Compute joint-pair accuracy and a per-line correctness map from a score_story result rows."""
    rows = score_story_result["rows"]
    joint_hit = joint_tot = 0
    correct = {}
    for r in rows:
        g_spk, g_adr = r["gold_spk"], r["gold_adr"]
        spk_ok = (g_spk and g_spk not in {"UNKNOWN", "GROUP"})
        adr_ok = (g_adr and g_adr not in {"UNKNOWN", "GROUP", "SELF"})
        s_hit = spk_ok and (r["pred_spk"] == g_spk)
        correct[r["line_id"]] = {"spk": (s_hit if spk_ok else None)}
        if spk_ok and adr_ok:
            joint_tot += 1
            jh = (r["pred_spk"] == g_spk) and (r["pred_adr"] == g_adr)
            joint_hit += jh
            correct[r["line_id"]]["joint"] = jh
    return {"joint_pair_accuracy": round(joint_hit / joint_tot, 3) if joint_tot else None,
            "joint_n": joint_tot, "correct": correct}


def score() -> None:
    c0 = _score(C0_PRED)
    c1 = _score(RD / "c1_predictions.json")
    out = {"_note": "Primary scoring convention identical for C0 and C1 (reused pilot scorer).",
           "stories": {}}
    for story in ("regressor", "soldier"):
        if story not in c0 or story not in c1:
            continue
        j0 = _joint_and_rows(c0[story]); j1 = _joint_and_rows(c1[story])
        # per-segment speaker flips
        s2r_improved = s2r_regressed = 0
        joint_improved = joint_regressed = 0
        for lid, a in j0["correct"].items():
            b = j1["correct"].get(lid, {})
            if a.get("spk") is False and b.get("spk") is True:
                s2r_improved += 1
            if a.get("spk") is True and b.get("spk") is False:
                s2r_regressed += 1
            if a.get("joint") is False and b.get("joint") is True:
                joint_improved += 1
            if a.get("joint") is True and b.get("joint") is False:
                joint_regressed += 1
        out["stories"][story] = {
            "C0": {"speaker_acc": c0[story]["speaker_accuracy"], "speaker_n": c0[story]["speaker_n"],
                   "addressee_acc": c0[story]["addressee_accuracy"], "addressee_n": c0[story]["addressee_n"],
                   "joint_pair_acc": j0["joint_pair_accuracy"], "joint_n": j0["joint_n"],
                   "unsupported_allow": c0[story]["R1_unsupported_allow"],
                   "unknown_abstention": c0[story]["R1_unknown_abstention"]},
            "C1": {"speaker_acc": c1[story]["speaker_accuracy"], "speaker_n": c1[story]["speaker_n"],
                   "addressee_acc": c1[story]["addressee_accuracy"], "addressee_n": c1[story]["addressee_n"],
                   "joint_pair_acc": j1["joint_pair_accuracy"], "joint_n": j1["joint_n"],
                   "unsupported_allow": c1[story]["R1_unsupported_allow"],
                   "unknown_abstention": c1[story]["R1_unknown_abstention"]},
            "flips": {"speaker_wrong_to_right": s2r_improved, "speaker_right_to_wrong": s2r_regressed,
                      "joint_wrong_to_right": joint_improved, "joint_right_to_wrong": joint_regressed},
        }
    c1pred = json.loads((RD / "c1_predictions.json").read_text(encoding="utf-8"))
    out["c1_wall_time_s"] = c1pred.get("wall_time_s")
    out["c1_resolver_calls"] = c1pred.get("resolver_calls")
    (RD / "benchmark_scores.json").write_text(json.dumps(out, ensure_ascii=False, indent=2),
                                              encoding="utf-8")
    for story, s in out["stories"].items():
        print(f"\n[{story}] C0 spk={s['C0']['speaker_acc']} adr={s['C0']['addressee_acc']} "
              f"joint={s['C0']['joint_pair_acc']}  ->  "
              f"C1 spk={s['C1']['speaker_acc']} adr={s['C1']['addressee_acc']} "
              f"joint={s['C1']['joint_pair_acc']}")
        print(f"   flips: spk →right={s['flips']['speaker_wrong_to_right']} "
              f"→wrong={s['flips']['speaker_right_to_wrong']} | "
              f"joint →right={s['flips']['joint_wrong_to_right']} "
              f"→wrong={s['flips']['joint_right_to_wrong']}")
        print(f"   unsupported_allow C0={s['C0']['unsupported_allow']} C1={s['C1']['unsupported_allow']}")
    print(f"\n[WROTE] {RD/'benchmark_scores.json'}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=("preflight", "run", "score"), default="preflight")
    args = ap.parse_args()
    {"preflight": lambda: preflight(), "run": run, "score": score}[args.mode]()


if __name__ == "__main__":
    main()
