#!/usr/bin/env python3
"""TP P1-Alpha.2 — Canary SHADOW REPLAY (CPU-only, 0 LLM, 0 DB writes).

GPT-approved Option A. Runs the deterministic register mop `fix_western_register_in_text` on the
SAME frozen PRE-MOP text, two ways:
  Control   = legacy  (POLISH_SAFE_REGISTER_MOP unset)
  Treatment = safe    (POLISH_SAFE_REGISTER_MOP=1)
and compares every replacement. Pre-mop input = the FROZEN TRANSLATED text captured in
.agent/TP_P1A_FROZEN_RAW.json (`frozen_text`, before polish/mop). Stored final polished text is NOT
used as prevention evidence (it already went through the legacy mop) — only pre-mop text can show
what the safe mode PREVENTS.

No model calls, no DB writes, no job enqueue, no worker. Pure deterministic replay.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = Path(__file__).resolve().parent
for p in (str(ROOT), str(SCRIPT_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

import check_translation_quality as ctq  # noqa: E402

FROZEN = ROOT / ".agent" / "TP_P1A_FROZEN_RAW.json"
OUT_JSON = ROOT / ".agent" / "TP_P1A2_CANARY_SHADOW.json"

_MAY = re.compile(r"(?<![A-Za-zÀ-ỹ])(?:mày|tao|chúng mày|chúng tao|bọn mày|tụi mày)(?![A-Za-zÀ-ỹ])",
                  re.IGNORECASE)
_NGUOI = re.compile(r"(?<![A-Za-zÀ-ỹ])(?:các ngươi|ngươi|mi)(?![A-Za-zÀ-ỹ])", re.IGNORECASE)
# lexical self-reference normalization that must stay ON in BOTH modes
_LEXICAL = re.compile(r"(?<![A-Za-zÀ-ỹ])(?:bổn tọa|bổn cung|lão tử|bổn vương|bổn thiếu)(?![A-Za-zÀ-ỹ])",
                      re.IGNORECASE)


def _n(pat: re.Pattern, s: str) -> int:
    return len(pat.findall(s or ""))


def _run_mop(text: str, safe: bool) -> tuple[str, float]:
    if safe:
        os.environ["POLISH_SAFE_REGISTER_MOP"] = "1"
    else:
        os.environ.pop("POLISH_SAFE_REGISTER_MOP", None)
    os.environ.pop("POLISH_BINDING_AWARE_REGISTER", None)  # isolate the flat mop flag
    t0 = time.perf_counter()
    out, _ = ctq.fix_western_register_in_text(text)
    return out, (time.perf_counter() - t0) * 1000.0


def _unique_anchors(results: list) -> dict:
    """One frozen_text per anchor (B/C/D share the frozen translation)."""
    seen: dict[str, dict] = {}
    for it in results:
        a = it.get("anchor")
        if a and a not in seen and (it.get("frozen_text") or ""):
            seen[a] = it
    return seen


def replay_anchor(anchor: str, genre: str, text: str) -> dict:
    nguoi_in = _n(_NGUOI, text)
    may_in = _n(_MAY, text)
    lexical_in = _n(_LEXICAL, text)

    legacy_out, legacy_ms = _run_mop(text, safe=False)
    safe_out, safe_ms = _run_mop(text, safe=True)
    safe_twice, _ = _run_mop(safe_out, safe=True)

    may_after_legacy = _n(_MAY, legacy_out)
    may_after_safe = _n(_MAY, safe_out)
    nguoi_after_safe = _n(_NGUOI, safe_out)
    lexical_after_legacy = _n(_LEXICAL, legacy_out)
    lexical_after_safe = _n(_LEXICAL, safe_out)
    return {
        "anchor": anchor, "genre": genre, "chars": len(text),
        "nguoi_in": nguoi_in, "may_pre_existing": may_in, "lexical_in": lexical_in,
        # prevention: legacy coarsens whole-chapter text with NO speaker/addressee binding at the mop
        # site → every mày it introduces here is an UNSUPPORTED coarse substitution.
        "legacy_may_introduced": may_after_legacy - may_in,
        "safe_may_introduced": may_after_safe - may_in,            # expect 0
        "unsupported_coarse_prevented": (may_after_legacy - may_in) - (may_after_safe - may_in),
        "nguoi_preserved_by_safe": nguoi_after_safe,               # safe keeps archaic address
        "pre_existing_may_preserved": may_after_safe >= may_in,    # legitimate coarse untouched
        "lexical_applied_legacy": lexical_after_legacy < lexical_in or lexical_in == 0,
        "lexical_applied_safe": lexical_after_safe < lexical_in or lexical_in == 0,
        "lexical_parity": lexical_after_legacy == lexical_after_safe,  # same lexical result both modes
        "safe_idempotent": safe_twice == safe_out,
        "safe_changed_register_vs_input": nguoi_after_safe != nguoi_in,  # expect False (register kept)
        "ms_legacy": round(legacy_ms, 2), "ms_safe": round(safe_ms, 2),
    }


def main() -> None:
    results = json.loads(FROZEN.read_text(encoding="utf-8"))["results"]
    anchors = _unique_anchors(results)
    rows = [replay_anchor(a, it.get("genre", ""), it["frozen_text"]) for a, it in anchors.items()]

    agg = {
        "anchors": len(rows),
        "total_nguoi_in": sum(r["nguoi_in"] for r in rows),
        "total_legacy_may_introduced": sum(r["legacy_may_introduced"] for r in rows),
        "total_safe_may_introduced": sum(r["safe_may_introduced"] for r in rows),
        "total_unsupported_coarse_prevented": sum(r["unsupported_coarse_prevented"] for r in rows),
        "total_nguoi_preserved_by_safe": sum(r["nguoi_preserved_by_safe"] for r in rows),
        "all_safe_idempotent": all(r["safe_idempotent"] for r in rows),
        "all_lexical_parity": all(r["lexical_parity"] for r in rows),
        "all_pre_existing_may_preserved": all(r["pre_existing_may_preserved"] for r in rows),
        "max_ms_safe": max((r["ms_safe"] for r in rows), default=0.0),
    }
    out = {"benchmark": "TP_P1A2_canary_shadow", "input": "frozen pre-mop (frozen_text)",
           "model_calls": 0, "db_writes": 0, "rows": rows, "aggregate": agg}
    OUT_JSON.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"[CANARY SHADOW] anchors={agg['anchors']} nguoi_in={agg['total_nguoi_in']}")
    print(f"  legacy mày introduced (unsupported) = {agg['total_legacy_may_introduced']}")
    print(f"  safe   mày introduced               = {agg['total_safe_may_introduced']}")
    print(f"  unsupported coarse PREVENTED by safe = {agg['total_unsupported_coarse_prevented']}")
    print(f"  ngươi preserved by safe = {agg['total_nguoi_preserved_by_safe']}")
    print(f"  idempotent={agg['all_safe_idempotent']} lexical_parity={agg['all_lexical_parity']} "
          f"pre_existing_mày_preserved={agg['all_pre_existing_may_preserved']} max_ms_safe={agg['max_ms_safe']}")
    for r in rows:
        print(f"    {r['anchor']:<16} {r['genre']:<16} nguoi_in={r['nguoi_in']:<3} "
              f"legacy+mày={r['legacy_may_introduced']:<3} safe+mày={r['safe_may_introduced']:<3} "
              f"preserved={r['nguoi_preserved_by_safe']:<3} idem={r['safe_idempotent']}")
    print(f"[WROTE] {OUT_JSON}")


if __name__ == "__main__":
    main()
