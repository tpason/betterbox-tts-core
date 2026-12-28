#!/usr/bin/env python3
"""TP P1-Alpha — Polish Integrity benchmark (isolated, DB-safe, no writes).

Runs the real novel pipeline on the Phase-0 anchor chapters across profiles:
  A  translate-only            (skip_polish=True)
  B  current polish            (defaults)
  C  conservative-register     (POLISH_CONSERVATIVE_REGISTER=1)
  D  conservative + delta guard (POLISH_CONSERVATIVE_REGISTER=1 + POLISH_SEMANTIC_DELTA_GUARD=1)

Primary metric is the POLISH DELTA (translated→polished within the same run) from
polish_integrity_metrics — i.e. what polish changed relative to its own input, the same
methodology as the Phase-0 evidence. Also records absolute anchor counts, a fluency proxy
(EN residue + length ratio), and wall time. Reads raw/char-map/context from the DB only;
never writes DB, never enqueues, never saves chapter files.

Usage:
  PYTHONPATH=. viterbox/venv/bin/python scripts/story_pipeline/tp_polish_integrity_benchmark.py \
    --profiles A,B,C --out .agent/TP_P1A_BENCHMARK_RAW.json [--max-chunks N] [--anchors soldier_ch1,...]
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = Path(__file__).resolve().parent
for p in (str(ROOT), str(SCRIPT_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from story_db.story_pipeline_db import repository as repo  # noqa: E402
from novel_translation.pipeline import PipelineConfig, translate_chapter  # noqa: E402
from novel_translation.context import load_story_context  # noqa: E402
from novel_translation.segmenter import segment_text, reconstruct_text  # noqa: E402
from novel_translation.polisher import run_polisher  # noqa: E402
from novel_translation_adapter import (  # noqa: E402
    fetch_context_tail,
    find_memory_dir,
    load_char_map_raw,
)
from polish_integrity_metrics import count_may_pronoun, count_word, score_polish_delta  # noqa: E402
from polish_delta_guard import apply_semantic_delta_guard  # noqa: E402

# Phase-0 anchors (UUIDs resolved from DB 2026-12-22; see TP_P0_ORACLE_BENCHMARK.md).
ANCHORS: dict[str, dict] = {
    "soldier_ch1": {
        "story_id": "0f3e3695-cb82-4e51-bc60-9d766c206f4e",
        "genre": "western_fantasy", "raw_language": "en", "chapter_number": 1,
        "note": "3rd→1st person family-reference flip",
    },
    "soldier_ch6": {
        "story_id": "0f3e3695-cb82-4e51-bc60-9d766c206f4e",
        "genre": "western_fantasy", "raw_language": "en", "chapter_number": 6,
        "note": "friendly 'bạn' erased, 'mày' forced (Ben→Edward)",
    },
    "regressor_ch2": {
        "story_id": "1a1af87a-e85e-476f-87b7-1aeac2dadb1d",
        "genre": "korean_cultivation", "raw_language": "en", "chapter_number": 2,
        "note": "1st-person narrator roughened tôi→tao",
    },
}

PROFILES: dict[str, dict] = {
    "A": {"skip_polish": True, "env": {}, "desc": "translate-only"},
    "B": {"skip_polish": False, "env": {}, "desc": "current polish"},
    "C": {"skip_polish": False, "env": {"POLISH_CONSERVATIVE_REGISTER": "1"},
          "desc": "conservative-register"},
    "D": {"skip_polish": False,
          "env": {"POLISH_CONSERVATIVE_REGISTER": "1", "POLISH_SEMANTIC_DELTA_GUARD": "1"},
          "desc": "conservative + delta guard"},
}

_CONSERVATIVE_ENV_KEYS = ("POLISH_CONSERVATIVE_REGISTER", "POLISH_SEMANTIC_DELTA_GUARD")


@contextlib.contextmanager
def _scoped_env(env: dict[str, str]):
    saved = {k: os.environ.get(k) for k in _CONSERVATIVE_ENV_KEYS}
    try:
        for k in _CONSERVATIVE_ENV_KEYS:
            os.environ.pop(k, None)
        for k, v in env.items():
            os.environ[k] = v
        yield
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def _fluency_proxy(text: str) -> dict:
    """Cheap, deterministic fluency signals (not a grader)."""
    import re

    words = re.findall(r"[A-Za-z]{3,}", text or "")
    # ASCII-only alphabetic tokens of len>=4 are likely untranslated EN residue (names aside).
    en_residue = [w for w in words if len(w) >= 4 and w.lower() not in {"html", "mana"}]
    return {"char_len": len(text or ""), "en_residue_tokens": len(en_residue)}


def _anchor_counts(text: str) -> dict:
    return {
        "toi": count_word(text, "tôi"),
        "tao": count_word(text, "tao"),
        "ban": count_word(text, "bạn"),
        "cau": count_word(text, "cậu"),
        "may": count_may_pronoun(text),
    }


def run_profile(anchor_key: str, anchor: dict, profile_key: str, profile: dict,
                *, max_chunks: int, ollama_url: str) -> dict:
    story_id = anchor["story_id"]
    chapter_number = anchor["chapter_number"]
    row = repo.get_chapter_by_story_number(story_id, chapter_number)
    raw = str((row or {}).get("raw_text_content") or "")
    if not raw.strip():
        return {"anchor": anchor_key, "profile": profile_key, "error": "no raw_text_content"}

    story = repo.get_story_by_id(story_id)
    title = str(story.get("title") or "")
    import re as _re
    slug = _re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-") or story_id
    char_map_raw = load_char_map_raw(story_id)
    memory_dir = find_memory_dir(story_id, slug, story_title=title)
    context_tail = fetch_context_tail(story_id, chapter_number)

    cfg = PipelineConfig(
        ollama_url=ollama_url,
        model="qwen3:14b",
        translate_model="qwen3:14b",
        polish_model="qwen3:14b",
        source_language=anchor["raw_language"],
        skip_polish=bool(profile["skip_polish"]),
        max_chunks=int(max_chunks or 0),
    )

    t0 = time.monotonic()
    err = ""
    translated = polished = ""
    with _scoped_env(profile["env"]):
        try:
            res = translate_chapter(
                source_text=raw, story_id=story_id, slug=slug, genre=anchor["genre"],
                chapter_number=chapter_number, memory_dir=memory_dir,
                char_map_raw=char_map_raw, cfg=cfg, context_tail=context_tail,
            )
            translated = res.translated_text or ""
            polished = res.polished_text or ""
        except Exception as exc:  # noqa: BLE001
            err = f"{type(exc).__name__}: {exc}"
    wall = round(time.monotonic() - t0, 1)

    out_text = translated if profile["skip_polish"] else polished
    delta = None
    if not profile["skip_polish"] and translated and polished:
        delta = score_polish_delta(translated, polished)
        delta = {
            "flags": delta.flags,                           # v1 detector
            "suspicious_signals": delta.suspicious_signals,  # v2 detector (independent)
            "tao_introduced": delta.tao_introduced,
            "toi_reduced": delta.toi_reduced,
            "ban_erased": delta.ban_erased,
            "cau_erased": delta.cau_erased,
            "may_introduced": delta.may_introduced,
            "person_flip_3to1": delta.person_flip_3to1,
        }
    return {
        "anchor": anchor_key,
        "profile": profile_key,
        "profile_desc": profile["desc"],
        "genre": anchor["genre"],
        "chapter_number": chapter_number,
        "env": profile["env"],
        "wall_s": wall,
        "error": err,
        "raw_char_len": len(raw),
        "translated_counts": _anchor_counts(translated),
        "polished_counts": _anchor_counts(polished),
        "output_counts": _anchor_counts(out_text),
        "polish_delta": delta,
        "fluency": _fluency_proxy(out_text),
        "translated_len": len(translated),
        "polished_len": len(polished),
    }


def _load_anchor_inputs(anchor: dict) -> dict:
    story_id = anchor["story_id"]
    chapter_number = anchor["chapter_number"]
    row = repo.get_chapter_by_story_number(story_id, chapter_number)
    raw = str((row or {}).get("raw_text_content") or "")
    story = repo.get_story_by_id(story_id)
    title = str(story.get("title") or "")
    import re as _re
    slug = _re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-") or story_id
    return {
        "story_id": story_id, "chapter_number": chapter_number, "raw": raw, "slug": slug,
        "title": title, "char_map_raw": load_char_map_raw(story_id),
        "memory_dir": find_memory_dir(story_id, slug, story_title=title),
        "context_tail": fetch_context_tail(story_id, chapter_number),
    }


def run_frozen(anchor_key: str, anchor: dict, profile_keys: list[str],
               *, ollama_url: str, chunk_size: int = 1800, dump_text: bool = False) -> list[dict]:
    """Controlled B/C/D on ONE frozen translated snapshot — isolates the POLISHER stage.

    Translate is run once with the flag OFF (so translate is held constant); the same
    translated lines + context + chunks are then re-polished under each profile's env.
    This removes the confound that POLISH_CONSERVATIVE_REGISTER also changes translate."""
    inp = _load_anchor_inputs(anchor)
    if not inp["raw"].strip():
        return [{"anchor": anchor_key, "mode": "frozen", "error": "no raw_text_content"}]
    chapter_id = f"chapter_{inp['chapter_number']:04d}"

    # Deterministic context + chunks (match translate_chapter's segmentation).
    ctx = load_story_context(story_id=inp["story_id"], slug=inp["slug"], genre=anchor["genre"],
                             memory_dir=inp["memory_dir"], char_map_raw=inp["char_map_raw"])
    surface_to_key: dict[str, str] = {}
    for c in ctx.characters:
        for surface in c.all_surfaces:
            if surface:
                surface_to_key[surface] = c.key
    chunks = segment_text(text=inp["raw"], chapter_id=chapter_id,
                          character_surface_to_key=surface_to_key,
                          context_tail=inp["context_tail"], max_chars=chunk_size)
    segment_kinds = {seg.line_id: seg.kind for ch in chunks for seg in ch.segments}

    # One flag-OFF translate pass → frozen translated lines per chunk.
    with _scoped_env({}):
        cfg = PipelineConfig(ollama_url=ollama_url, model="qwen3:14b", translate_model="qwen3:14b",
                             polish_model="qwen3:14b", source_language=anchor["raw_language"],
                             skip_polish=True, chunk_size=chunk_size)
        t0 = time.monotonic()
        resA = translate_chapter(source_text=inp["raw"], story_id=inp["story_id"], slug=inp["slug"],
                                 genre=anchor["genre"], chapter_number=inp["chapter_number"],
                                 memory_dir=inp["memory_dir"], char_map_raw=inp["char_map_raw"],
                                 cfg=cfg, context_tail=inp["context_tail"])
    frozen_wall = round(time.monotonic() - t0, 1)
    frozen_lines = [list(cr.translation.get("lines") or []) for cr in resA.chunk_results]
    if len(frozen_lines) != len(chunks):
        return [{"anchor": anchor_key, "mode": "frozen",
                 "error": f"chunk/result mismatch ({len(chunks)} vs {len(frozen_lines)}) — split/merge"}]
    all_frozen = [ln for group in frozen_lines for ln in group]
    frozen_text = reconstruct_text(all_frozen, segment_kinds=segment_kinds)

    out = []
    for p_key in profile_keys:
        profile = PROFILES[p_key]
        t1 = time.monotonic()
        err = ""
        polished_lines_all: list[dict] = []
        guard_counts = None
        with _scoped_env(profile["env"]):
            try:
                for chunk, flines in zip(chunks, frozen_lines):
                    pl, _pw = run_polisher(chunk=chunk, translation_lines=flines, ctx=ctx,
                                           ollama_url=ollama_url, model="qwen3:14b",
                                           timeout=600, num_ctx=16384)
                    polished_lines_all.extend(pl)
                polished_text = reconstruct_text(polished_lines_all, segment_kinds=segment_kinds)
                if p_key == "D":
                    polished_text, grep = apply_semantic_delta_guard(frozen_text, polished_text)
                    guard_counts = grep.verdict_counts()
            except Exception as exc:  # noqa: BLE001
                err = f"{type(exc).__name__}: {exc}"
                polished_text = ""
                if p_key == "D":
                    guard_counts = {"outcome": "GUARD_ERROR"}
        wall = round(time.monotonic() - t1, 1)
        delta = None
        if polished_text:
            dd = score_polish_delta(frozen_text, polished_text)
            delta = {"flags": dd.flags, "suspicious_signals": dd.suspicious_signals,
                     "tao_introduced": dd.tao_introduced,
                     "toi_reduced": dd.toi_reduced, "ban_erased": dd.ban_erased,
                     "cau_erased": dd.cau_erased, "may_introduced": dd.may_introduced,
                     "person_flip_3to1": dd.person_flip_3to1}
        r = {"anchor": anchor_key, "mode": "frozen", "profile": p_key,
             "profile_desc": profile["desc"], "genre": anchor["genre"],
             "env": profile["env"], "wall_s": wall, "frozen_translate_wall_s": frozen_wall,
             "error": err, "frozen_counts": _anchor_counts(frozen_text),
             "polished_counts": _anchor_counts(polished_text),
             "polish_delta": delta, "guard": guard_counts,
             "fluency": _fluency_proxy(polished_text),
             "frozen_len": len(frozen_text), "polished_len": len(polished_text)}
        if dump_text:
            r["frozen_text"] = frozen_text
            r["polished_text"] = polished_text
        d = r["polish_delta"]
        print(f"[FROZEN] {anchor_key}/{p_key} wall={wall}s err={err or '-'} "
              f"flags={(d or {}).get('flags') if d else 'n/a'} guard={guard_counts}", flush=True)
        out.append(r)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", default="pipeline", choices=["pipeline", "frozen"],
                    help="pipeline = full A/B/C/D end-to-end; frozen = polish-only on one frozen "
                         "translated snapshot (isolates the polisher stage)")
    ap.add_argument("--profiles", default="A,B,C")
    ap.add_argument("--anchors", default=",".join(ANCHORS))
    ap.add_argument("--out", default=".agent/TP_P1A_BENCHMARK_RAW.json")
    ap.add_argument("--max-chunks", type=int, default=0, help="0 = whole chapter")
    ap.add_argument("--ollama-url", default="http://127.0.0.1:11434")
    ap.add_argument("--dump-text", action="store_true",
                    help="frozen mode: include frozen_text (before) + polished_text (after) in each "
                         "record so the quality report can quote real before/after passages")
    args = ap.parse_args()

    profiles = [p.strip() for p in args.profiles.split(",") if p.strip()]
    anchors = [a.strip() for a in args.anchors.split(",") if a.strip()]
    results = []

    if args.mode == "frozen":
        for a_key in anchors:
            rows = run_frozen(a_key, ANCHORS[a_key], profiles, ollama_url=args.ollama_url,
                              dump_text=args.dump_text)
            results.extend(rows)
            outp = Path(args.out)
            outp.parent.mkdir(parents=True, exist_ok=True)
            outp.write_text(json.dumps({"mode": "frozen", "results": results},
                                       ensure_ascii=False, indent=2))
        print(f"[WROTE] {args.out} ({len(results)} frozen runs)", flush=True)
        return 0

    for a_key in anchors:
        anchor = ANCHORS[a_key]
        for p_key in profiles:
            profile = PROFILES[p_key]
            print(f"[RUN] anchor={a_key} profile={p_key} ({profile['desc']}) ...", flush=True)
            r = run_profile(a_key, anchor, p_key, profile,
                            max_chunks=args.max_chunks, ollama_url=args.ollama_url)
            d = r.get("polish_delta")
            print(f"[DONE] {a_key}/{p_key} wall={r.get('wall_s')}s err={r.get('error') or '-'} "
                  f"delta_flags={(d or {}).get('flags') if d else 'n/a'} "
                  f"out_counts={r.get('output_counts')}", flush=True)
            results.append(r)
            outp = Path(args.out)
            outp.parent.mkdir(parents=True, exist_ok=True)
            outp.write_text(json.dumps({"results": results}, ensure_ascii=False, indent=2))
    print(f"[WROTE] {args.out} ({len(results)} runs)", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
