#!/usr/bin/env python3
"""TP P1-Beta.3 (post-review) — INDEPENDENT resolver holdout benchmark (bounded GPU).

GPT P1-Beta.3 adjustment C: measure generalization on an independent holdout (chapters outside the
C0/C1 benchmark) with gold labels frozen BEFORE inference (holdout_gold.json, sha256-locked). Three
profiles on the SAME holdout source:
  A0 = baseline resolver (no identity context)
  A1 = resolver + identity context (same construction as C1)
  A2 = A1 predictions + deterministic POV/continuity validator (0 calls)

Budget (GPT, unchanged): qwen3:14b, <=4 NEW LLM calls (A0+A1 for 2 stories, 1 chunk each), <=40k input
/ <=8k output tokens, <=30 min, 0 translate/polish. A2 is deterministic replay. No DB writes. No
validator tuning or re-run after seeing results.

Modes: preflight (CPU — verify gold sha256, segmentation ≡ frozen gold line_ids, planned_calls<=4),
run (GPU — A0 then A1, writes holdout_predictions.json), score (CPU — A0/A1/A2 vs gold + per-phenomenon).
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / "novel_translation"))
sys.path.insert(0, "story_db")

import tp_p3_holdout_freeze as hf  # noqa: E402  (HOLD_SRC, GOLD, _segment)
import seed_context_handoff as sch  # noqa: E402
from novel_translation.context import load_story_context  # noqa: E402
from novel_translation.segmenter import segment_text  # noqa: E402
from novel_translation.resolver import run_resolver, apply_resolution_to_chunk  # noqa: E402
from tp_p3_binding_validator import validate_segments  # noqa: E402
from tp_p3_pov_continuity_audit import POV, POV_NAMES, CANDIDATES, _canon_fn  # noqa: E402

RD = Path(".agent/pilot_realdata")
MODEL = os.environ.get("PILOT_MODEL", "qwen3:14b")
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434")
MAX_CALLS = int(os.environ.get("HOLDOUT_MAX_CALLS", "4"))
GOLD = RD / "holdout_gold.json"
PRED = RD / "holdout_predictions.json"
GENRE = {"soldier": "western_fantasy", "regressor": "korean_cultivation"}
_SKIP_SPK = {"", "UNKNOWN", "GROUP"}
_SKIP_ADR = {"", "UNKNOWN", "GROUP", "SELF", "NOT_APPLICABLE"}


def _slice(story_id, chapter, n):
    from story_db.story_pipeline_db.db import connect
    with connect() as c, c.cursor() as cur:
        cur.execute("select raw_text_content from chapters where story_id=%s and chapter_number=%s",
                    (story_id, chapter))
        r = cur.fetchone()
        return (r["raw_text_content"] or "")[:n] if r else ""


def _char_map(story_id):
    from story_db.story_pipeline_db.db import connect
    with connect() as c, c.cursor() as cur:
        cur.execute("select metadata from stories where id=%s", (story_id,))
        md = (cur.fetchone() or {}).get("metadata") or {}
        cm = md.get("char_map_content")
        return cm if isinstance(cm, str) else (json.dumps(cm, ensure_ascii=False) if cm else "")


def _one_chunk(key):
    """Single chunk per holdout story (max_chars=3000 matches the freeze → identical line_ids)."""
    sid, ch, sl = hf.HOLD_SRC[key]
    text = _slice(sid, ch, sl)
    chunks = segment_text(text=text, chapter_id=f"hold_{key}_ch{ch:04d}",
                          character_surface_to_key={}, max_chars=3000)
    return ch, chunks[0]


def _a0_context(key):
    """Baseline: no identity context (seed handoff OFF → ctx.characters=0), like the frozen C0."""
    sid = hf.HOLD_SRC[key][0]
    os.environ.pop("POLISH_SEED_CONTEXT_HANDOFF", None)
    ctx = load_story_context(story_id=sid, slug=f"hold-{key}", genre=GENRE[key],
                             memory_dir=None, char_map_raw="")
    ctx.relationships = []
    return ctx


def _a1_context(key, chapter, source_text):
    """Identity context: same strict identity-only projection as C1."""
    sid = hf.HOLD_SRC[key][0]
    cm = _char_map(sid)
    os.environ["POLISH_SEED_CONTEXT_HANDOFF"] = "1"
    ctx = load_story_context(story_id=sid, slug=f"hold-{key}", genre=GENRE[key],
                             memory_dir=None, char_map_raw=cm)
    meta = getattr(ctx, "seed_context_meta", {}) or {}
    low = source_text.lower()
    observed = {s for c in ctx.characters for s in getattr(c, "all_surfaces", [])
                if s and s.lower() in low}
    identity, _ = sch.project_identity_only_context(ctx.characters, meta, chapter, observed_surfaces=observed)
    ctx.characters = identity
    ctx.relationships = []
    return ctx


def preflight():
    gold = json.loads(GOLD.read_text(encoding="utf-8"))
    assert gold.get("frozen_before_inference"), "gold not marked frozen"
    # re-derive sha256 to prove the gold is unchanged since freeze
    blob = json.dumps({k: {lid: {kk: r[kk] for kk in ("kind", "speaker", "addressee", "register")}
                           for lid, r in v["labeled"].items()}
                       for k, v in gold["stories"].items()}, sort_keys=True, ensure_ascii=False)
    sha = hashlib.sha256(blob.encode("utf-8")).hexdigest()
    assert sha == gold["gold_sha256"], f"gold sha mismatch {sha} != {gold['gold_sha256']}"
    planned = 0
    for key in hf.HOLD_SRC:
        ch, chunk = _one_chunk(key)
        ids = {s.line_id for s in chunk.segments}
        missing = [lid for lid in gold["stories"][key]["labeled"] if lid not in ids]
        assert not missing, f"{key}: labeled line_ids missing from single chunk: {missing}"
        planned += 2  # A0 + A1
        print(f"[preflight] {key} ch{ch}: 1 chunk, {len(chunk.segments)} segs, "
              f"all {len(gold['stories'][key]['labeled'])} gold line_ids present")
    ok = planned <= MAX_CALLS
    print(f"[preflight] gold sha OK ({sha[:12]}) · planned_calls={planned}/{MAX_CALLS} => PASS={ok}")
    return ok


def _rows(chunk2):
    return [{"line_id": s.line_id, "kind": s.kind, "text": s.text,
             "speaker": getattr(s, "speaker", ""), "addressee": getattr(s, "addressee", ""),
             "scene_register": getattr(s, "scene_register", "")} for s in chunk2.segments]


def run():
    if not preflight():
        sys.exit(2)
    print(f"\n[RUN] holdout GPU — model={MODEL}, budget <= {MAX_CALLS} calls")
    calls = 0
    t0 = time.monotonic()
    out = {"model": MODEL, "gold_sha256": json.loads(GOLD.read_text())["gold_sha256"],
           "stories": {}}
    for key in hf.HOLD_SRC:
        ch, chunk = _one_chunk(key)
        src = _slice(*hf.HOLD_SRC[key])
        arms = {}
        for arm, ctx in (("A0", _a0_context(key)), ("A1", _a1_context(key, ch, src))):
            if calls >= MAX_CALLS:
                print(f"[STOP] MAX_CALLS={MAX_CALLS}")
                break
            calls += 1
            tc = time.monotonic()
            res = run_resolver(chunk, ctx, OLLAMA_URL, model=MODEL,
                               current_chapter=ch, num_ctx=8192, timeout=180)
            dt = time.monotonic() - tc
            arms[arm] = _rows(apply_resolution_to_chunk(chunk, res))
            print(f"[CALL {calls}/{MAX_CALLS}] {key} {arm} segs={len(arms[arm])} {dt:.1f}s")
        out["stories"][key] = {"chapter": ch, "A0": arms.get("A0", []), "A1": arms.get("A1", [])}
    out["wall_time_s"] = round(time.monotonic() - t0, 1)
    out["resolver_calls"] = calls
    PRED.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[DONE] calls={calls} wall={out['wall_time_s']}s → {PRED}")


def _score_arm(story, segs, gold, canon):
    by = {s["line_id"]: s for s in segs}
    sh = st = ah = at = jh = jt = 0
    per_phen = {}
    for lid, g in gold["stories"][story]["labeled"].items():
        gs = canon(story, g["speaker"]); ga = canon(story, g["addressee"])
        ps = canon(story, by.get(lid, {}).get("speaker", "")); pa = canon(story, by.get(lid, {}).get("addressee", ""))
        spk_det = gs not in _SKIP_SPK; adr_det = ga not in _SKIP_ADR
        ok_s = (ps == gs); ok_a = (pa == ga)
        if spk_det:
            st += 1; sh += ok_s
        if adr_det:
            at += 1; ah += ok_a
        if spk_det and adr_det:
            jt += 1; jh += (ok_s and ok_a)
        ph = g["phenomenon"].split("+")[0]
        per_phen.setdefault(ph, {"spk_ok": 0, "spk_n": 0})
        if spk_det:
            per_phen[ph]["spk_n"] += 1; per_phen[ph]["spk_ok"] += ok_s
    return {"speaker_acc": round(sh / st, 3) if st else None, "speaker_n": st,
            "addressee_acc": round(ah / at, 3) if at else None, "addressee_n": at,
            "joint_acc": round(jh / jt, 3) if jt else None, "joint_n": jt,
            "per_phenomenon_speaker": per_phen}


def score():
    canon = _canon_fn()
    gold = json.loads(GOLD.read_text(encoding="utf-8"))
    pred = json.loads(PRED.read_text(encoding="utf-8"))
    assert pred["gold_sha256"] == gold["gold_sha256"], "predictions ran against a different gold"
    out = {"_note": "Independent holdout, gold frozen before inference (sha256-verified). A2 = "
           "deterministic validator over A1. Resolver attribution metrics, NOT chapter quality.",
           "gold_sha256": gold["gold_sha256"], "resolver_calls": pred.get("resolver_calls"),
           "wall_time_s": pred.get("wall_time_s"), "stories": {}}
    for story in hf.HOLD_SRC:
        a0 = pred["stories"][story]["A0"]; a1 = pred["stories"][story]["A1"]
        a2 = validate_segments(a1, POV_NAMES[story], POV[story], CANDIDATES[story], enabled=True)["segments"]
        A0 = _score_arm(story, a0, gold, canon)
        A1 = _score_arm(story, a1, gold, canon)
        A2 = _score_arm(story, a2, gold, canon)
        d = lambda x, y, k: (None if A0 is None or x[k] is None or y[k] is None else round(y[k] - x[k], 3))
        out["stories"][story] = {
            "A0_baseline": A0, "A1_identity": A1, "A2_plus_validator": A2,
            "context_uplift_A1_minus_A0": {k: d(A0, A1, k) for k in ("speaker_acc", "addressee_acc", "joint_acc")},
            "validator_uplift_A2_minus_A1": {k: d(A1, A2, k) for k in ("speaker_acc", "addressee_acc", "joint_acc")},
        }
    (RD / "holdout_scores.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    for story, s in out["stories"].items():
        print(f"\n[{story}] calls={out['resolver_calls']} wall={out['wall_time_s']}s")
        for arm in ("A0_baseline", "A1_identity", "A2_plus_validator"):
            a = s[arm]
            print(f"   {arm:20s} speaker={a['speaker_acc']}({a['speaker_n']}) "
                  f"addressee={a['addressee_acc']}({a['addressee_n']}) joint={a['joint_acc']}({a['joint_n']})")
        print(f"   context uplift A1−A0: {s['context_uplift_A1_minus_A0']}")
        print(f"   validator uplift A2−A1: {s['validator_uplift_A2_minus_A1']}")
        print(f"   per-phenomenon (A2 speaker): {s['A2_plus_validator']['per_phenomenon_speaker']}")
    print(f"\n[WROTE] {RD/'holdout_scores.json'}")


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "preflight"
    {"preflight": lambda: print("PASS" if preflight() else "FAIL"),
     "run": run, "score": score}[mode]()
