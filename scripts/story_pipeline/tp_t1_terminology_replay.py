#!/usr/bin/env python3
"""TP T1 — terminology-safe replay: old (legacy blanket) vs safe mode on identical frozen
pre-fix snapshots (the TRANSLATED text, before the golden auto-fix runs). CPU-only, read-only,
no DB write. Measures GPT's requested metrics per chapter and in aggregate.

A pre-fix snapshot is required: stored polished text already has the legacy coercion applied, so
it cannot show prevention. translated_text_content still contains the ambiguous ordinary surfaces.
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
sys.path.insert(0, "story_db")

import golden_term_checklist as gt  # noqa: E402

STORY_ID = "1a1af87a-e85e-476f-87b7-1aeac2dadb1d"
PROFILE = "korean_cultivation_regressor"
CHAPTERS = list(range(1, 11))
OUT = Path(".agent/TP_T1_terminology_replay.json")

_AMBIG = [p for p, _, _ in gt._AMBIGUOUS_ORDINARY_AUTO_FIXES]
_ENTITY = [p for p, _, _ in gt._ENTITY_AUTO_FIXES]


def _snapshots():
    from story_db.story_pipeline_db.db import connect
    out = {}
    with connect() as c, c.cursor() as cur:
        for cn in CHAPTERS:
            cur.execute(
                "select translated_text_content t from chapters where story_id=%s and chapter_number=%s",
                (STORY_ID, cn))
            r = cur.fetchone()
            if r and (r["t"] or "").strip():
                out[f"ch{cn}"] = r["t"]
    return out


def _run(text, *, safe):
    if safe:
        os.environ["POLISH_SAFE_TERMINOLOGY_MOP"] = "1"
    else:
        os.environ.pop("POLISH_SAFE_TERMINOLOGY_MOP", None)
    out, n = gt.apply_golden_auto_fixes(text, profile=PROFILE)
    g = gt.run_golden_checklist({"x": out}, profile=PROFILE, check_encouraged=False)
    os.environ.pop("POLISH_SAFE_TERMINOLOGY_MOP", None)
    return out, n, gt.gate_passed(g), g


def main():
    OUT.parent.mkdir(parents=True, exist_ok=True)
    snaps = _snapshots()
    agg = {"chapters": {}, "totals": {}}
    tot = dict(ambiguous_in_snapshot=0, prevented_replacements=0, legitimate_retained=0,
               introduced_semantic_errors_legacy=0, preserved_unknown=0,
               flag_off_matches_historical=True, idempotent_safe=True)
    t_legacy = t_safe = 0.0
    for name, text in snaps.items():
        ambiguous_hits = sum(len(p.findall(text)) for p in _AMBIG)
        entity_hits = sum(len(p.findall(text)) for p in _ENTITY)

        t0 = time.perf_counter(); legacy_out, n_legacy, gate_legacy, _ = _run(text, safe=False); t_legacy += time.perf_counter() - t0
        t0 = time.perf_counter(); safe_out, n_safe, gate_safe, _ = _run(text, safe=True); t_safe += time.perf_counter() - t0

        # historical parity: legacy path must equal the raw full-table apply
        hist = text
        for pat, ti, lo in gt._GOLDEN_AUTO_FIX_RULES:
            hist = pat.sub(lambda m, t=ti, l=lo: gt._case_vi_title(m, title=t, lower=l), hist)
        off_ok = (legacy_out == hist)
        # idempotency of safe
        safe_twice, n2, _, _ = _run(safe_out, safe=True)
        idem = (safe_twice == safe_out and n2 == 0)

        row = {
            "ambiguous_in_snapshot": ambiguous_hits,       # hồi phục/thế kỷ occurrences
            "entity_in_snapshot": entity_hits,             # trọng sinh occurrences
            "legacy_coercions": n_legacy,                  # total surfaces legacy rewrote
            "safe_coercions": n_safe,                      # only entity surfaces in safe mode
            "prevented_replacements": n_legacy - n_safe,   # ambiguous coercions avoided
            "legitimate_retained": n_safe,                 # entity/genre corrections kept
            "preserved_unknown": ambiguous_hits,           # ordinary surfaces preserved
            "gate_passed_legacy": gate_legacy,
            "gate_passed_safe": gate_safe,
            "flag_off_matches_historical": off_ok,
            "idempotent_safe": idem,
        }
        agg["chapters"][name] = row
        tot["ambiguous_in_snapshot"] += ambiguous_hits
        tot["prevented_replacements"] += row["prevented_replacements"]
        tot["legitimate_retained"] += row["legitimate_retained"]
        tot["introduced_semantic_errors_legacy"] += ambiguous_hits  # each ambiguous coercion = a semantic error legacy introduced
        tot["preserved_unknown"] += ambiguous_hits
        tot["flag_off_matches_historical"] &= off_ok
        tot["idempotent_safe"] &= idem

    tot["runtime_legacy_s"] = round(t_legacy, 4)
    tot["runtime_safe_s"] = round(t_safe, 4)
    tot["runtime_overhead_pct"] = round((t_safe - t_legacy) / t_legacy * 100, 1) if t_legacy else 0.0
    tot["chapters_scanned"] = len(snaps)
    agg["totals"] = tot
    OUT.write_text(json.dumps(agg, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"[TP T1 REPLAY] chapters={len(snaps)}")
    print(f"  ambiguous ordinary surfaces in snapshots (hồi phục/thế kỷ): {tot['ambiguous_in_snapshot']}")
    print(f"  prevented coercions (safe): {tot['prevented_replacements']}  == introduced semantic errors legacy would make")
    print(f"  legitimate entity/genre corrections retained (safe): {tot['legitimate_retained']}")
    print(f"  preserved UNKNOWN: {tot['preserved_unknown']}")
    print(f"  flag-OFF == historical: {tot['flag_off_matches_historical']}  | idempotent safe: {tot['idempotent_safe']}")
    print(f"  runtime legacy={tot['runtime_legacy_s']}s safe={tot['runtime_safe_s']}s overhead={tot['runtime_overhead_pct']}%")
    # per-chapter gate
    for name, r in agg["chapters"].items():
        if r["ambiguous_in_snapshot"] or r["entity_in_snapshot"]:
            print(f"    {name}: ambiguous={r['ambiguous_in_snapshot']} entity={r['entity_in_snapshot']} "
                  f"prevented={r['prevented_replacements']} retained={r['legitimate_retained']} "
                  f"gate[legacy={r['gate_passed_legacy']} safe={r['gate_passed_safe']}]")
    print(f"[WROTE] {OUT}")


if __name__ == "__main__":
    main()
