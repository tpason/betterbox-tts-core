#!/usr/bin/env python3
"""Closed-loop Regressor pilot: polish + verify + term-fix + next-stage.

Runs alongside polish_worker (does not replace it). One process supervises:
  - keep worker + verify watch alive for current quality_pilot_from/to
  - pilot verify (--no-repair) on each new polished chapter
  - term-fix after qa=passed
  - next-stage when current range is 100% passed and queue idle

Usage:
  viterbox/venv/bin/python scripts/story_pipeline/regressor_auto_supervisor.py
  viterbox/venv/bin/python scripts/story_pipeline/regressor_auto_supervisor.py --once
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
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

from story_db.story_pipeline_db import repository as repo
from story_db.story_pipeline_db.db import connect

STORY_ID = "1a1af87a-e85e-476f-87b7-1aeac2dadb1d"
DEFAULT_LOG_DIR = Path("/tmp/betterbox-regressor")
DEFAULT_INTERVAL = 90


def _log(msg: str) -> None:
    line = f"[SUPERVISOR] {datetime.now(timezone.utc).isoformat()} {msg}"
    print(line, flush=True)
    log_dir = Path(os.environ.get("LOG_DIR", str(DEFAULT_LOG_DIR)))
    log_dir.mkdir(parents=True, exist_ok=True)
    with (log_dir / "supervisor.log").open("a", encoding="utf-8") as f:
        f.write(line + "\n")


def _log_dir() -> Path:
    return Path(os.environ.get("LOG_DIR", str(DEFAULT_LOG_DIR)))


def _state_path() -> Path:
    return _log_dir() / "auto_supervisor_state.json"


def _load_state() -> dict[str, Any]:
    p = _state_path()
    if not p.exists():
        return {"term_fixed_at": {}, "last_stage": ""}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {"term_fixed_at": {}, "last_stage": ""}


def _save_state(state: dict[str, Any]) -> None:
    _state_path().parent.mkdir(parents=True, exist_ok=True)
    _state_path().write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def _stage_bounds() -> tuple[int, int]:
    story = repo.get_story_by_id(STORY_ID) or {}
    meta = story.get("metadata") or {}
    from_ch = int(meta.get("quality_pilot_from") or os.environ.get("PILOT_FROM", "11"))
    to_ch = int(meta.get("quality_pilot_to") or os.environ.get("PILOT_TO", "12"))
    return from_ch, to_ch


def _is_bulk_mode(from_ch: int | None = None, to_ch: int | None = None) -> bool:
    if os.environ.get("BULK_MODE", "").strip().lower() in ("1", "true", "yes"):
        return True
    story = repo.get_story_by_id(STORY_ID) or {}
    meta = story.get("metadata") or {}
    if str(meta.get("quality_pilot_status") or "").lower() == "bulk":
        return True
    fc, tc = from_ch, to_ch
    if fc is None or tc is None:
        fc, tc = _stage_bounds()
    return (int(tc) - int(fc) + 1) > int(os.environ.get("STAGE_WIDEN_MAX", "4"))


def _stage_stats(from_ch: int, to_ch: int) -> dict[str, int]:
    with connect() as conn:
        row = conn.execute(
            """
            SELECT
              count(*)::int AS need,
              count(*) FILTER (WHERE is_polished)::int AS polished,
              count(*) FILTER (WHERE is_polished AND quality_status = 'passed')::int AS passed
            FROM chapters
            WHERE story_id = %s::uuid AND chapter_number BETWEEN %s AND %s
            """,
            (STORY_ID, from_ch, to_ch),
        ).fetchone()
        jobs = conn.execute(
            """
            SELECT
              count(*) FILTER (WHERE j.status = 'pending')::int AS pending,
              count(*) FILTER (WHERE j.status = 'running')::int AS running,
              count(*) FILTER (WHERE j.status = 'failed')::int AS failed
            FROM story_jobs j
            JOIN chapters c ON c.id = j.chapter_id
            WHERE j.story_id = %s::uuid AND j.job_type = 'polish_chapter'
              AND c.chapter_number BETWEEN %s AND %s
            """,
            (STORY_ID, from_ch, to_ch),
        ).fetchone()
    return {
        "need": int(row["need"]),
        "polished": int(row["polished"]),
        "passed": int(row["passed"]),
        "pending": int(jobs["pending"]),
        "running": int(jobs["running"]),
        "failed": int(jobs["failed"]),
    }


def _clear_spurious_qa_failures(from_ch: int, to_ch: int) -> int:
    """Unpolished chapters should not keep qa=failed from premature verify repair."""
    with connect() as conn:
        n = conn.execute(
            """
            UPDATE chapters SET
              quality_status = NULL,
              quality_last_action = NULL,
              updated_at = now()
            WHERE story_id = %s::uuid
              AND chapter_number BETWEEN %s AND %s
              AND is_polished = FALSE
              AND quality_status IN ('failed', 'failed_manual')
            """,
            (STORY_ID, from_ch, to_ch),
        ).rowcount
    return int(n or 0)


def _process_running() -> bool:
    return subprocess.run(
        ["pgrep", "-f", f"polish_worker.py.*{STORY_ID}"],
        capture_output=True,
    ).returncode == 0


def _verify_watch_running(from_ch: int, to_ch: int) -> bool:
    pat = f"regressor_auto_verify.py.*--from-chapter {from_ch}.*--to-chapter {to_ch}"
    return subprocess.run(["pgrep", "-f", pat], capture_output=True).returncode == 0


def _start_worker(from_ch: int, to_ch: int) -> None:
    env = {
        **os.environ,
        "PILOT_FROM": str(from_ch),
        "PILOT_TO": str(to_ch),
        "SKIP_PREPARE": "1",
        "START_VERIFY": "0",
        "AUTO_ENQUEUE_LIMIT": os.environ.get("AUTO_ENQUEUE_LIMIT", "20"),
    }
    subprocess.Popen(
        ["bash", str(ROOT / "scripts/start_regressor_phase1_worker.sh")],
        cwd=ROOT,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    _log(f"started worker ch{from_ch}-{to_ch}")


def _start_verify_watch(from_ch: int, to_ch: int, ollama_url: str, interval: int) -> None:
    log_dir = os.environ.get("LOG_DIR", str(DEFAULT_LOG_DIR))
    subprocess.Popen(
        [
            sys.executable,
            "-u",
            str(SCRIPT_DIR / "regressor_auto_verify.py"),
            "--from-chapter",
            str(from_ch),
            "--to-chapter",
            str(to_ch),
            "--ollama-url",
            ollama_url,
            "--pilot",
            "--no-repair",
            "--watch",
            "--interval",
            str(interval),
        ],
        cwd=ROOT,
        env={**os.environ, "PYTHONPATH": str(ROOT)},
        stdout=open(f"{log_dir}/verify.log", "a", encoding="utf-8"),
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )
    _log(f"started verify watch ch{from_ch}-{to_ch} interval={interval}s")


def _run_verify_once(from_ch: int, to_ch: int, ollama_url: str) -> None:
    subprocess.run(
        [
            sys.executable,
            str(SCRIPT_DIR / "regressor_auto_verify.py"),
            "--from-chapter",
            str(from_ch),
            "--to-chapter",
            str(to_ch),
            "--ollama-url",
            ollama_url,
            "--pilot",
            "--no-repair",
        ],
        cwd=ROOT,
        env={**os.environ, "PYTHONPATH": str(ROOT)},
        check=False,
    )


def _run_term_fix(from_ch: int, to_ch: int, ollama_url: str, state: dict[str, Any]) -> None:
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT chapter_number, updated_at
            FROM chapters
            WHERE story_id = %s::uuid
              AND chapter_number BETWEEN %s AND %s
              AND is_polished = TRUE
              AND quality_status = 'passed'
            ORDER BY chapter_number
            """,
            (STORY_ID, from_ch, to_ch),
        ).fetchall()

    fixed_at: dict[str, str] = dict(state.get("term_fixed_at") or {})
    need_chapters: list[int] = []
    for row in rows:
        ch = int(row["chapter_number"])
        updated = str(row["updated_at"] or "")
        if fixed_at.get(str(ch)) != updated:
            need_chapters.append(ch)

    if not need_chapters:
        return

    lo, hi = min(need_chapters), max(need_chapters)
    _log(f"term-fix ch{lo}-{hi} ({len(need_chapters)} chapter(s))")
    subprocess.run(
        [
            sys.executable,
            str(SCRIPT_DIR / "regressor_quality_pilot.py"),
            "--ollama-url",
            ollama_url,
            "term-fix",
            "--from-chapter",
            str(lo),
            "--to-chapter",
            str(hi),
        ],
        cwd=ROOT,
        env={**os.environ, "PYTHONPATH": str(ROOT)},
        check=False,
    )

    with connect() as conn:
        for ch in need_chapters:
            row = conn.execute(
                """
                SELECT updated_at FROM chapters
                WHERE story_id = %s::uuid AND chapter_number = %s
                """,
                (STORY_ID, ch),
            ).fetchone()
            if row:
                fixed_at[str(ch)] = str(row["updated_at"] or "")
    state["term_fixed_at"] = fixed_at
    _save_state(state)


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _run_soft_edit_improve(from_ch: int, to_ch: int, state: dict[str, Any]) -> None:
    """Scan polished window for stiff surfaces → grow pack → optional DB apply.

    Opt-in via SOFT_EDIT_IMPROVE=1. Bulk-safe: no retranslate.
    """
    if not _env_bool("SOFT_EDIT_IMPROVE", False):
        return
    every_n = max(1, int(os.environ.get("SOFT_EDIT_IMPROVE_EVERY_N", "10") or "10"))
    window = max(every_n, int(os.environ.get("SOFT_EDIT_IMPROVE_WINDOW", "20") or "20"))
    with connect() as conn:
        row = conn.execute(
            """
            SELECT count(*) FILTER (WHERE is_polished)::int AS polished,
                   coalesce(max(chapter_number) FILTER (WHERE is_polished), 0)::int AS max_pol
            FROM chapters
            WHERE story_id = %s::uuid AND chapter_number BETWEEN %s AND %s
            """,
            (STORY_ID, from_ch, to_ch),
        ).fetchone()
    polished = int(row["polished"] or 0)
    max_pol = int(row["max_pol"] or 0)
    last = int(state.get("soft_edit_improve_polished") or 0)
    if last > 0 and (polished - last) < every_n:
        return
    if max_pol <= 0:
        return
    lo = max(from_ch, max_pol - window + 1)
    hi = max_pol
    append = _env_bool("SOFT_EDIT_IMPROVE_APPEND_SURFACES", False)
    apply_text = _env_bool("SOFT_EDIT_IMPROVE_APPLY_TEXT", False)
    _log(
        f"soft-edit improve ch{lo}-{hi} polished={polished} "
        f"append={int(append)} apply={int(apply_text)}"
    )
    cmd = [
        sys.executable,
        str(SCRIPT_DIR / "soft_edit_improve_loop.py"),
        "--story-id",
        STORY_ID,
        "--from-chapter",
        str(lo),
        "--to-chapter",
        str(hi),
        "--min-count",
        str(int(os.environ.get("SOFT_EDIT_IMPROVE_MIN_COUNT", "2") or "2")),
        "--json",
    ]
    if append:
        cmd.append("--append-surfaces")
    if apply_text:
        cmd.extend(["--apply-text", "--human-approved-overwrite"])
    proc = subprocess.run(
        cmd,
        cwd=ROOT,
        env={**os.environ, "PYTHONPATH": str(ROOT)},
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        _log(f"soft-edit improve failed rc={proc.returncode}: {(proc.stderr or '')[:300]}")
        return
    try:
        report = json.loads(proc.stdout.strip().split("\n")[-1] if proc.stdout else "{}")
    except json.JSONDecodeError:
        report = {}
    state["soft_edit_improve_polished"] = polished
    state["soft_edit_improve_at"] = datetime.now(timezone.utc).isoformat()
    state["soft_edit_improve_last"] = {
        "range": [lo, hi],
        "candidates": len(report.get("candidates") or []),
        "appended": len(report.get("appended") or []),
        "written": (report.get("apply") or {}).get("written"),
    }
    _log(
        f"soft-edit improve done candidates={state['soft_edit_improve_last']['candidates']} "
        f"appended={state['soft_edit_improve_last']['appended']} "
        f"written={state['soft_edit_improve_last']['written']}"
    )


def _reset_stale_jobs() -> int:
    if _process_running():
        return 0
    minutes = int(os.environ.get("STALE_JOB_MINUTES", "30"))
    n = repo.reset_stale_running_jobs("polish_chapter", stale_after_minutes=minutes)
    if n:
        _log(f"reset {n} stale running job(s) (>{minutes}m, worker down)")
    return n


def _list_stage_problems(from_ch: int, to_ch: int) -> dict[str, Any]:
    """Chapters/jobs that block stage completion."""
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT c.chapter_number, c.is_polished, c.quality_status,
                   j.status AS job_status, j.last_error
            FROM chapters c
            LEFT JOIN story_jobs j ON j.chapter_id = c.id AND j.job_type = 'polish_chapter'
            WHERE c.story_id = %s::uuid AND c.chapter_number BETWEEN %s AND %s
            ORDER BY c.chapter_number
            """,
            (STORY_ID, from_ch, to_ch),
        ).fetchall()
    qa_failed: list[int] = []
    job_failed: list[int] = []
    unpolished: list[int] = []
    for row in rows:
        ch = int(row["chapter_number"])
        if row["quality_status"] in ("failed", "failed_manual"):
            qa_failed.append(ch)
        if row["job_status"] == "failed":
            job_failed.append(ch)
        if not row["is_polished"] and row["job_status"] in (None, "pending", "failed"):
            unpolished.append(ch)
    return {
        "qa_failed": qa_failed,
        "job_failed": job_failed,
        "unpolished": unpolished,
        "signature": f"{from_ch}-{to_ch}:qa={qa_failed}:jobs={job_failed}",
    }


def _run_learn_improve(from_ch: int, to_ch: int, ollama_url: str) -> None:
    _log(f"learn+improve ch{from_ch}-{to_ch}")
    subprocess.run(
        [
            sys.executable,
            str(SCRIPT_DIR / "regressor_quality_pilot.py"),
            "--ollama-url",
            ollama_url,
            "learn",
            "--from-chapter",
            str(from_ch),
            "--to-chapter",
            str(to_ch),
        ],
        cwd=ROOT,
        env={**os.environ, "PYTHONPATH": str(ROOT)},
        check=False,
    )
    subprocess.run(
        [
            sys.executable,
            str(SCRIPT_DIR / "regressor_quality_pilot.py"),
            "--ollama-url",
            ollama_url,
            "improve",
            "--from-chapter",
            str(from_ch),
            "--to-chapter",
            str(to_ch),
            "--repair",
        ],
        cwd=ROOT,
        env={**os.environ, "PYTHONPATH": str(ROOT)},
        check=False,
    )


def _run_verify_apply(from_ch: int, to_ch: int, ollama_url: str) -> int:
    _log(f"verify --apply ch{from_ch}-{to_ch}")
    env = {**os.environ, "PYTHONPATH": str(ROOT)}
    if _is_bulk_mode(from_ch, to_ch):
        env["BULK_MODE"] = "1"
    return subprocess.run(
        [
            sys.executable,
            str(SCRIPT_DIR / "regressor_quality_pilot.py"),
            "--ollama-url",
            ollama_url,
            "verify",
            "--from-chapter",
            str(from_ch),
            "--to-chapter",
            str(to_ch),
            "--apply",
            "--no-worker",
        ],
        cwd=ROOT,
        env=env,
        check=False,
    ).returncode


def _maybe_auto_repair(
    from_ch: int,
    to_ch: int,
    ollama_url: str,
    stats: dict[str, int],
    state: dict[str, Any],
    *,
    enabled: bool,
) -> bool:
    """When queue idle but stage incomplete → learn, improve, re-enqueue."""
    if not enabled:
        return False
    bulk = _is_bulk_mode(from_ch, to_ch)
    if bulk and _process_running():
        _log("bulk mode + worker active — skip auto-repair (no range-wide prepare)")
        return False
    if stats["pending"] or stats["running"]:
        stuck = _job_stuck_signature(from_ch, to_ch)
        if stuck and state.get("last_stuck_sig") != stuck:
            _log(f"stuck job detected: {stuck[:120]} — forcing learn/repair")
            state["last_stuck_sig"] = stuck
            _save_state(state)
            _run_learn_improve(from_ch, to_ch, ollama_url)
            if not bulk:
                _run_verify_apply(from_ch, to_ch, ollama_url)
            return True
        return False
    if stats["passed"] >= stats["need"] and stats["need"] > 0:
        return False
    problems = _list_stage_problems(from_ch, to_ch)
    if not problems["qa_failed"] and not problems["job_failed"] and not problems["unpolished"]:
        return False
    sig = problems["signature"]
    if state.get("last_repair_sig") == sig:
        # Re-try if jobs failed and worker is down (stuck after worker retries).
        if not problems["job_failed"] or _process_running():
            return False
        _log("auto-repair retry (failed jobs, worker idle)")
    _log(f"auto-repair problems qa_failed={problems['qa_failed']} job_failed={problems['job_failed']}")
    _run_learn_improve(from_ch, to_ch, ollama_url)
    _run_verify_apply(from_ch, to_ch, ollama_url)
    state["last_repair_sig"] = sig
    state["last_repair_at"] = datetime.now(timezone.utc).isoformat()
    _save_state(state)
    return True


def _stage_passes_full_verify(from_ch: int, to_ch: int, ollama_url: str) -> bool:
    rc = subprocess.run(
        [
            sys.executable,
            str(SCRIPT_DIR / "regressor_quality_pilot.py"),
            "--ollama-url",
            ollama_url,
            "verify",
            "--from-chapter",
            str(from_ch),
            "--to-chapter",
            str(to_ch),
        ],
        cwd=ROOT,
        env={**os.environ, "PYTHONPATH": str(ROOT)},
        check=False,
        capture_output=True,
        text=True,
    ).returncode
    return rc == 0


def _job_stuck_signature(from_ch: int, to_ch: int) -> str | None:
    """Failed job with repeated last_error — not stale errors while worker is active."""
    if _process_running():
        return None
    with connect() as conn:
        row = conn.execute(
            """
            SELECT c.chapter_number, j.attempts, j.last_error, j.status
            FROM story_jobs j
            JOIN chapters c ON c.id = j.chapter_id
            WHERE j.story_id = %s::uuid AND j.job_type = 'polish_chapter'
              AND c.chapter_number BETWEEN %s AND %s
              AND j.status = 'failed'
              AND j.last_error IS NOT NULL AND j.last_error != ''
            ORDER BY j.attempts DESC
            LIMIT 1
            """,
            (STORY_ID, from_ch, to_ch),
        ).fetchone()
    if not row or int(row["attempts"] or 0) < 2:
        return None
    return f"ch{row['chapter_number']}:{row['last_error']}"


def _maybe_advance_stage(ollama_url: str) -> bool:
    from regressor_quality_pilot import cmd_next_stage

    rc = cmd_next_stage(argparse.Namespace(ollama_url=ollama_url, char_map_to=100))
    if rc != 0:
        return False
    from_ch, to_ch = _stage_bounds()
    _log(f"advanced stage → ch{from_ch}-{to_ch}")
    state = _load_state()
    state["last_stage"] = f"{from_ch}-{to_ch}"
    state["term_fixed_at"] = {}
    _save_state(state)
    return True


def run_cycle(*, ollama_url: str, interval: int, auto_repair: bool = True) -> None:
    from_ch, to_ch = _stage_bounds()
    stats = _stage_stats(from_ch, to_ch)
    cleared = _clear_spurious_qa_failures(from_ch, to_ch)
    if cleared:
        _log(f"cleared {cleared} spurious qa=failed on unpolished chapter(s)")

    _reset_stale_jobs()

    queue_busy = stats["pending"] + stats["running"] > 0
    if queue_busy and not _process_running():
        _start_worker(from_ch, to_ch)
    elif stats["polished"] < stats["need"] and not _process_running():
        _start_worker(from_ch, to_ch)

    if not _verify_watch_running(from_ch, to_ch):
        subprocess.run(["pkill", "-f", "regressor_auto_verify.py.*watch"], check=False)
        time.sleep(1)
        _start_verify_watch(from_ch, to_ch, ollama_url, interval)

    _run_verify_once(from_ch, to_ch, ollama_url)
    state = _load_state()
    _run_term_fix(from_ch, to_ch, ollama_url, state)
    _run_soft_edit_improve(from_ch, to_ch, state)
    _save_state(state)

    stats = _stage_stats(from_ch, to_ch)
    if _maybe_auto_repair(from_ch, to_ch, ollama_url, stats, state, enabled=auto_repair):
        if not _process_running():
            _start_worker(from_ch, to_ch)
        stats = _stage_stats(from_ch, to_ch)

    _log(
        f"stage ch{from_ch}-{to_ch}: passed {stats['passed']}/{stats['need']} "
        f"polished={stats['polished']} jobs pending={stats['pending']} running={stats['running']}"
    )

    stage_key = f"{from_ch}-{to_ch}"
    bulk_mode = _is_bulk_mode(from_ch, to_ch)
    stage_span = to_ch - from_ch + 1
    if (
        stats["passed"] >= stats["need"]
        and stats["need"] > 0
        and stats["pending"] == 0
        and stats["running"] == 0
    ):
        if not _stage_passes_full_verify(from_ch, to_ch, ollama_url):
            _log(f"stage {stage_key} qa=passed but health verify not clean — skip widen")
            return
        if bulk_mode or stage_span > int(os.environ.get("STAGE_WIDEN_MAX", "4")):
            _log(f"bulk/stage {stage_key} complete — {stats['passed']}/{stats['need']} passed (no widen)")
            return
        _log(f"stage {stage_key} complete — widening")
        if _maybe_advance_stage(ollama_url):
            new_from, new_to = _stage_bounds()
            state = _load_state()
            state["last_repair_sig"] = ""
            _save_state(state)
            subprocess.run(["pkill", "-f", f"polish_worker.py.*{STORY_ID}"], check=False)
            time.sleep(2)
            _start_worker(new_from, new_to)
            subprocess.run(["pkill", "-f", "regressor_auto_verify.py.*watch"], check=False)
            time.sleep(1)
            _start_verify_watch(new_from, new_to, ollama_url, interval)


def main() -> int:
    parser = argparse.ArgumentParser(description="Auto supervisor: polish + verify + term-fix + next-stage")
    parser.add_argument("--ollama-url", default=os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434"))
    parser.add_argument("--interval", type=int, default=int(os.environ.get("SUPERVISOR_INTERVAL", DEFAULT_INTERVAL)))
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--no-auto-repair", action="store_true")
    args = parser.parse_args()

    lock_path = _log_dir() / "supervisor.lock"
    try:
        import fcntl
        lock_file = open(lock_path, "w", encoding="utf-8")
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        _log("another supervisor already running — exit")
        return 0

    auto_repair = not args.no_auto_repair

    if args.once:
        run_cycle(ollama_url=args.ollama_url, interval=args.interval, auto_repair=auto_repair)
        return 0

    _log(f"loop interval={args.interval}s auto_repair={auto_repair} log={_state_path().parent}")
    # First cycle immediately (catch up if stage completed while supervisor was down)
    try:
        run_cycle(ollama_url=args.ollama_url, interval=args.interval, auto_repair=auto_repair)
    except Exception as exc:  # noqa: BLE001
        _log(f"cycle error: {exc}")
    while True:
        try:
            run_cycle(ollama_url=args.ollama_url, interval=args.interval, auto_repair=auto_repair)
        except Exception as exc:  # noqa: BLE001
            _log(f"cycle error: {exc}")
        time.sleep(max(30, args.interval))


if __name__ == "__main__":
    raise SystemExit(main())
