#!/usr/bin/env python3
"""Auto quality verification for Regressor pilot — audit each new polished chapter.

Independent gate after polish_worker: tiers 0–2 + judge sample.
On fail → learn glossary/char-map → enqueue retranslate (never repolish without translation).

Reports: /tmp/betterbox-regressor/quality-verdict.jsonl + quality-summary.md
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = Path(__file__).resolve().parent
for p in (str(ROOT), str(SCRIPT_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from genre_prompts import find_char_map_file, resolve_genre_from_context
from pipeline_gotchas import maybe_record_pipeline_gotchas
from quality_audit import audit_chapter_row, persist_audit_result
from quality_improvement_flow import apply_chapter_quality_learning
from quality_remediation import request_chapter_repair, route_repair_action
from story_db.story_pipeline_db.db import connect

STORY_ID = "1a1af87a-e85e-476f-87b7-1aeac2dadb1d"
DEFAULT_LOG_DIR = Path("/tmp/betterbox-regressor")
VERIFY_VERSION = 1


def _log_dir() -> Path:
    import os
    return Path(os.environ.get("LOG_DIR", str(DEFAULT_LOG_DIR)))


def _state_path() -> Path:
    return _log_dir() / "verify_state.json"


def _load_state() -> dict[str, Any]:
    p = _state_path()
    if not p.exists():
        return {"chapters": {}, "verify_version": VERIFY_VERSION}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {"chapters": {}, "verify_version": VERIFY_VERSION}


def _save_state(state: dict[str, Any]) -> None:
    _log_dir().mkdir(parents=True, exist_ok=True)
    state["verify_version"] = VERIFY_VERSION
    _state_path().write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def _append_verdict(record: dict[str, Any]) -> None:
    _log_dir().mkdir(parents=True, exist_ok=True)
    line = json.dumps(record, ensure_ascii=False, default=str)
    with (_log_dir() / "quality-verdict.jsonl").open("a", encoding="utf-8") as f:
        f.write(line + "\n")


def _write_summary(records: list[dict[str, Any]], *, from_ch: int, to_ch: int) -> None:
    passed = sum(1 for r in records if r.get("passed"))
    failed = sum(1 for r in records if not r.get("passed"))
    lines = [
        f"# Regressor quality verification",
        f"Updated: {datetime.now(timezone.utc).isoformat()}",
        f"Pilot ch{from_ch}–{to_ch}: **{passed} passed**, **{failed} failed** (verified chapters)",
        "",
    ]
    for r in sorted(records, key=lambda x: int(x.get("chapter_number") or 0)):
        ch = r.get("chapter_number")
        icon = "✓" if r.get("passed") else "✗"
        lines.append(f"## ch{ch} {icon}")
        if r.get("blocking"):
            lines.append("Blocking: " + "; ".join(r["blocking"][:6]))
        if r.get("sample"):
            lines.append(f"\n> {r['sample'][:400]}…\n")
        if r.get("action"):
            lines.append(f"Action: `{r['action']}`")
        lines.append("")
    (_log_dir() / "quality-summary.md").write_text("\n".join(lines), encoding="utf-8")


def _fetch_polished_rows(from_ch: int, to_ch: int) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT
                c.id AS chapter_id,
                c.story_id,
                c.chapter_number,
                c.raw_language,
                c.raw_text_path,
                c.raw_text_content,
                c.translated_text_content,
                c.polished_text_content,
                c.quality_status,
                c.updated_at,
                s.metadata AS story_metadata,
                s.category AS story_category,
                src.code AS source_code
            FROM chapters c
            JOIN stories s ON s.id = c.story_id
            JOIN sources src ON src.id = s.source_id
            WHERE c.story_id = %(sid)s::uuid
              AND c.chapter_number BETWEEN %(f)s AND %(t)s
              AND c.is_polished = TRUE
              AND length(coalesce(c.polished_text_content, '')) > 100
            ORDER BY c.chapter_number
            """,
            {"sid": STORY_ID, "f": from_ch, "t": to_ch},
        ).fetchall()
    return [dict(r) for r in rows]


def _needs_verify(row: dict[str, Any], state: dict[str, Any]) -> bool:
    ch = str(int(row["chapter_number"]))
    updated = str(row.get("updated_at") or "")
    prev = (state.get("chapters") or {}).get(ch) or {}
    if not prev:
        return True
    if prev.get("chapter_updated_at") != updated:
        return True
    if not prev.get("passed") and prev.get("verify_version", 0) < VERIFY_VERSION:
        return True
    return False


