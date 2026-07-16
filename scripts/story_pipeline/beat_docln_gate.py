#!/usr/bin/env python3
"""Beat-DocLN gate for Regressor ch1–20 (metric + pairwise).

Orchestrates:
  1. Optional escalate soft-edit dry-run / overwrite
  2. Internal metric gate (stiff/monologue/golden)
  3. Blind pairwise vs DocLN (optional)

Usage:
  # Smoke metrics only (no soft-edit write)
  viterbox/venv/bin/python scripts/story_pipeline/beat_docln_gate.py --from 1 --to 5

  # Soft-edit escalate dry-run then gate (no force-chapter; skips clean text)
  viterbox/venv/bin/python scripts/story_pipeline/beat_docln_gate.py \\
    --from 1 --to 5 --soft-edit --dry-run

  # Soft-edit only DocLN pairwise losers (do NOT force-edit BB wins 1,4,6,14)
  viterbox/venv/bin/python scripts/story_pipeline/beat_docln_gate.py \\
    --from 1 --to 20 --soft-edit --overwrite --force-chapter \\
    --chapters 2,3,5,7-13,15-20

  # Full phase-1 bar (pairwise on full window; soft-edit optional/targeted)
  viterbox/venv/bin/python scripts/story_pipeline/beat_docln_gate.py \\
    --from 1 --to 20 --pairwise --require-win-rate 0.55
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = Path(__file__).resolve().parent
for path in (ROOT, SCRIPT_DIR, ROOT / "story_db"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

REGRESSOR_STORY_ID = "1a1af87a-e85e-476f-87b7-1aeac2dadb1d"
PY = str(ROOT / "viterbox" / "venv" / "bin" / "python")


def parse_chapter_spec(spec: str) -> list[int]:
    """Parse ``2,3,5,7-13,15-20`` into sorted unique chapter numbers."""
    out: set[int] = set()
    for part in (spec or "").split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            lo, hi = int(a.strip()), int(b.strip())
            if hi < lo:
                lo, hi = hi, lo
            out.update(range(lo, hi + 1))
        else:
            out.add(int(part))
    return sorted(out)


def _run(cmd: list[str], *, env: dict[str, str] | None = None) -> int:
    print("[RUN]", " ".join(cmd), flush=True)
    return subprocess.call(cmd, cwd=str(ROOT), env=env)


def run_soft_edit(
    *,
    story_id: str,
    from_ch: int,
    to_ch: int,
    model: str,
    dry_run: bool,
    overwrite: bool,
    force_chapter: bool = False,
    chapters: str = "",
) -> int:
    cmd = [
        PY,
        str(SCRIPT_DIR / "soft_edit_pass.py"),
        "--story-id",
        story_id,
        "--from-chapter",
        str(from_ch),
        "--to-chapter",
        str(to_ch),
        "--genre",
        "korean_cultivation",
        "--edit-mode",
        "escalate",
        "--vi-model",
        model,
        "--max-edit-ratio",
        os.environ.get(
            "SOFT_EDIT_MAX_EDIT_RATIO",
            "0.20" if force_chapter else "0.15",
        ),
        "--ensure-author-voice",
        "--force",  # ignore idempotent skip so we actually rewrite losers
    ]
    if chapters.strip():
        cmd.extend(["--chapters", chapters.strip()])
    # Opt-in: force chapter soft-edit on soft-gate-clean losers (DocLN pairwise beat).
    if force_chapter:
        cmd.append("--force-chapter")
        cmd.extend(["--temperature", os.environ.get("SOFT_EDIT_FORCE_TEMPERATURE", "0.35")])
        cmd.extend(["--timeout", os.environ.get("SOFT_EDIT_TIMEOUT", "900")])
    if dry_run and not overwrite:
        cmd.append("--dry-run")
    if overwrite and not dry_run:
        cmd.append("--overwrite")
    elif overwrite and dry_run:
        # Prefer explicit dry-run over write when both set.
        cmd.append("--dry-run")
    return _run(cmd)


def run_compare(
    *,
    story_id: str,
    from_ch: int,
    to_ch: int,
    model: str,
    pairwise: bool,
    require_win_rate: float,
    require_metrics: bool,
) -> int:
    cmd = [
        PY,
        str(SCRIPT_DIR / "compare_docln_regressor_style.py"),
        "--story-id",
        story_id,
        "--from-chapter",
        str(from_ch),
        "--to-chapter",
        str(to_ch),
        "--model",
        model,
    ]
    if require_metrics:
        cmd.append("--require-metrics")
    if pairwise:
        cmd.append("--pairwise")
        cmd.extend(["--require-win-rate", str(require_win_rate)])
    return _run(cmd)


def editor_naturalness_ok(
    story_id: str,
    from_ch: int,
    to_ch: int,
    *,
    min_score: int,
    model: str,
    ollama_url: str,
) -> tuple[bool, list[str]]:
    """Optional editor_review naturalness bar (only when --naturalness-min > 0)."""
    from editor_review import run_editor_review
    from story_db.story_pipeline_db.db import connect

    fails: list[str] = []
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT chapter_number,
                   coalesce(raw_text_content, '') AS raw_text,
                   coalesce(polished_text_content, '') AS polished_text
            FROM chapters
            WHERE story_id = %s AND chapter_number BETWEEN %s AND %s
            ORDER BY chapter_number
            """,
            (story_id, from_ch, to_ch),
        ).fetchall()
    for row in rows:
        ch = int(row["chapter_number"])
        polished = str(row["polished_text"] or "")
        if not polished.strip():
            fails.append(f"ch{ch}:empty")
            continue
        try:
            review = run_editor_review(
                source_text=str(row["raw_text"] or ""),
                polished_text=polished,
                genre="korean_cultivation",
                model=model,
                ollama_url=ollama_url,
            )
            dims = {d.dimension: int(d.score) for d in (review.dimensions or [])}
            score = int(dims.get("naturalness") or 0)
        except Exception as exc:  # noqa: BLE001
            fails.append(f"ch{ch}:error:{type(exc).__name__}")
            continue
        if score < min_score:
            fails.append(f"ch{ch}:{score}")
    return (not fails), fails


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--story-id", default=REGRESSOR_STORY_ID)
    parser.add_argument("--from", dest="from_chapter", type=int, default=1)
    parser.add_argument("--to", dest="to_chapter", type=int, default=5)
    parser.add_argument(
        "--model",
        default=os.environ.get("SOFT_EDIT_MODEL")
        or os.environ.get("POLISH_VI_MODEL")
        or "qwen3:14b",
    )
    parser.add_argument("--ollama-url", default=os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434"))
    parser.add_argument("--soft-edit", action="store_true", help="Run escalate soft-edit before gate.")
    parser.add_argument("--dry-run", action="store_true", help="Soft-edit dry-run (no DB write).")
    parser.add_argument("--overwrite", action="store_true", help="Write soft-edit when auto-gate ok.")
    parser.add_argument(
        "--force-chapter",
        action="store_true",
        help="Pass soft_edit --force-chapter (opt-in; needed for soft-gate-clean DocLN losers).",
    )
    parser.add_argument(
        "--chapters",
        default="",
        help="Soft-edit only these chapters (e.g. 2,3,5,7-13,15-20). Pairwise still uses --from/--to.",
    )
    parser.add_argument("--pairwise", action="store_true", help="Blind DocLN pairwise judge.")
    parser.add_argument("--require-win-rate", type=float, default=0.55)
    parser.add_argument("--skip-metrics", action="store_true")
    parser.add_argument(
        "--naturalness-min",
        type=int,
        default=int(os.environ.get("BEAT_DOCLN_NATURALNESS_MIN", "0") or "0"),
        help="If >0, require editor_review naturalness ≥ N per chapter.",
    )
    parser.add_argument("--json-out", default="")
    args = parser.parse_args(argv)

    t0 = time.time()
    report: dict[str, Any] = {
        "story_id": args.story_id,
        "from": args.from_chapter,
        "to": args.to_chapter,
        "model": args.model,
        "gemini_free": bool(os.environ.get("GEMINI_API_KEY")),
        "force_chapter": bool(args.force_chapter),
        "soft_edit_chapters": args.chapters or None,
    }
    if args.chapters.strip():
        report["soft_edit_chapter_list"] = parse_chapter_spec(args.chapters)

    if args.soft_edit:
        code = run_soft_edit(
            story_id=args.story_id,
            from_ch=args.from_chapter,
            to_ch=args.to_chapter,
            model=args.model,
            dry_run=bool(args.dry_run) or not args.overwrite,
            overwrite=bool(args.overwrite) and not args.dry_run,
            force_chapter=bool(args.force_chapter),
            chapters=str(args.chapters or ""),
        )
        report["soft_edit_exit"] = code
        if code != 0:
            print(f"[WARN] soft-edit exit={code} — continue to metrics")

    cmp_code = run_compare(
        story_id=args.story_id,
        from_ch=args.from_chapter,
        to_ch=args.to_chapter,
        model=args.model,
        pairwise=bool(args.pairwise),
        require_win_rate=float(args.require_win_rate),
        require_metrics=not args.skip_metrics,
    )
    report["compare_exit"] = cmp_code

    nat_ok = True
    if args.naturalness_min > 0:
        nat_ok, nat_fails = editor_naturalness_ok(
            args.story_id,
            args.from_chapter,
            args.to_chapter,
            min_score=args.naturalness_min,
            model=args.model,
            ollama_url=args.ollama_url,
        )
        report["naturalness_ok"] = nat_ok
        report["naturalness_fails"] = nat_fails
        if not nat_ok:
            print(f"[FAIL] naturalness: {nat_fails[:12]}")

    ok = cmp_code == 0 and nat_ok
    report["ok"] = ok
    report["elapsed_s"] = round(time.time() - t0, 1)
    out = Path(args.json_out) if args.json_out else Path("/tmp") / f"beat_docln_{args.from_chapter}_{args.to_chapter}.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"[{'PASS' if ok else 'FAIL'}] beat_docln_gate → {out}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
