#!/usr/bin/env python3
"""Incremental deep-read on finished fast/spine pairs while matrix still runs.

Does not require full matrix completeness. Writes PARTIAL_DEEPREAD.json.
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = Path(__file__).resolve().parent
for p in (str(ROOT), str(SCRIPT)):
    if p not in sys.path:
        sys.path.insert(0, p)

from fleet_en_quality import (  # noqa: E402
    DEFAULT_FLOORS,
    dual_presentation_orders,
    evaluate_dual_order_cell,
    load_context_snapshot,
    resolve_vi_artifact_path,
)
from run_fleet_en_verify import _ollama_blind_judge  # noqa: E402

log = logging.getLogger("partial_deepread")


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    ap = argparse.ArgumentParser()
    ap.add_argument("--run-dir", required=True)
    ap.add_argument("--model", default="qwen3:14b")
    ap.add_argument("--ollama-url", default="http://127.0.0.1:11434")
    ap.add_argument("--limit", type=int, default=0, help="Max pairs (0=all ready)")
    args = ap.parse_args()
    run_dir = Path(args.run_dir)
    corpus = json.loads((run_dir / "CORPUS.json").read_text(encoding="utf-8"))
    cells = corpus.get("cells") or []

    ready = []
    for cell in cells:
        sid = str(cell["story_id"])
        ch = int(cell["chapter"])
        gen = run_dir / "gen" / sid / f"ch{ch:04d}"
        try:
            fast_p = resolve_vi_artifact_path(gen, "fast", ch)
            spine_p = resolve_vi_artifact_path(gen, "spine", ch)
        except (FileNotFoundError, ValueError):
            continue
        ready.append((sid, ch, fast_p, spine_p))
    if args.limit > 0:
        ready = ready[: args.limit]

    results = []
    for sid, ch, fast_p, spine_p in ready:
        # Skip if already judged in partial file with same paths
        raw, _b, _h = load_context_snapshot(run_dir, story_id=sid, chapter=ch)
        by_prof = {
            "fast": fast_p.read_text(encoding="utf-8"),
            "spine": spine_p.read_text(encoding="utf-8"),
        }
        orders = dual_presentation_orders()
        raw_judges = []
        mappings = []
        for mapping, swap in orders:
            judge = _ollama_blind_judge(
                ollama_url=args.ollama_url,
                model=args.model,
                source=raw,
                text_a=by_prof[mapping["A"]],
                text_b=by_prof[mapping["B"]],
            )
            raw_judges.append(judge)
            mappings.append(mapping)
            log.info(
                "partial %s ch%s swap=%s winner=%s err=%s",
                sid[:8],
                ch,
                swap,
                judge.get("winner"),
                judge.get("error"),
            )
        cell = evaluate_dual_order_cell(raw_judges, mappings)
        results.append({
            "story_id": sid,
            "chapter": ch,
            "pass_floors": cell.pass_floors,
            "fails": cell.fails,
            "minima": cell.minima,
            "disagreement": cell.disagreement,
            "fast_path": str(fast_p),
            "spine_path": str(spine_p),
        })

    out = {
        "schema": "fleet_en_partial_deepread_v1",
        "n_ready_judged": len(results),
        "floors": dict(DEFAULT_FLOORS),
        "pass_n": sum(1 for r in results if r["pass_floors"]),
        "fail_n": sum(1 for r in results if not r["pass_floors"]),
        "cells": results,
        "note": "Incremental; not a promote gate. Full deepread after matrix.",
    }
    path = run_dir / "PARTIAL_DEEPREAD.json"
    path.write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({
        "wrote": str(path),
        "judged": out["n_ready_judged"],
        "pass_n": out["pass_n"],
        "fail_n": out["fail_n"],
        "fails": [
            {"story_id": r["story_id"][:8], "ch": r["chapter"], "fails": r["fails"]}
            for r in results if not r["pass_floors"]
        ],
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
