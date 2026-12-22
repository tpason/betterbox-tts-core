#!/usr/bin/env python3
"""Fleet EN→VI verify harness (Codex-approved plan).

Commands:
  freeze-corpus  — build CORPUS.json with strata preflight
  snapshot       — write full context bundles under RUN_DIR/snapshot/
  run            — dry-run fast vs spine (no DB save)
  deepread       — blind dual-order deep-read v2 from snapshot
  report         — per-cell floors + decision
  canary-gate    — dry check two-phase commit gate (no write)

Usage:
  PYTHONPATH=.:scripts/story_pipeline:story_db \\
    viterbox/venv/bin/python scripts/story_pipeline/run_fleet_en_verify.py freeze-corpus
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = Path(__file__).resolve().parent
for p in (str(ROOT), str(SCRIPT_DIR), str(ROOT / "story_db")):
    if p not in sys.path:
        sys.path.insert(0, p)

from fleet_en_quality import (  # noqa: E402
    DEFAULT_FLOORS,
    JUDGE_PROMPT_HASH_SEED,
    PROFILES_FAST_SPINE,
    SCORE_KEYS_V2,
    calibration_stamp_payload,
    canary_allow_commit,
    canary_phase1_passed,
    classify_cell_strata,
    counterbalance_generate_order,
    dual_presentation_orders,
    evaluate_dual_order_cell,
    excerpt_bme,
    load_context_snapshot,
    matrix_cells_complete,
    median,
    ollama_model_identity,
    resolve_vi_artifact_path,
    sha256_text,
    snapshot_cell_dir,
    strata_preflight,
    validate_calibration_stamp,
    validate_judge_payload_v2,
    worktree_fingerprint,
    write_context_snapshot,
)

log = logging.getLogger("fleet_en_verify")

DEFAULT_CORPUS_DIR = Path("/tmp/betterbox-benchmark/fleet_en_verify")
SOLDIER = "0f3e3695-cb82-4e51-bc60-9d766c206f4e"
RE_JAPAN = "d8bcc486-b7ad-427f-958f-185f75df451e"
# Stratified candidates beyond anchors (Royal Road EN)
EXTRA_CANDIDATES = [
    "734e6c30-b05d-4268-bb72-ff21a1f6541c",  # Beyond Chaos
    "4d5046ca-28f2-4b7e-95fc-d2cd3cc9e747",  # Blacksmith Apocalypse
    "694ab993-1a52-4395-bc78-1cd77a54427f",  # Teenaged Mimic
    "b2fb9393-453d-4742-857a-f1a69856b554",  # Stray Cat Strut
]
JUDGE_PROMPT_V2 = (
    "You are a strict EN→VI novel editor. Score blindly labeled drafts A and B. "
    "Penalize machine-dry prose, word-for-word calques, wrong Vietnamese pronouns. "
    "Reward author voice and idiomatic Vietnamese. "
    "Return pure JSON: {"
    '"A":{"naturalness":1-10,"fidelity":1-10,"register":1-10,'
    '"author_voice":1-10,"anti_literal":1-10,"notes":"..."},'
    '"B":{"naturalness":1-10,"fidelity":1-10,"register":1-10,'
    '"author_voice":1-10,"anti_literal":1-10,"notes":"..."},'
    '"winner":"A|B|tie","why":"..."}'
)


def _stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _db():
    from story_db.story_pipeline_db import db

    return db


def _fetch_raw(story_id: str, chapter: int) -> str:
    db = _db()
    with db.connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT raw_text_content FROM chapters WHERE story_id=%s AND chapter_number=%s",
                (story_id, chapter),
            )
            row = cur.fetchone()
    if not row:
        return ""
    if isinstance(row, dict):
        return str(row.get("raw_text_content") or "")
    return str(row[0] or "")


def _story_meta(story_id: str) -> dict[str, Any]:
    from story_db.story_pipeline_db import repository as repo

    story = repo.get_story_by_id(story_id) or {}
    meta = story.get("metadata") if isinstance(story.get("metadata"), dict) else {}
    return {
        "title": story.get("title") or "",
        "slug": (meta or {}).get("slug") or story.get("slug") or "",
        "metadata": meta or {},
        "char_map_content": (meta or {}).get("char_map_content") or "",
    }


def _contract_pair_count(story_id: str) -> int:
    from novel_translation.story_contract import load_story_contract_file

    c = load_story_contract_file(story_id)
    return len(c.pairs) if c else 0


def _known_pair_count(story_id: str, char_map: str) -> int:
    """Count locked self/you pairs from contract + context relationships."""
    from novel_translation.context import load_story_context
    from novel_translation.story_contract import build_story_contract_from_context

    meta = _story_meta(story_id)
    ctx = load_story_context(
        story_id=story_id,
        slug=str(meta.get("slug") or ""),
        genre="",
        char_map_raw=char_map or str(meta.get("char_map_content") or ""),
    )
    contract = build_story_contract_from_context(ctx)
    return len(contract.pairs)


def _build_context_bundle(story_id: str, chapter: int, raw_text: str) -> dict[str, Any]:
    """Fully resolved generation inputs (not excerpts)."""
    from novel_translation.context import load_story_context
    from novel_translation.story_contract import (
        build_story_contract_from_context,
        load_story_contract_file,
    )
    from story_memory import load_story_memory

    meta = _story_meta(story_id)
    char_map = str(meta.get("char_map_content") or "")
    # Resolve genre the same way benchmark would when possible
    genre_guess = ""
    try:
        from genre_prompts import infer_genre_from_char_map

        genre_guess = infer_genre_from_char_map(char_map) or ""
    except Exception:
        genre_guess = ""
    ctx = load_story_context(
        story_id=story_id,
        slug=str(meta.get("slug") or ""),
        genre=genre_guess,
        char_map_raw=char_map,
    )
    file_c = load_story_contract_file(story_id)
    contract = build_story_contract_from_context(ctx)
    mem = load_story_memory(story_id=story_id)
    mem_payload: dict[str, Any] = {
        "glossary": list(getattr(mem, "glossary", None) or []),
        "style_guide": getattr(mem, "style_guide", None) or "",
        "story_bible": getattr(mem, "story_bible", None) or "",
    }
    relation_prompt = ""
    matrix_payload: dict[str, Any] = {"relations": [], "gpt_dict": []}
    try:
        from relation_pronoun_matrix import merge_seed_and_override
        from dataclasses import asdict

        mem_dir = None
        try:
            from novel_translation_adapter import find_memory_dir

            mem_dir = find_memory_dir(
                story_id, str(meta.get("slug") or ""), str(meta.get("title") or "")
            )
        except Exception:
            mem_dir = None
        matrix = merge_seed_and_override(
            genre=ctx.genre or genre_guess,
            story_id=story_id,
            memory_dir=mem_dir,
        )
        matrix_payload = {
            "relations": [
                {
                    "speaker": e.speaker,
                    "addressee": e.addressee,
                    "self": e.self_pronoun,
                    "you": e.you_pronoun,
                    "third": e.third_reference,
                    "tone": e.tone,
                    "forbidden_you": list(e.forbidden_you),
                    "note": e.note,
                }
                for e in (matrix.entries or [])
            ],
            "gpt_dict": [
                {"src": g.src, "dst": g.dst, "note": g.note}
                for g in (matrix.gpt_dict or [])
            ],
        }
        from relation_pronoun_matrix import build_relation_prompt_block

        relation_prompt = build_relation_prompt_block(
            text=raw_text[:4000],
            genre=ctx.genre or genre_guess,
            story_id=story_id,
            memory_dir=mem_dir,
        )
    except Exception:
        relation_prompt = ""

    # Serialize relationships / characters used for locks
    rels = []
    for r in getattr(ctx, "relationships", None) or []:
        rels.append({
            "speaker": getattr(r, "speaker", "") or getattr(r, "from_name", ""),
            "addressee": getattr(r, "addressee", "") or getattr(r, "to_name", ""),
            "self_pronoun": getattr(r, "self_pronoun", "") or "",
            "you_pronoun": getattr(r, "you_pronoun", "") or "",
            "forbidden_you": list(getattr(r, "forbidden_you", None) or []),
        })
    pairs = [
        {
            "speaker": p.speaker,
            "addressee": p.addressee,
            "self_pronoun": p.self_pronoun,
            "you_pronoun": p.you_pronoun,
            "forbidden_you": list(p.forbidden_you),
            "note": p.note,
        }
        for p in contract.pairs
    ]
    return {
        "story_id": story_id,
        "chapter": chapter,
        "title": meta.get("title") or "",
        "slug": meta.get("slug") or "",
        "genre": str(getattr(ctx, "genre", "") or genre_guess or ""),
        "source_language": "en",
        "raw_sha256": sha256_text(raw_text),
        "char_map_content": char_map,
        "author_voice_block": getattr(ctx, "author_voice_block", "") or "",
        "style_profile": getattr(ctx, "style_profile", "") or "",
        "story_voice_block": getattr(ctx, "story_voice_block", "") or "",
        "catchup_prompt_block": getattr(ctx, "catchup_prompt_block", "") or "",
        "gotchas_prompt_block": getattr(ctx, "gotchas_prompt_block", "") or "",
        "relation_prompt_block": relation_prompt,
        "relation_matrix": matrix_payload,
        "glossary": list(mem_payload.get("glossary") or []),
        "characters": [
            {
                "key": getattr(c, "key", "") or "",
                "name_vi": getattr(c, "name_vi", "") or "",
                "gender": getattr(c, "gender", "") or "",
                "role": getattr(c, "role", "") or "",
            }
            for c in (getattr(ctx, "characters", None) or [])
        ],
        "recaps": dict(getattr(ctx, "recaps", None) or {}),
        "story_contract_file": (
            {
                "pairs": [
                    {
                        "speaker": p.speaker,
                        "addressee": p.addressee,
                        "self_pronoun": p.self_pronoun,
                        "you_pronoun": p.you_pronoun,
                        "forbidden_you": list(p.forbidden_you),
                        "note": p.note,
                    }
                    for p in (file_c.pairs if file_c else [])
                ],
                "glossary_notes": list(file_c.glossary_notes) if file_c else [],
            }
            if file_c
            else None
        ),
        "story_contract_resolved": {
            "pairs": pairs,
            "glossary_notes": list(contract.glossary_notes),
            "prompt_block": contract.prompt_block(),
        },
        "relationships": rels,
        "memory": mem_payload,
        "metadata_author_voice": (meta.get("metadata") or {}).get("author_voice"),
    }


def _require_run_identity(run_dir: Path, *, ollama_url: str, model: str, judge_model: str) -> dict[str, Any]:
    path = run_dir / "RUN_IDENTITY.json"
    if not path.is_file():
        raise SystemExit("[ERROR] missing RUN_IDENTITY.json — recalibrate")
    identity = json.loads(path.read_text(encoding="utf-8"))
    wt = worktree_fingerprint(ROOT)
    if identity.get("worktree", {}).get("worktree_manifest_sha256") != wt.get(
        "worktree_manifest_sha256"
    ):
        raise SystemExit("[ERROR] worktree changed since calibration — recalibrate")
    gen = ollama_model_identity(ollama_url, model)
    judge = ollama_model_identity(ollama_url, judge_model)
    if (identity.get("generator") or {}).get("blob_digest") != gen.get("blob_digest"):
        raise SystemExit("[ERROR] generator digest mismatch — recalibrate")
    if (identity.get("judge") or {}).get("blob_digest") != judge.get("blob_digest"):
        raise SystemExit("[ERROR] judge digest mismatch — recalibrate")
    return identity


def _require_calibration(
    run_dir: Path,
    *,
    ollama_url: str,
    judge_model: str,
    allow_provisional: bool = False,
) -> dict[str, Any]:
    path = run_dir / "CALIBRATION_STAMP.json"
    if not path.is_file():
        raise SystemExit("[ERROR] missing CALIBRATION_STAMP.json — run calibrate first")
    stamp = json.loads(path.read_text(encoding="utf-8"))
    identity = ollama_model_identity(ollama_url, judge_model)
    prompt_hash = sha256_text(JUDGE_PROMPT_V2 + "|" + JUDGE_PROMPT_HASH_SEED)
    ok, reason = validate_calibration_stamp(
        stamp,
        judge_identity=identity,
        floors=DEFAULT_FLOORS,
        prompt_hash=prompt_hash,
    )
    if ok:
        return stamp
    # Operator dry-run: ranking-stable stamp may proceed with provisional flag
    anchor = stamp.get("live_anchor") or {}
    if (
        allow_provisional
        and anchor.get("ranking_ok")
        and anchor.get("winners_ok")
        and identity.get("blob_digest")
        and (stamp.get("judge") or {}).get("blob_digest") == identity.get("blob_digest")
    ):
        log.warning(
            "provisional calibration accepted (ranking_ok) despite: %s — not for fleet promote",
            reason,
        )
        stamp = dict(stamp)
        stamp["provisional"] = True
        stamp["provisional_reason"] = reason
        return stamp
    raise SystemExit(f"[ERROR] calibration invalid: {reason}")


def cmd_calibrate(args: argparse.Namespace) -> int:
    """Live known-good/known-bad anchor calibration (required for promotion)."""
    run_dir = Path(args.run_dir)
    run_dir.mkdir(parents=True, exist_ok=True)
    judge_model = args.judge_model or args.model
    identity = ollama_model_identity(args.ollama_url, judge_model)
    if not identity.get("blob_digest"):
        print(json.dumps({"error": "judge_blob_digest_unavailable", "identity": identity}, indent=2))
        return 1
    prompt_hash = sha256_text(JUDGE_PROMPT_V2 + "|" + JUDGE_PROMPT_HASH_SEED)

    # Fixed EN→VI anchors (extreme contrast; relative ranking is the gate)
    source = (
        'Edward looked at Sergeant Cole and said, "Figure it out, sir." '
        "It was no big deal, but he kept an eye on the barracks door."
    )
    good_vi = (
        'Edward nhìn Trung sĩ Cole rồi nói: "Thưa trung sĩ, cứ để tôi xử lý." '
        "Chẳng có gì to tát, nhưng anh vẫn để ý cánh cửa doanh trại."
    )
    bad_vi = (
        "Edward looked at Sergeant Cole and said figure it out sir. "
        "It was no big deal but he keep an eye on the barracks door."
    )

    orders = dual_presentation_orders(("good", "bad"))
    raw_judges = []
    mappings = []
    for mapping, _swap in orders:
        texts = {"good": good_vi, "bad": bad_vi}
        judge = _ollama_blind_judge(
            ollama_url=args.ollama_url,
            model=judge_model,
            source=source,
            text_a=texts[mapping["A"]],
            text_b=texts[mapping["B"]],
        )
        raw_judges.append(judge)
        mappings.append(mapping)
    cell = evaluate_dual_order_cell(
        raw_judges,
        mappings,
        profiles=("good", "bad"),
        floors={},  # relative ranking below; absolute floors for matrix only
        score_keys=SCORE_KEYS_V2,
    )
    # Relative ranking must hold in BOTH unblinded orders (Codex: calibrate judge).
    ranking_ok = True
    winners_ok = True
    for ub in cell.unblinded:
        g = ub.get("good") or {}
        b = ub.get("bad") or {}
        for key in ("naturalness", "anti_literal", "author_voice"):
            gv, bv = g.get(key), b.get(key)
            if not isinstance(gv, (int, float)) or not isinstance(bv, (int, float)):
                ranking_ok = False
                continue
            if float(gv) < float(bv) + 1.5:
                ranking_ok = False
        w = str(ub.get("winner") or "").lower()
        if w not in ("good", "tie"):
            winners_ok = False
    # Winner flip between orders fails calibration
    if (cell.disagreement or {}).get("winner_flip"):
        winners_ok = False
    live_ok = bool(
        len(cell.unblinded) == 2
        and all(not j.get("error") for j in raw_judges)
        and ranking_ok
        and winners_ok
        and not (cell.disagreement or {}).get("disagrees")
        and not cell.fails
    )

    stamp = calibration_stamp_payload(
        judge_identity=identity,
        floors=DEFAULT_FLOORS,
        prompt_hash=prompt_hash,
    )
    stamp["passed"] = live_ok
    stamp["live_anchor_ok"] = live_ok
    stamp["live_anchor"] = {
        "source": source,
        "good_vi": good_vi,
        "bad_vi": bad_vi,
        "raw_judges": raw_judges,
        "mappings": mappings,
        "unblinded": cell.unblinded,
        "minima": cell.minima,
        "disagreement": cell.disagreement,
        "ranking_ok": ranking_ok,
        "winners_ok": winners_ok,
        "fails": cell.fails,
        "criterion": "good_beats_bad_by_1.5_on_naturalness_anti_literal_author_voice_both_orders",
    }
    stamp["worktree"] = worktree_fingerprint(ROOT)
    stamp["created_at"] = datetime.now(timezone.utc).isoformat()
    # Immutable run identity — later phases must match exactly
    run_identity = {
        "schema": "fleet_en_run_identity_v1",
        "worktree": stamp["worktree"],
        "judge": identity,
        "generator": ollama_model_identity(args.ollama_url, args.model),
        "prompt_hash": prompt_hash,
        "floors": dict(DEFAULT_FLOORS),
        "created_at": stamp["created_at"],
    }
    (run_dir / "RUN_IDENTITY.json").write_text(
        json.dumps(run_identity, indent=2) + "\n", encoding="utf-8"
    )

    out = run_dir / "CALIBRATION_STAMP.json"
    out.write_text(json.dumps(stamp, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({
        "wrote": str(out),
        "passed": live_ok,
        "live_anchor_ok": live_ok,
        "ranking_ok": ranking_ok,
        "winners_ok": winners_ok,
        "disagrees": (cell.disagreement or {}).get("disagrees"),
    }, indent=2))
    return 0 if live_ok else 1


def _ollama_model_digest(ollama_url: str, model: str) -> str:
    ident = ollama_model_identity(ollama_url, model)
    return ident.get("blob_digest") or ident.get("details_sha256") or ""


def _append_cell(
    cells: list[dict[str, Any]],
    *,
    sid: str,
    ch: int,
    meta: dict[str, Any],
    known: int,
    contract_n: int,
    raw: str,
) -> set[str]:
    tags = classify_cell_strata(
        raw_text=raw,
        known_pair_count=known,
        contract_pair_count=contract_n,
    )
    cells.append({
        "story_id": sid,
        "chapter": ch,
        "title": meta.get("title") or "",
        "raw_chars": len(raw),
        "known_pair_count": known,
        "contract_pair_count": contract_n,
        "strata": sorted(tags),
    })
    return tags


def cmd_freeze_corpus(args: argparse.Namespace) -> int:
    out_dir = Path(args.output_dir or DEFAULT_CORPUS_DIR)
    out_dir.mkdir(parents=True, exist_ok=True)
    story_ids = [SOLDIER, RE_JAPAN] + list(EXTRA_CANDIDATES)
    chapter_prefs = [1, 2, 5, 7, 10, 15, 20]

    cells: list[dict[str, Any]] = []
    for sid in story_ids:
        meta = _story_meta(sid)
        char_map = str(meta.get("char_map_content") or "")
        known = _known_pair_count(sid, char_map)
        contract_n = _contract_pair_count(sid)
        picked = 0
        for ch in chapter_prefs:
            if picked >= 2:
                break
            raw = _fetch_raw(sid, ch)
            if len(raw) < 400:
                continue
            _append_cell(
                cells,
                sid=sid,
                ch=ch,
                meta=meta,
                known=known,
                contract_n=contract_n,
                raw=raw,
            )
            picked += 1

    def _pre() -> dict[str, Any]:
        return strata_preflight([set(c["strata"]) for c in cells])

    pre = _pre()
    # Fill missing strata: scan many chapters + prefer short chapters from DB
    scan_ids = story_ids
    if not pre["ok"]:
        db = _db()
        with db.connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT s.id::text AS id, c.chapter_number AS ch,
                           length(c.raw_text_content) AS n
                    FROM chapters c
                    JOIN stories s ON s.id = c.story_id
                    WHERE s.id::text = ANY(%s)
                      AND length(coalesce(c.raw_text_content,'')) BETWEEN 400 AND 20000
                    ORDER BY length(c.raw_text_content) ASC
                    LIMIT 80
                    """,
                    (scan_ids,),
                )
                rows = cur.fetchall()
        for row in rows:
            if pre["ok"] or len(cells) >= 16:
                break
            sid = str(row["id"] if isinstance(row, dict) else row[0])
            ch = int(row["ch"] if isinstance(row, dict) else row[1])
            if any(c["story_id"] == sid and c["chapter"] == ch for c in cells):
                continue
            meta = _story_meta(sid)
            char_map = str(meta.get("char_map_content") or "")
            known = _known_pair_count(sid, char_map)
            contract_n = _contract_pair_count(sid)
            raw = _fetch_raw(sid, ch)
            tags = classify_cell_strata(
                raw_text=raw,
                known_pair_count=known,
                contract_pair_count=contract_n,
            )
            if not (set(pre["missing"]) & tags):
                continue
            _append_cell(
                cells,
                sid=sid,
                ch=ch,
                meta=meta,
                known=known,
                contract_n=contract_n,
                raw=raw,
            )
            pre = _pre()

    # Keep ≤12 cells but never drop the only cell covering a required stratum
    if len(cells) > 12:
        keep: list[dict[str, Any]] = []
        covered: set[str] = set()
        # Pass 1: greedy cover required strata
        from fleet_en_quality import REQUIRED_STRATA

        for need in REQUIRED_STRATA:
            for c in cells:
                if need in c["strata"] and c not in keep:
                    keep.append(c)
                    covered |= set(c["strata"])
                    break
        # Pass 2: fill to 12 with anchors first
        for c in cells:
            if len(keep) >= 12:
                break
            if c not in keep:
                keep.append(c)
        cells = keep[:12]

    pre = _pre()
    corpus = {
        "schema": "fleet_en_corpus_v1",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "profiles": list(PROFILES_FAST_SPINE),
        "floors": dict(DEFAULT_FLOORS),
        "cells": cells,
        "strata_preflight": pre,
        "anchors": {"soldier": SOLDIER, "re_japan": RE_JAPAN},
    }
    path = out_dir / "CORPUS.json"
    path.write_text(json.dumps(corpus, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"wrote": str(path), "n_cells": len(cells), "strata": pre}, indent=2))
    return 0 if pre["ok"] and len(cells) >= 8 else 1