def verify_chapter(
    row: dict[str, Any],
    *,
    genre: str,
    char_map_path: str,
    slug: str,
    ollama_url: str,
    judge_sample: int,
    auto_repair: bool,
    pilot_mode: bool = False,
) -> dict[str, Any]:
    ch = int(row["chapter_number"])
    tiers = (0, 1) if pilot_mode else (0, 1, 2)
    if pilot_mode:
        judge_sample = 0
    result = audit_chapter_row(
        row,
        genre=genre,
        char_map_path=char_map_path,
        tiers=tiers,
        judge_sample=judge_sample,
        editor_review_mode="off",
        ollama_url=ollama_url,
    )
    persist_audit_result(result)

    polished = (row.get("polished_text_content") or "").strip()
    sample = polished[:500].replace("\n", " ")

    record: dict[str, Any] = {
        "at": datetime.now(timezone.utc).isoformat(),
        "chapter_number": ch,
        "chapter_id": str(row["chapter_id"]),
        "passed": result.passed,
        "blocking": list(result.blocking),
        "warnings": list(result.warnings)[:10],
        "sample": sample,
        "action": None,
        "verify_version": VERIFY_VERSION,
    }

    if not result.passed and auto_repair:
        issues = list(result.blocking) or list(result.warnings)[:3]
        apply_chapter_quality_learning(
            story_id=STORY_ID,
            slug=slug,
            story_memory_dir="",
            genre=genre,
            chapter_number=ch,
            issues=issues,
        )
        action = route_repair_action(issues)
        if action == "soft_edit":
            record["action"] = "soft_edit:enqueued"
            record["repair"] = request_chapter_repair(
                str(row["chapter_id"]),
                issues,
                action="soft_edit",
                increment_attempts=False,
            )
            print(
                f"[VERIFY] ch{ch} FAIL → soft_edit_chapter "
                f"ok={record['repair'].get('ok')} blocking={result.blocking[:3]}",
                flush=True,
            )
        else:
            rep = request_chapter_repair(
                str(row["chapter_id"]),
                issues,
                action=action,
                increment_attempts=False,
            )
            record["action"] = f"{action}:{rep.get('ok')}"
            record["repair"] = rep
            print(
                f"[VERIFY] ch{ch} FAIL → learn + {action} "
                f"ok={rep.get('ok')} blocking={result.blocking[:3]}",
                flush=True,
            )
    elif result.passed:
        print(f"[VERIFY] ch{ch} PASS ({len(polished)} chars)", flush=True)
    else:
        print(f"[VERIFY] ch{ch} FAIL (no repair) {result.blocking[:3]}", flush=True)

    if not result.passed and result.blocking:
        promoted = maybe_record_pipeline_gotchas(
            list(result.blocking),
            source="regressor_auto_verify",
            context=f"story={STORY_ID} ch={ch}",
            log_fn=lambda msg: print(msg, flush=True),
        )
        if promoted:
            print(f"[VERIFY] ch{ch} promoted {promoted} gotcha(s) to pipeline_gotchas.md", flush=True)

    _append_verdict(record)
    return record


