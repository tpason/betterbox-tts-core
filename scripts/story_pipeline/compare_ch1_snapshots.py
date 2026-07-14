#!/usr/bin/env python3
"""Generate markdown comparison of ch1 before/after Phase-1 snapshots."""
from __future__ import annotations

import argparse
import json
from pathlib import Path


def _g(d: dict, *keys, default="—"):
    for k in keys:
        if k in d and d[k] is not None:
            return d[k]
    return default


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--before", type=Path, required=True)
    p.add_argument("--after", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()

    before = json.loads(args.before.read_text(encoding="utf-8"))
    after = json.loads(args.after.read_text(encoding="utf-8"))
    bc, ac = before.get("chapter") or {}, after.get("chapter") or {}
    bj, aj = before.get("job") or {}, after.get("job") or {}
    bp, ap = before.get("log_progress") or {}, after.get("log_progress") or {}

    def row(label: str, b, a) -> str:
        return f"| {label} | {b} | {a} |"

    lines = [
        "# ch1 Before/After — Phase-1 Closed-Loop Wiring",
        "",
        f"- **BEFORE** captured: `{before.get('at')}` (pre-Phase-1 worker)",
        f"- **AFTER** captured: `{after.get('at')}` (post-Phase-1 worker)",
        "",
        "## Summary",
        "",
        "| Metric | BEFORE | AFTER |",
        "|--------|--------|-------|",
        row("is_polished", _g(bc, "is_polished"), _g(ac, "is_polished")),
        row("pol_len", _g(bc, "pol_len"), _g(ac, "pol_len")),
        row("tr_len", _g(bc, "tr_len"), _g(ac, "tr_len")),
        row("job status", _g(bj, "status"), _g(aj, "status")),
        row("quality_status", _g(bc, "quality_status"), _g(ac, "quality_status")),
        row("repair_attempts", _g(bc, "quality_repair_attempts"), _g(ac, "quality_repair_attempts")),
        row("last_error", (_g(bj, "last_error") or "—")[:80], (_g(aj, "last_error") or "—")[:80]),
        row("chunks (log)", f"{bp.get('chunks_done')}/{bp.get('chunks_total')}", f"{ap.get('chunks_done')}/{ap.get('chunks_total')}"),
        row("QA violations sum", sum(bp.get("qa_violations") or []), sum(ap.get("qa_violations") or [])),
        "",
        "## Quality issues",
        "",
        f"- BEFORE: `{bc.get('quality_issues')}`",
        f"- AFTER: `{ac.get('quality_issues')}`",
        "",
        "## Text sample (polished, first 500 chars)",
        "",
        "### BEFORE",
        "```",
        (bc.get("pol_sample") or "(empty)").strip(),
        "```",
        "",
        "### AFTER",
        "```",
        (ac.get("pol_sample") or "(empty)").strip(),
        "```",
        "",
        "## Logs",
        "",
        f"- BEFORE worker log: `/tmp/betterbox-regressor/polish-worker-before-phase1.log`",
        f"- AFTER worker log: `/tmp/betterbox-regressor/polish-worker-after-phase1.log`",
        f"- JSON: `{args.before}` / `{args.after}`",
        "",
    ]

    # Simple pass/fail delta
    b_ok = bool(bc.get("is_polished")) and int(bc.get("pol_len") or 0) > 500
    a_ok = bool(ac.get("is_polished")) and int(ac.get("pol_len") or 0) > 500
    lines.append(f"**Delta:** polished BEFORE={'PASS' if b_ok else 'FAIL'} → AFTER={'PASS' if a_ok else 'FAIL'}")
    if a_ok and not b_ok:
        lines.append("\n✓ Phase-1 run improved ch1 completion.")
    elif a_ok and b_ok:
        lines.append("\n~ Both completed — compare samples and QA violations above.")
    elif not a_ok:
        lines.append("\n✗ AFTER still not polished — check worker log and repair queue.")

    args.out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"[COMPARE] wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