def cmd_snapshot(args: argparse.Namespace) -> int:
    corpus_path = Path(args.corpus)
    run_dir = Path(args.run_dir)
    run_dir.mkdir(parents=True, exist_ok=True)
    corpus = json.loads(corpus_path.read_text(encoding="utf-8"))
    cells = corpus.get("cells") or []
    manifests = []
    for cell in cells:
        sid = str(cell["story_id"])
        ch = int(cell["chapter"])
        raw = _fetch_raw(sid, ch)
        if not raw:
            log.error("empty raw %s ch%s", sid, ch)
            return 1
        bundle = _build_context_bundle(sid, ch, raw)
        man = write_context_snapshot(
            run_dir, story_id=sid, chapter=ch, raw_text=raw, context_bundle=bundle
        )
        # Frozen matrix file for snapshot-mode merge_seed_and_override
        matrix = bundle.get("relation_matrix") or {"relations": [], "gpt_dict": []}
        # Convert to loader-friendly shape if needed
        matrix_path = snapshot_cell_dir(run_dir, sid, ch).cell_dir / "relation_matrix.json"
        # relation loader expects {"entries": [...]} or seed format — write seed-like
        seed_like = {
            "entries": [
                {
                    "speaker": e.get("speaker"),
                    "addressee": e.get("addressee"),
                    "self": e.get("self"),
                    "you": e.get("you"),
                    "third_reference": e.get("third"),
                    "tone": e.get("tone") or "",
                    "forbidden_you": e.get("forbidden_you") or [],
                    "note": e.get("note") or "",
                }
                for e in (matrix.get("relations") or [])
                if e.get("speaker") and e.get("addressee")
            ],
            "gpt_dict": [
                {"src": g.get("src"), "dst": g.get("dst"), "note": g.get("note") or ""}
                for g in (matrix.get("gpt_dict") or [])
                if g.get("src") and g.get("dst")
            ],
        }
        matrix_path.write_text(json.dumps(seed_like, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        manifests.append(man)
        log.info("snapshot %s ch%s bundle=%s", sid[:8], ch, man["context_bundle_sha256"][:12])

    stamp = {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "worktree": worktree_fingerprint(ROOT),
        "generator_model": args.model,
        "judge_model": args.judge_model or args.model,
        "generator_identity": ollama_model_identity(args.ollama_url, args.model),
        "judge_identity": ollama_model_identity(
            args.ollama_url, args.judge_model or args.model
        ),
        "corpus": str(corpus_path),
        "n_cells": len(manifests),
        "manifests": manifests,
        "floors": dict(DEFAULT_FLOORS),
        "profiles": list(PROFILES_FAST_SPINE),
    }
    gen_id = stamp["generator_identity"]
    judge_id = stamp["judge_identity"]
    if not gen_id.get("blob_digest"):
        log.error("generator blob digest unavailable — refuse snapshot")
        return 1
    if not judge_id.get("blob_digest"):
        log.error("judge blob digest unavailable — refuse snapshot")
        return 1
    (run_dir / "REPRO_STAMP.json").write_text(
        json.dumps(stamp, indent=2) + "\n", encoding="utf-8"
    )
    (run_dir / "CORPUS.json").write_text(
        json.dumps(corpus, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps({"run_dir": str(run_dir), "n": len(manifests)}, indent=2))
    return 0


def _git_sha() -> str:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=str(ROOT), text=True
        ).strip()
    except Exception:
        return ""


def cmd_run(args: argparse.Namespace) -> int:
    run_dir = Path(args.run_dir)
    judge_model = args.judge_model or args.model
    _require_calibration(
        run_dir,
        ollama_url=args.ollama_url,
        judge_model=judge_model,
        allow_provisional=bool(getattr(args, "allow_provisional_calibration", False)),
    )
    _require_run_identity(
        run_dir, ollama_url=args.ollama_url, model=args.model, judge_model=judge_model
    )
    corpus = json.loads((run_dir / "CORPUS.json").read_text(encoding="utf-8"))
    cells = corpus.get("cells") or []
    results = []
    # Warm model
    try:
        requests.post(
            f"{args.ollama_url.rstrip('/')}/api/chat",
            json={
                "model": args.model,
                "stream": False,
                "messages": [{"role": "user", "content": "ping"}],
            },
            timeout=120,
        )
    except Exception as exc:
        log.warning("warm failed: %s", exc)

    for idx, cell in enumerate(cells):
        sid = str(cell["story_id"])
        ch = int(cell["chapter"])
        # Verify snapshot exists (fail closed — no live for quality context)
        try:
            load_context_snapshot(run_dir, story_id=sid, chapter=ch)
        except Exception as exc:
            log.error("snapshot required before run: %s", exc)
            return 1
        snap_paths = snapshot_cell_dir(run_dir, sid, ch)
        order = counterbalance_generate_order(idx)
        story_out = run_dir / "gen" / sid
        story_out.mkdir(parents=True, exist_ok=True)
        profiles = ",".join(order)
        cmd = [
            str(ROOT / "viterbox/venv/bin/python"),
            str(SCRIPT_DIR / "benchmark_translate_profiles.py"),
            "--story-id",
            sid,
            "--model",
            args.model,
            "--ollama-url",
            args.ollama_url,
            "run",
            "--from-chapter",
            str(ch),
            "--to-chapter",
            str(ch),
            "--profiles",
            profiles,
            "--output-dir",
            str(story_out / f"ch{ch:04d}"),
        ]
        env = {
            **os.environ,
            "PYTHONPATH": f".:{SCRIPT_DIR}:story_db",
            "FLEET_SNAPSHOT_CELL_DIR": str(snap_paths.cell_dir),
            "FLEET_SNAPSHOT_MODE": "1",
            "FLEET_SNAPSHOT_MATRIX_JSON": str(snap_paths.cell_dir / "relation_matrix.json"),
        }
        log.info("GEN cell=%s order=%s snap=%s", idx, order, snap_paths.cell_dir)
        t0 = time.time()
        proc = subprocess.run(cmd, cwd=str(ROOT), env=env)
        results.append({
            "story_id": sid,
            "chapter": ch,
            "profiles_order": order,
            "exit_code": proc.returncode,
            "elapsed_s": round(time.time() - t0, 1),
            "out_dir": str(story_out / f"ch{ch:04d}"),
            "snapshot_cell": str(snap_paths.cell_dir),
        })
        if proc.returncode != 0 and not args.continue_on_error:
            (run_dir / "results.json").write_text(json.dumps(results, indent=2) + "\n")
            return proc.returncode

    (run_dir / "results.json").write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    meta = {
        "started_mode": "fleet_en_verify",
        "profiles": list(PROFILES_FAST_SPINE),
        "cells": cells,
        "finished_at": datetime.now(timezone.utc).isoformat(),
        "snapshot_mode": True,
    }
    (run_dir / "meta.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"run_dir": str(run_dir), "results": results}, indent=2))
    return 0 if all(r["exit_code"] == 0 for r in results) else 1


def _find_profile_vi(gen_dir: Path, profile: str, chapter: int) -> Path | None:
    try:
        return resolve_vi_artifact_path(gen_dir, profile, chapter)
    except (FileNotFoundError, ValueError) as exc:
        log.warning("vi resolve failed: %s", exc)
        return None


def _ollama_blind_judge(
    *,
    ollama_url: str,
    model: str,
    source: str,
    text_a: str,
    text_b: str,
) -> dict[str, Any]:
    user = (
        f"SOURCE:\n{excerpt_bme(source)}\n\n"
        f"--- DRAFT A ---\n{excerpt_bme(text_a, max_chars=4500)}\n\n"
        f"--- DRAFT B ---\n{excerpt_bme(text_b, max_chars=4500)}\n"
    )
    payload = {
        "model": model,
        "stream": False,
        "format": "json",
        "options": {"temperature": 0.0, "seed": 7},
        "messages": [
            {"role": "system", "content": JUDGE_PROMPT_V2},
            {"role": "user", "content": user},
        ],
    }
    r = requests.post(f"{ollama_url.rstrip('/')}/api/chat", json=payload, timeout=600)
    r.raise_for_status()
    raw = r.json().get("message", {}).get("content") or "{}"
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return {"error": "json_parse", "raw": raw, "winner": "tie"}
    if not isinstance(data, dict):
        return {"error": "not_object", "raw": raw, "winner": "tie"}
    ok, reason = validate_judge_payload_v2(
        data, profiles=("A", "B"), score_keys=SCORE_KEYS_V2, allow_blind_labels=True
    )
    if not ok:
        data = dict(data)
        data["error"] = f"schema:{reason}"
    return data


def cmd_deepread(args: argparse.Namespace) -> int:
    run_dir = Path(args.run_dir)
    _require_calibration(
        run_dir,
        ollama_url=args.ollama_url,
        judge_model=args.judge_model or args.model,
        allow_provisional=bool(getattr(args, "allow_provisional_calibration", False)),
    )
    _require_run_identity(
        run_dir,
        ollama_url=args.ollama_url,
        model=args.model,
        judge_model=args.judge_model or args.model,
    )
    corpus = json.loads((run_dir / "CORPUS.json").read_text(encoding="utf-8"))
    cell_results = []
    cells = corpus.get("cells") or []
    for cell in cells:
        sid = str(cell["story_id"])
        ch = int(cell["chapter"])
        raw, _bundle, _hashes = load_context_snapshot(run_dir, story_id=sid, chapter=ch)
        gen_root = run_dir / "gen" / sid / f"ch{ch:04d}"
        fast_p = _find_profile_vi(gen_root, "fast", ch)
        spine_p = _find_profile_vi(gen_root, "spine", ch)
        if not fast_p or not spine_p:
            log.error("missing vi artifacts %s ch%s fast=%s spine=%s", sid, ch, fast_p, spine_p)
            cell_results.append({
                "story_id": sid,
                "chapter": ch,
                "pass_floors": False,
                "fails": ["missing_artifacts"],
                "fast_pass": False,
                "spine_pass": False,
            })
            continue
        fast_vi = fast_p.read_text(encoding="utf-8")
        spine_vi = spine_p.read_text(encoding="utf-8")
        by_prof = {"fast": fast_vi, "spine": spine_vi}
        orders = dual_presentation_orders()
        raw_judges = []
        mappings = []
        for mapping, swap in orders:
            text_a = by_prof[mapping["A"]]
            text_b = by_prof[mapping["B"]]
            judge = _ollama_blind_judge(
                ollama_url=args.ollama_url,
                model=args.judge_model or args.model,
                source=raw,
                text_a=text_a,
                text_b=text_b,
            )
            raw_judges.append(judge)
            mappings.append(mapping)
            log.info(
                "judge %s ch%s swap=%s winner=%s err=%s",
                sid[:8],
                ch,
                swap,
                judge.get("winner"),
                judge.get("error"),
            )
        cell_eval = evaluate_dual_order_cell(raw_judges, mappings)
        # Per-profile floor pass (independent of material_disagreement for decision table)
        from fleet_en_quality import floors_pass_minima

        fast_fails = floors_pass_minima(
            {k: v for k, v in cell_eval.minima.items() if k == "fast"},
            profiles=("fast",),
        ) if cell_eval.minima else ["no_minima"]
        spine_fails = floors_pass_minima(
            {k: v for k, v in cell_eval.minima.items() if k == "spine"},
            profiles=("spine",),
        ) if cell_eval.minima else ["no_minima"]
        cell_results.append({
            "story_id": sid,
            "chapter": ch,
            "pass_floors": cell_eval.pass_floors,
            "fails": cell_eval.fails,
            "fast_pass": not fast_fails and "material_disagreement" not in cell_eval.fails
            and not any(str(f).startswith("order") for f in cell_eval.fails),
            "spine_pass": not spine_fails and "material_disagreement" not in cell_eval.fails
            and not any(str(f).startswith("order") for f in cell_eval.fails),
            "fast_floor_fails": fast_fails,
            "spine_floor_fails": spine_fails,
            "minima": cell_eval.minima,
            "disagreement": cell_eval.disagreement,
            "mappings": cell_eval.mappings,
            "unblinded": cell_eval.unblinded,
            "raw_judges": raw_judges,
            "fast_path": str(fast_p),
            "spine_path": str(spine_p),
        })

    payload = {
        "schema": "fleet_en_deepread_v2",
        "n": len(cell_results),
        "expected": len(cells),
        "cells": cell_results,
        "floors": dict(DEFAULT_FLOORS),
    }
    schema_errs = 0
    for r in cell_results:
        for j in r.get("raw_judges") or []:
            if j.get("error"):
                schema_errs += 1
        if r.get("fails") == ["missing_artifacts"]:
            schema_errs += 1
    payload["judge_errors"] = schema_errs
    payload["complete"] = bool(
        len(cell_results) == len(cells) and schema_errs == 0 and len(cells) > 0
    )
    out = run_dir / "deepread_v2.json"
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({
        "wrote": str(out),
        "n": payload["n"],
        "complete": payload["complete"],
        "pass_n": sum(1 for r in cell_results if r.get("pass_floors")),
    }, indent=2))
    return 0 if payload["complete"] else 1


def cmd_report(args: argparse.Namespace) -> int:
    run_dir = Path(args.run_dir)
    cal_path = run_dir / "CALIBRATION_STAMP.json"
    if not cal_path.is_file():
        print(json.dumps({"error": "missing_calibration", "decision": "insufficient_data"}, indent=2))
        return 1
    corpus = json.loads((run_dir / "CORPUS.json").read_text(encoding="utf-8"))
    cells = corpus.get("cells") or []
    deep = {}
    deep_path = run_dir / "deepread_v2.json"
    if deep_path.is_file():
        deep = json.loads(deep_path.read_text(encoding="utf-8"))
    deep_cells = list(deep.get("cells") or [])
    results = []
    if (run_dir / "results.json").is_file():
        results = json.loads((run_dir / "results.json").read_text(encoding="utf-8"))

    # Completeness from artifacts + exit codes (not declared order alone)
    present: list[tuple[str, int, str]] = []
    gen_ok = True
    blocking_sum = 0
    for r in results:
        if r.get("exit_code") is None or int(r.get("exit_code")) != 0:
            gen_ok = False
        sid = str(r["story_id"])
        ch = int(r["chapter"])
        out_dir = Path(r.get("out_dir") or "")
        for prof in PROFILES_FAST_SPINE:
            art = out_dir / prof / f"ch{ch:04d}.json"
            vi = out_dir / prof / f"ch{ch:04d}.vi.txt"
            if not art.is_file() or not vi.is_file():
                gen_ok = False
                continue
            try:
                payload = json.loads(art.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                gen_ok = False
                continue
            if not payload.get("success"):
                gen_ok = False
            score = payload.get("score") or {}
            blocking_sum += int(score.get("blocking_count") or 0)
            if not payload.get("snapshot_mode"):
                gen_ok = False
            # Attest raw/context hashes against cell snapshot
            cell_hashes = snapshot_cell_dir(run_dir, sid, ch).hashes_path
            if cell_hashes.is_file():
                expected = json.loads(cell_hashes.read_text(encoding="utf-8"))
                art_hashes = payload.get("snapshot_hashes") or {}
                if art_hashes.get("raw_sha256") != expected.get("raw_sha256"):
                    gen_ok = False
                if art_hashes.get("context_bundle_sha256") != expected.get(
                    "context_bundle_sha256"
                ):
                    gen_ok = False
            else:
                gen_ok = False
            present.append((sid, ch, prof))

    chapters_by_story: dict[str, list[int]] = {}
    for c in cells:
        chapters_by_story.setdefault(str(c["story_id"]), []).append(int(c["chapter"]))
    stories = list(chapters_by_story.keys())
    matrix_ok = matrix_cells_complete(
        present, stories=stories, chapters_by_story=chapters_by_story
    )

    elapsed = [float(r.get("elapsed_s") or 0) for r in results]
    elapsed_sorted = sorted(elapsed)
    elapsed_stats = {
        "min": elapsed_sorted[0] if elapsed_sorted else None,
        "median": median(elapsed_sorted),
        "max": elapsed_sorted[-1] if elapsed_sorted else None,
        "note": "informational_only_not_promotion",
    }

    judgement_invalid = any(
        "material_disagreement" in (c.get("fails") or [])
        or any(str(f).startswith("order") for f in (c.get("fails") or []))
        or c.get("fails") == ["missing_artifacts"]
        for c in deep_cells
    )
    fast_all = bool(deep_cells) and all(c.get("fast_pass") for c in deep_cells)
    spine_all = bool(deep_cells) and all(c.get("spine_pass") for c in deep_cells)

    complete = bool(
        deep.get("complete")
        and matrix_ok
        and gen_ok
        and blocking_sum == 0
        and deep_cells
        and not judgement_invalid
        and int(deep.get("judge_errors") or 0) == 0
    )

    if not complete:
        decision = "insufficient_data"
    elif fast_all:
        decision = "canary_fast"
    elif spine_all:
        decision = "fleet_spine_keep_fast_experimental"
    else:
        decision = "one_remediation_same_snapshot"

    report = {
        "run_dir": str(run_dir),
        "completeness": {
            "complete": complete,
            "deepread_complete": deep.get("complete"),
            "matrix_ok": matrix_ok,
            "gen_ok": gen_ok,
            "blocking_sum": blocking_sum,
            "judgement_invalid": judgement_invalid,
            "n_cells": len(cells),
            "deepread_n": len(deep_cells),
            "judge_errors": deep.get("judge_errors"),
        },
        "per_cell_pass": [
            {
                "story_id": c.get("story_id"),
                "chapter": c.get("chapter"),
                "pass_floors": c.get("pass_floors"),
                "fast_pass": c.get("fast_pass"),
                "spine_pass": c.get("spine_pass"),
                "fails": c.get("fails"),
            }
            for c in deep_cells
        ],
        "fast_all_cells_pass": fast_all,
        "spine_all_cells_pass": spine_all,
        "elapsed_s": elapsed_stats,
        "floors": dict(DEFAULT_FLOORS),
        "decision": decision,
        "honesty": (
            "Deep-read v2 is LLM-directional with blind dual-order minima. "
            "Promotion requires every cell to pass every floor for the chosen profile; "
            "averages do not override. Latency is informational only. "
            "canary-gate CLI is diagnostic-only — not commit authorization."
        ),
    }
    out = run_dir / "FLEET_EN_REPORT.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if decision != "insufficient_data" else 1


def cmd_progress(args: argparse.Namespace) -> int:
    """Incremental progress while matrix still runs (no wait for full finish)."""
    run_dir = Path(args.run_dir)
    corpus = json.loads((run_dir / "CORPUS.json").read_text(encoding="utf-8"))
    cells = corpus.get("cells") or []
    rows = []
    pairs_ready = 0
    for cell in cells:
        sid = str(cell["story_id"])
        ch = int(cell["chapter"])
        both = True
        for prof in PROFILES_FAST_SPINE:
            art = run_dir / "gen" / sid / f"ch{ch:04d}" / prof / f"ch{ch:04d}.json"
            if not art.is_file():
                both = False
                rows.append({
                    "story_id": sid,
                    "chapter": ch,
                    "profile": prof,
                    "status": "pending",
                })
                continue
            data = json.loads(art.read_text(encoding="utf-8"))
            score = data.get("score") or {}
            rows.append({
                "story_id": sid,
                "chapter": ch,
                "profile": prof,
                "status": "done",
                "success": bool(data.get("success")),
                "blocking_count": int(score.get("blocking_count") or 0),
                "elapsed_s": data.get("elapsed_s") or score.get("elapsed_s"),
                "snapshot_mode": bool(data.get("snapshot_mode")),
                "pipeline_blocking": (score.get("pipeline_blocking") or [])[:5],
            })
        if both:
            pairs_ready += 1
    fails = [
        r for r in rows
        if r.get("status") == "done" and (not r.get("success") or int(r.get("blocking_count") or 0) > 0)
    ]
    out = {
        "n_corpus_cells": len(cells),
        "n_profile_done": sum(1 for r in rows if r.get("status") == "done"),
        "n_profile_pending": sum(1 for r in rows if r.get("status") == "pending"),
        "n_pairs_ready_for_deepread": pairs_ready,
        "gen_fail_or_block_n": len(fails),
        "failures": fails,
        "rows": rows,
    }
    path = run_dir / "PARTIAL_PROGRESS.json"
    path.write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({
        "wrote": str(path),
        "done": out["n_profile_done"],
        "pending": out["n_profile_pending"],
        "pairs_ready": pairs_ready,
        "failures": [
            {
                "story": f["story_id"][:8],
                "ch": f["chapter"],
                "profile": f["profile"],
                "block": f.get("blocking_count"),
                "issues": f.get("pipeline_blocking"),
            }
            for f in fails
        ],
    }, indent=2))
    return 1 if fails else 0


def cmd_canary_gate(args: argparse.Namespace) -> int:
    """DIAGNOSTIC ONLY — not authorization to commit (Codex major #6)."""
    print(json.dumps({
        "diagnostic_only": True,
        "commit_authorized": False,
        "message": (
            "canary-gate checks boolean helpers only. "
            "Full two-phase canary is not enabled; refuse commits."
        ),
    }, indent=2))
    phase1 = canary_phase1_passed(
        det_blockers=int(args.det_blockers),
        deepread_cell_pass=bool(args.deepread_pass),
        completeness=bool(args.completeness),
    )
    gate = canary_allow_commit(
        phase1_ok=phase1,
        source_sha_expected=args.source_sha_expected,
        source_sha_now=args.source_sha_now,
        context_sha_expected=args.context_sha_expected,
        context_sha_now=args.context_sha_now,
        already_wrote=bool(args.already_wrote),
    )
    print(json.dumps({
        "phase1_ok": phase1,
        "predicate_would_pass": gate.allowed,
        "reason": gate.reason,
        "commit_authorized": False,
    }, indent=2))
    return 1  # never authorize


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_fc = sub.add_parser("freeze-corpus")
    p_fc.add_argument("--output-dir", default=str(DEFAULT_CORPUS_DIR))
    p_fc.set_defaults(func=cmd_freeze_corpus)

    p_cal = sub.add_parser("calibrate", help="Anchor calibration before matrix")
    p_cal.add_argument("--run-dir", required=True)
    p_cal.add_argument("--model", default="qwen3:14b")
    p_cal.add_argument("--judge-model", default="")
    p_cal.add_argument("--ollama-url", default="http://127.0.0.1:11434")
    p_cal.add_argument("--live", action="store_true", help="Also ping Ollama judge once")
    p_cal.set_defaults(func=cmd_calibrate)

    p_snap = sub.add_parser("snapshot")
    p_snap.add_argument("--corpus", default=str(DEFAULT_CORPUS_DIR / "CORPUS.json"))
    p_snap.add_argument("--run-dir", required=True)
    p_snap.add_argument("--model", default="qwen3:14b")
    p_snap.add_argument("--judge-model", default="")
    p_snap.add_argument("--ollama-url", default="http://127.0.0.1:11434")
    p_snap.set_defaults(func=cmd_snapshot)

    p_run = sub.add_parser("run")
    p_run.add_argument("--run-dir", required=True)
    p_run.add_argument("--model", default="qwen3:14b")
    p_run.add_argument("--judge-model", default="")
    p_run.add_argument("--ollama-url", default="http://127.0.0.1:11434")
    p_run.add_argument("--continue-on-error", action="store_true")
    p_run.add_argument(
        "--allow-provisional-calibration",
        action="store_true",
        help="Allow ranking-stable calibrate stamp despite dim disagreement (not for promote)",
    )
    p_run.set_defaults(func=cmd_run)

    p_dr = sub.add_parser("deepread")
    p_dr.add_argument("--run-dir", required=True)
    p_dr.add_argument("--model", default="qwen3:14b")
    p_dr.add_argument("--judge-model", default="")
    p_dr.add_argument("--ollama-url", default="http://127.0.0.1:11434")
    p_dr.add_argument(
        "--allow-provisional-calibration",
        action="store_true",
        help="Allow ranking-stable calibrate stamp despite dim disagreement (not for promote)",
    )
    p_dr.set_defaults(func=cmd_deepread)

    p_rep = sub.add_parser("report")
    p_rep.add_argument("--run-dir", required=True)
    p_rep.set_defaults(func=cmd_report)

    p_prog = sub.add_parser("progress", help="Incremental check while matrix runs")
    p_prog.add_argument("--run-dir", required=True)
    p_prog.set_defaults(func=cmd_progress)

    p_cg = sub.add_parser("canary-gate")
    p_cg.add_argument("--det-blockers", type=int, default=0)
    p_cg.add_argument("--deepread-pass", type=int, default=1)
    p_cg.add_argument("--completeness", type=int, default=1)
    p_cg.add_argument("--source-sha-expected", required=True)
    p_cg.add_argument("--source-sha-now", required=True)
    p_cg.add_argument("--context-sha-expected", required=True)
    p_cg.add_argument("--context-sha-now", required=True)
    p_cg.add_argument("--already-wrote", action="store_true")
    p_cg.set_defaults(func=cmd_canary_gate)

    args = parser.parse_args()
    raise SystemExit(args.func(args))


if __name__ == "__main__":
    main()
