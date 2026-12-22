#!/usr/bin/env python3
"""One-way soft-edit batch pilot: scan stiff → edit → auto-gate → report.

Default dry-run (no polished DB write). Designed for Regressor scale path:
taste only after meaning base exists; max soft-edit attempts via colder retry.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = Path(__file__).resolve().parent
for path in (ROOT, SCRIPT_DIR, ROOT / "story_db"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from author_voice import author_voice_prompt_block  # noqa: E402
from soft_edit_pass import (  # noqa: E402
    auto_gate_soft_edit_result,
    count_stiff_hits,
    ensure_and_persist_author_voice,
    export_chapter_preview,
    resolve_export_dir,
    resolve_soft_edit_db_overwrite,
    sha256_text,
    soft_edit_chapter_text,
    soft_edit_stiff_paragraphs_only,
)
from soft_voice import apply_post_polish_deterministic_fixes, load_soft_voice_pack  # noqa: E402
from voice_brief import voice_brief_text  # noqa: E402

REGRESSOR_ID = "1a1af87a-e85e-476f-87b7-1aeac2dadb1d"


def _load_rows(story_id: str, from_ch: int, to_ch: int) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    from story_pipeline_db.db import connect

    with connect() as conn:
        story = conn.execute(
            "SELECT id, title, metadata FROM stories WHERE id = %s",
            (story_id,),
        ).fetchone()
        rows = conn.execute(
            """
            SELECT id AS chapter_id, chapter_number,
                   coalesce(raw_text_content,'') AS raw_text,
                   coalesce(polished_text_content,'') AS polished_text
            FROM chapters
            WHERE story_id = %s AND chapter_number BETWEEN %s AND %s
            ORDER BY chapter_number
            """,
            (story_id, from_ch, to_ch),
        ).fetchall()
    if not story:
        raise SystemExit(f"story not found: {story_id}")
    return dict(story), [dict(r) for r in rows]


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--story-id", default=REGRESSOR_ID)
    p.add_argument("--from-chapter", type=int, default=1)
    p.add_argument("--to-chapter", type=int, default=10)
    p.add_argument("--min-stiff-hits", type=int, default=1, help="Only edit chapters with ≥N stiff hits.")
    p.add_argument("--edit-mode", choices=("stiff_paragraphs", "chapter"), default="stiff_paragraphs")
    p.add_argument("--genre", default="korean_cultivation")
    p.add_argument(
        "--model",
        default=os.environ.get("SOFT_EDIT_MODEL", "qwen3.5:9b"),
    )
    p.add_argument("--ollama-url", default=os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434"))
    p.add_argument("--max-edit-ratio", type=float, default=0.10)
    p.add_argument("--num-ctx", type=int, default=8192)
    p.add_argument("--timeout", type=int, default=600)
    p.add_argument("--temperature", type=float, default=0.2)
    p.add_argument("--retry-colder", action="store_true", default=True)
    p.add_argument("--no-retry-colder", action="store_true")
    p.add_argument("--voice-match-mode", choices=("warn", "block"), default="warn")
    p.add_argument("--export-dir", default="")
    p.add_argument(
        "--apply-passers",
        action="store_true",
        help="Request DB write for auto_gate passers (still needs overwrite trust).",
    )
    p.add_argument(
        "--human-approved-overwrite",
        action="store_true",
        help="Trust flag for DB write with --apply-passers (or set SOFT_EDIT_AUTO_OVERWRITE=1).",
    )
    p.add_argument("--scan-only", action="store_true", help="Only list stiff chapters; no LLM.")
    p.add_argument(
        "--deterministic-only",
        action="store_true",
        help="Apply soft_voice surface fixes only (no LLM); still gated by stiff drop + overwrite trust.",
    )
    args = p.parse_args(argv)
    retry_colder = bool(args.retry_colder) and not args.no_retry_colder

    story, rows = _load_rows(args.story_id, args.from_chapter, args.to_chapter)
    meta = story.get("metadata") or {}
    if isinstance(meta, str):
        meta = json.loads(meta)

    export_dir = resolve_export_dir(args.export_dir, args.story_id)
    export_dir.mkdir(parents=True, exist_ok=True)
    print(f"[EXPORT] {export_dir}")

    # Ensure author_voice from ch1–5 (metadata write OK).
    raw_early = {
        int(r["chapter_number"]): r["raw_text"]
        for r in rows
        if int(r["chapter_number"]) <= 5 and (r["raw_text"] or "").strip()
    }
    if not raw_early or max(raw_early) < 5:
        from story_pipeline_db.db import connect

        with connect() as conn:
            extra = conn.execute(
                """
                SELECT chapter_number, coalesce(raw_text_content,'') AS raw_text
                FROM chapters
                WHERE story_id = %s AND chapter_number BETWEEN 1 AND 5
                ORDER BY chapter_number
                """,
                (args.story_id,),
            ).fetchall()
        for er in extra:
            raw_early[int(er["chapter_number"])] = er["raw_text"]
    # Import helper from soft_edit
    _pack, meta, built = ensure_and_persist_author_voice(
        story_id=args.story_id,
        title=str(story.get("title") or ""),
        raw_by_chapter=raw_early,
        meta=meta,
        force=False,
    )
    print(f"[AUTHOR_VOICE] {'built' if built else 'reused'} conf={(_pack or {}).get('confidence')}")

    voice = author_voice_prompt_block(meta) or voice_brief_text(meta)
    av_pack = meta.get("author_voice") if isinstance(meta.get("author_voice"), dict) else None
    load_soft_voice_pack.cache_clear()
    can_write = resolve_soft_edit_db_overwrite(
        {
            "overwrite": bool(args.apply_passers),
            "human_approved_overwrite": bool(args.human_approved_overwrite),
        }
    )
    if args.apply_passers and not can_write:
        print(
            "[TRUST] --apply-passers ignored for DB write "
            "(need --human-approved-overwrite or SOFT_EDIT_AUTO_OVERWRITE=1); export-only"
        )

    stiff_rows: list[dict[str, Any]] = []
    for r in rows:
        hits = count_stiff_hits(r["polished_text"] or "")
        if hits >= args.min_stiff_hits and (r["polished_text"] or "").strip():
            stiff_rows.append({**r, "stiff_hits": hits})

    scan = [
        {"chapter": int(r["chapter_number"]), "stiff_hits": r["stiff_hits"], "chars": len(r["polished_text"] or "")}
        for r in stiff_rows
    ]
    print(f"[SCAN] range={args.from_chapter}-{args.to_chapter} stiff_chapters={len(scan)}")
    for item in scan:
        print(f"  ch{item['chapter']} stiff_hits={item['stiff_hits']} chars={item['chars']}")

    if args.scan_only:
        (export_dir / "scan.json").write_text(json.dumps(scan, indent=2) + "\n", encoding="utf-8")
        return 0

    polished_before = {str(r["chapter_id"]): sha256_text(r["polished_text"] or "") for r in rows}
    summary: list[dict[str, Any]] = []

    for r in stiff_rows:
        ch = int(r["chapter_number"])
        polished = r["polished_text"] or ""
        print(
            f"[SOFT_EDIT] ch{ch} hits={r['stiff_hits']} "
            f"mode={'deterministic' if args.deterministic_only else args.edit_mode} "
            f"model={args.model}"
        )
        t0 = time.time()
        try:
            if args.deterministic_only:
                fixed, corr = apply_post_polish_deterministic_fixes(
                    polished, genre=args.genre, story_id=args.story_id
                )
                result = {
                    "status": "ok" if fixed != polished else "skip",
                    "reason": "deterministic_only" if fixed != polished else "no_effective_change",
                    "text": fixed,
                    "edit_ratio": None,
                    "soft_corr": corr,
                }
            else:
                kwargs = dict(
                    genre=args.genre,
                    voice_brief=voice,
                    model=args.model,
                    ollama_url=args.ollama_url,
                    max_edit_ratio=args.max_edit_ratio,
                    num_ctx=args.num_ctx,
                    timeout=args.timeout,
                    temperature=args.temperature,
                    keep_alive="10m",
                    author_voice_pack=av_pack,
                    voice_match_mode=args.voice_match_mode,
                    story_id=args.story_id,
                )
                if args.edit_mode == "stiff_paragraphs":
                    result = soft_edit_stiff_paragraphs_only(polished, **kwargs)
                else:
                    result = soft_edit_chapter_text(polished, **kwargs)
                if result.get("status") == "reject" and retry_colder:
                    cold = max(0.05, args.temperature * 0.5)
                    print(f"[RETRY_COLDER] ch{ch} t={cold}")
                    kwargs["temperature"] = cold
                    if args.edit_mode == "stiff_paragraphs":
                        result = soft_edit_stiff_paragraphs_only(polished, **kwargs)
                    else:
                        result = soft_edit_chapter_text(polished, **kwargs)
                    result["retried_colder"] = True
        except Exception as exc:  # noqa: BLE001
            result = {"status": "error", "reason": f"{type(exc).__name__}: {exc}", "text": ""}

        after = str(result.get("text") or "")
        stiff_after = count_stiff_hits(after) if after else None
        gate = auto_gate_soft_edit_result(
            result,
            stiff_before=r["stiff_hits"],
            stiff_after=stiff_after,
            require_stiff_drop=True,
        )
        item = {
            "chapter": ch,
            "chapter_id": str(r["chapter_id"]),
            "stiff_hits_before": r["stiff_hits"],
            "stiff_hits_after": stiff_after,
            "status": result.get("status"),
            "reason": result.get("reason"),
            "edit_ratio": result.get("edit_ratio"),
            "elapsed_s": round(time.time() - t0, 1),
            "auto_gate": gate,
            "voice_match": result.get("voice_match"),
            "before_sha256": sha256_text(polished),
            "after_sha256": sha256_text(after),
            "db_written": False,
        }
        export_chapter_preview(
            export_dir,
            chapter_number=ch,
            before=polished,
            after=after,
            stats=item,
        )
        print(
            f"[{item['status']}] ch{ch} gate={gate.get('decision')} "
            f"edit_ratio={item.get('edit_ratio')} stiff {r['stiff_hits']}→{stiff_after} "
            f"elapsed={item['elapsed_s']}s"
        )

        if (
            can_write
            and gate.get("write_ok")
            and result.get("status") == "ok"
            and after
        ):
            from story_pipeline_db.repository import update_chapter_text_outputs

            update_chapter_text_outputs(str(r["chapter_id"]), polished_text_content=after, clear_audio=True)
            item["db_written"] = True
            print(f"[WRITE] ch{ch}")
        summary.append(item)

    # DB proof
    _, rows_after = _load_rows(args.story_id, args.from_chapter, args.to_chapter)
    polished_after = {str(r["chapter_id"]): sha256_text(r["polished_text"] or "") for r in rows_after}
    mutated = [cid for cid, h in polished_before.items() if polished_after.get(cid) != h]
    if not can_write and mutated:
        print(f"[ERROR] export-only run mutated polished: {mutated}")
        db_ok = False
    else:
        db_ok = True
        if not can_write:
            print("[DB_PROOF] polished unchanged (export-only)")

    report = {
        "story_id": args.story_id,
        "range": [args.from_chapter, args.to_chapter],
        "edit_mode": args.edit_mode,
        "model": args.model,
        "scanned_stiff": len(scan),
        "ok": sum(1 for s in summary if s.get("status") == "ok"),
        "pass_gate": sum(1 for s in summary if (s.get("auto_gate") or {}).get("write_ok")),
        "reject": sum(1 for s in summary if s.get("status") == "reject"),
        "skip": sum(1 for s in summary if s.get("status") == "skip"),
        "error": sum(1 for s in summary if s.get("status") == "error"),
        "written": sum(1 for s in summary if s.get("db_written")),
        "apply_passers": bool(args.apply_passers),
        "can_write": bool(can_write),
        "db_proof_ok": db_ok,
        "export_dir": str(export_dir),
        "scan": scan,
        "chapters": summary,
    }
    (export_dir / "batch_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps({k: report[k] for k in report if k not in ("chapters", "scan")}, ensure_ascii=False))
    # Scale-ready heuristic: dry-run succeeded + ≥1 pass OR scan empty of unfixed
    ready = db_ok and report["error"] == 0
    print(f"[SCALE_SIGNAL] dry_batch_ok={ready} passers={report['pass_gate']}/{report['scanned_stiff']}")
    return 0 if ready else 1


if __name__ == "__main__":
    raise SystemExit(main())