def run_verify_pass(
    *,
    from_chapter: int,
    to_chapter: int,
    ollama_url: str,
    judge_sample: int,
    auto_repair: bool,
    pilot_mode: bool = False,
) -> list[dict[str, Any]]:
    state = _load_state()
    rows = _fetch_polished_rows(from_chapter, to_chapter)
    if not rows:
        return []

    from story_db.story_pipeline_db import repository as repo

    story = repo.get_story_by_id(STORY_ID) or {}
    meta = story.get("metadata") or {}
    slug = str(meta.get("slug") or "")
    char_map_path = find_char_map_file(story_id=STORY_ID, slug=slug) or ""
    genre = resolve_genre_from_context(
        str(story.get("category") or ""),
        raw_language=str(story.get("language") or "en"),
        source_code=str(story.get("source_code") or ""),
        char_map_file=char_map_path,
        title=str(story.get("title") or ""),
    )

    verified: list[dict[str, Any]] = []
    for row in rows:
        if not _needs_verify(row, state):
            ch = str(int(row["chapter_number"]))
            prev = state["chapters"][ch]
            verified.append(prev)
            continue
        record = verify_chapter(
            row,
            genre=genre,
            char_map_path=char_map_path,
            slug=slug,
            ollama_url=ollama_url,
            judge_sample=judge_sample,
            auto_repair=auto_repair,
            pilot_mode=pilot_mode,
        )
        ch_key = str(record["chapter_number"])
        state.setdefault("chapters", {})[ch_key] = {
            "chapter_number": record["chapter_number"],
            "passed": record["passed"],
            "verified_at": record["at"],
            "chapter_updated_at": str(row.get("updated_at") or ""),
            "blocking": record.get("blocking"),
            "sample": record.get("sample", "")[:200],
            "action": record.get("action"),
            "verify_version": VERIFY_VERSION,
        }
        verified.append(record)

    _save_state(state)
    all_records = [
        v for v in state.get("chapters", {}).values()
        if isinstance(v, dict) and v.get("chapter_number")
    ]
    _write_summary(all_records, from_ch=from_chapter, to_ch=to_chapter)
    return verified


def _bulk_mode_blocks_auto_repair() -> bool:
    """Bulk progress must not be wiped by verify→retranslate loops."""
    import os

    if os.environ.get("VERIFY_FORCE_REPAIR", "").strip().lower() in ("1", "true", "yes"):
        return False
    if os.environ.get("BULK_MODE", "").strip().lower() in ("1", "true", "yes"):
        return True
    if os.environ.get("VERIFY_REPAIR", "0").strip() == "0":
        # Default for host watch scripts: monitor-only unless VERIFY_REPAIR=1.
        # Still allow explicit repair when caller omits --no-repair AND VERIFY_REPAIR=1.
        pass
    try:
        from story_db.story_pipeline_db import repository as repo

        meta = (repo.get_story_by_id(STORY_ID) or {}).get("metadata") or {}
        if str(meta.get("quality_pilot_status") or "").lower() == "bulk":
            return True
        from_ch = int(meta.get("quality_pilot_from") or 0)
        to_ch = int(meta.get("quality_pilot_to") or 0)
        if to_ch - from_ch + 1 > int(os.environ.get("STAGE_WIDEN_MAX", "4")):
            return True
    except Exception:  # noqa: BLE001
        pass
    return False


def main() -> int:
    parser = argparse.ArgumentParser(description="Auto-verify polished Regressor pilot chapters")
    parser.add_argument("--from-chapter", type=int, default=1)
    parser.add_argument("--to-chapter", type=int, default=10)
    parser.add_argument("--ollama-url", default="http://127.0.0.1:11434")
    parser.add_argument("--judge-sample", type=int, default=1)
    parser.add_argument(
        "--pilot",
        action="store_true",
        help="Pilot gate: tiers 0–1 only, no LLM judge (matches soft-save criteria)",
    )
    parser.add_argument("--no-repair", action="store_true")
    parser.add_argument(
        "--force-repair",
        action="store_true",
        help="Allow auto-repair even in bulk mode (dangerous: wipes polished text).",
    )
    parser.add_argument("--watch", action="store_true")
    parser.add_argument("--interval", type=int, default=90)
    args = parser.parse_args()

    auto_repair = not args.no_repair
    if auto_repair and not args.force_repair and _bulk_mode_blocks_auto_repair():
        print(
            "[VERIFY] bulk mode — auto-repair disabled (use --force-repair to override)",
            flush=True,
        )
        auto_repair = False

    def _once() -> int:
        records = run_verify_pass(
            from_chapter=args.from_chapter,
            to_chapter=args.to_chapter,
            ollama_url=args.ollama_url,
            judge_sample=args.judge_sample,
            auto_repair=auto_repair,
            pilot_mode=args.pilot,
        )
        if not records:
            print("[VERIFY] no new polished chapters to verify", flush=True)
            return 0
        failed = sum(1 for r in records if not r.get("passed"))
        return 1 if failed else 0

    if args.watch:
        print(
            f"[VERIFY] watch ch{args.from_chapter}-{args.to_chapter} "
            f"every {args.interval}s → {_log_dir()}/quality-verdict.jsonl",
            flush=True,
        )
        while True:
            _once()
            time.sleep(max(30, args.interval))
    return _once()


if __name__ == "__main__":
    raise SystemExit(main())
