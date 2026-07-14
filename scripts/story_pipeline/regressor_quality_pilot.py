#!/usr/bin/env python3
"""Quality pilot for *Truyện Người Hồi Quy Tu Chân* — fast-fail staged validation.

Stage 1: ch1-2 → if pass, stage 2: ch3-4 → … → bulk ch11+.

Closed-loop flow (quality_improvement_flow.py):
  analyze → improve (glossary + char-map + catchup) → repair → re-translate/polish

Usage:
  regressor_quality_pilot.py status | prepare | analyze | improve | run | audit | learn
  regressor_quality_pilot.py term-fix       # post-verify glossary/pronoun pass (passed chapters only)
  regressor_quality_pilot.py next-stage   # widen pilot +2 after current stage passes
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = Path(__file__).resolve().parent
for p in (str(ROOT), str(SCRIPT_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from genre_prompts import find_char_map_file, resolve_genre_from_context
from repair_context_quality import repair_char_map
from story_db.story_pipeline_db import repository as repo
from story_db.story_pipeline_db.db import connect
from story_memory import reconcile_story_glossary_on_disk

STORY_ID = "1a1af87a-e85e-476f-87b7-1aeac2dadb1d"
STORY_TITLE = "Truyện Người Hồi Quy Tu Chân"
DEFAULT_GENRE = "korean_cultivation"
PILOT_FROM = 1
PILOT_TO = 2  # fast-fail: validate ch1-2 before widening to 3-4, then bulk
STAGE_STEP = 2
CHAR_MAP_TO = 100
PASS_THRESHOLD = 1.0  # every chapter in pilot range must pass before next stage / bulk


def _py() -> str:
    return sys.executable


def _story() -> dict[str, Any]:
    story = repo.get_story_by_id(STORY_ID)
    if not story:
        raise SystemExit(f"story not found: {STORY_ID}")
    return story


def _slug(story: dict[str, Any]) -> str:
    meta = story.get("metadata") or {}
    return str(meta.get("slug") or story.get("source_story_id") or "")


def cmd_status(args: argparse.Namespace) -> int:
    story = _story()
    meta = story.get("metadata") or {}
    with connect() as conn:
        row = conn.execute(
            """
            SELECT
              count(*) FILTER (WHERE is_translated)::int AS translated,
              count(*) FILTER (WHERE is_polished)::int AS polished,
              count(*)::int AS total,
              count(*) FILTER (WHERE quality_status = 'passed')::int AS qa_passed,
              count(*) FILTER (WHERE quality_status IN ('failed', 'failed_manual'))::int AS qa_failed
            FROM chapters WHERE story_id = %s::uuid
            """,
            (STORY_ID,),
        ).fetchone()
        pilot = conn.execute(
            """
            SELECT chapter_number, is_translated, is_polished, quality_status
            FROM chapters
            WHERE story_id = %s::uuid AND chapter_number BETWEEN %s AND %s
            ORDER BY chapter_number
            """,
            (STORY_ID, args.from_chapter or PILOT_FROM, args.to_chapter or PILOT_TO),
        ).fetchall()
        jobs = conn.execute(
            """
            SELECT status, count(*)::int n FROM story_jobs
            WHERE story_id = %s::uuid
              AND job_type IN ('polish_chapter', 'translate_chapter')
            GROUP BY status
            """,
            (STORY_ID,),
        ).fetchall()

    print(f"Story: {story.get('title')} ({STORY_ID})")
    print(
        f"Progress: translated={row['translated']}/{row['total']} "
        f"polished={row['polished']} qa_passed={row['qa_passed']} qa_failed={row['qa_failed']}"
    )
    print(
        f"Context: char_map_to_ch={meta.get('char_map_updated_to_chapter')} "
        f"glossary_fail_ch={meta.get('glossary_failed_at_chapter')}"
    )
    if jobs:
        print("Jobs:", ", ".join(f"{r['status']}={r['n']}" for r in jobs))
    print(f"\nPilot ch{args.from_chapter or PILOT_FROM}–{args.to_chapter or PILOT_TO}:")
    passed_in_range = sum(1 for r in pilot if r["is_polished"] and r["quality_status"] == "passed")
    need = (args.to_chapter or PILOT_TO) - (args.from_chapter or PILOT_FROM) + 1
    for r in pilot:
        print(
            f"  ch{r['chapter_number']:>3} "
            f"tr={'Y' if r['is_translated'] else 'n'} "
            f"pol={'Y' if r['is_polished'] else 'n'} "
            f"qa={r['quality_status'] or '-'}"
        )
    stage = meta.get("quality_pilot_stage") or f"{meta.get('quality_pilot_from', PILOT_FROM)}-{meta.get('quality_pilot_to', PILOT_TO)}"
    print(f"\nStage: {stage} | passed {passed_in_range}/{need} (need {PASS_THRESHOLD:.0%} = all in range)")
    if passed_in_range >= need:
        print(f"  → OK widen: regressor_quality_pilot.py next-stage")
    else:
        print("  → Fix + prepare current range before widening")
    return 0


def _is_bulk_mode(from_ch: int | None = None, to_ch: int | None = None) -> bool:
    import os

    if os.environ.get("BULK_MODE", "").strip().lower() in ("1", "true", "yes"):
        return True
    story = _story()
    meta = story.get("metadata") or {}
    if str(meta.get("quality_pilot_status") or "").lower() == "bulk":
        return True
    fc = int(from_ch if from_ch is not None else meta.get("quality_pilot_from") or PILOT_FROM)
    tc = int(to_ch if to_ch is not None else meta.get("quality_pilot_to") or PILOT_TO)
    return (tc - fc + 1) > int(os.environ.get("STAGE_WIDEN_MAX", "4"))


def _reset_pilot_chapters(
    from_ch: int,
    to_ch: int,
    *,
    dry_run: bool,
    skip_passed: bool = True,
    only_chapters: list[int] | None = None,
) -> dict[str, int]:
    skip_sql = " AND quality_status IS DISTINCT FROM 'passed'" if skip_passed else ""
    if only_chapters:
        ch_filter = "AND chapter_number = ANY(%s)"
        ch_params: tuple[Any, ...] = (STORY_ID, only_chapters)
        job_ch_filter = "AND c.chapter_number = ANY(%s)"
        job_skip_sql = skip_sql.replace("quality_status", "c.quality_status")
    else:
        ch_filter = "AND chapter_number BETWEEN %s AND %s"
        ch_params = (STORY_ID, from_ch, to_ch)
        job_ch_filter = "AND c.chapter_number BETWEEN %s AND %s"
        job_skip_sql = skip_sql.replace("quality_status", "c.quality_status")
    with connect() as conn:
        if dry_run:
            n = conn.execute(
                f"""
                SELECT count(*)::int FROM chapters
                WHERE story_id = %s::uuid {ch_filter}
                {skip_sql}
                """,
                ch_params,
            ).fetchone()["count"]
            return {"chapters_reset": n, "jobs_reset": 0}
        ch = conn.execute(
            f"""
            UPDATE chapters SET
              is_translated = false,
              is_polished = false,
              translated_text_content = NULL,
              polished_text_content = NULL,
              quality_status = NULL,
              quality_issues = '[]'::jsonb,
              quality_repair_attempts = 0,
              quality_audit_version = 0,
              quality_last_action = NULL,
              updated_at = now()
            WHERE story_id = %s::uuid {ch_filter}
            {skip_sql}
            RETURNING id
            """,
            ch_params,
        ).rowcount
        job_params: tuple[Any, ...]
        if only_chapters:
            job_params = (STORY_ID, only_chapters)
        else:
            job_params = (STORY_ID, from_ch, to_ch)
        jobs = conn.execute(
            f"""
            UPDATE story_jobs j SET
              status = 'pending',
              locked_by = NULL,
              locked_at = NULL,
              attempts = 0,
              run_after = now(),
              finished_at = NULL,
              last_error = NULL,
              priority = 100,
              payload = j.payload - 'quality_repair' - 'repair_action' - 'repair_hints' - 'genre',
              updated_at = now()
            FROM chapters c
            WHERE j.chapter_id = c.id
              AND j.story_id = %s::uuid
              AND j.job_type = 'polish_chapter'
              {job_ch_filter}
              {job_skip_sql}
            RETURNING j.id
            """,
            job_params,
        ).rowcount
    return {"chapters_reset": ch, "jobs_reset": jobs}


def cmd_prepare(args: argparse.Namespace) -> int:
    story = _story()
    slug = _slug(story)
    from_ch = args.from_chapter or PILOT_FROM
    to_ch = args.to_chapter or PILOT_TO

    print(f"[PREPARE] {STORY_TITLE} ch{from_ch}-{to_ch}")

    cm = repair_char_map(STORY_ID, dry_run=args.dry_run)
    print(
        f"  char_map fixes={cm.get('char_map_fixes', 0)} "
        f"issues {cm.get('char_map_issues_before')}→{cm.get('char_map_issues_after')}"
    )

    if args.dry_run:
        from story_memory import load_story_memory, merge_priority_seed_glossary

        mem = load_story_memory(story_id=STORY_ID, slug=slug)
        before = len(mem.glossary)
        _, added = merge_priority_seed_glossary(mem, DEFAULT_GENRE)
        gloss = {
            "ok": bool(mem.directory),
            "directory": str(mem.directory) if mem.directory else "",
            "seed_entries_added": added,
            "glossary_before": before,
            "glossary_after": len(mem.glossary),
        }
    else:
        gloss = reconcile_story_glossary_on_disk(story_id=STORY_ID, slug=slug, genre=DEFAULT_GENRE)
    if gloss.get("ok"):
        print(
            f"  glossary merged dir={gloss.get('directory')} "
            f"+{gloss.get('seed_entries_added', 0)} entries "
            f"({gloss.get('glossary_before')}→{gloss.get('glossary_after')})"
        )
    else:
        print(f"  glossary skip: {gloss.get('error', gloss)}")

    if not args.dry_run:
        from regressor_office_context import seed_regressor_office_learnings
        from quality_catchup import load_catchup, prune_contradictory_replacements, prune_noise_prompt_rules, save_catchup

        mem_dir = gloss.get("directory") or ""
        office = seed_regressor_office_learnings(
            story_id=STORY_ID,
            slug=slug,
            story_memory_dir=mem_dir,
            chapter_number=from_ch,
        )
        print(
            f"  office context seed ok={office.get('ok')} "
            f"rules={office.get('rules_touched')} repl={office.get('replacements_touched')}"
        )
        catchup = load_catchup(story_id=STORY_ID, slug=slug, story_memory_dir=mem_dir)
        pruned = prune_contradictory_replacements(catchup)
        noise = prune_noise_prompt_rules(catchup)
        if pruned or noise:
            save_catchup(catchup)
            if pruned:
                print(f"  catchup pruned {pruned} contradictory replacement(s)")
            if noise:
                print(f"  catchup pruned {noise} noise prompt rule(s)")

    if not args.skip_char_map and not args.dry_run:
        cmd = [
            _py(),
            str(SCRIPT_DIR / "extract_char_map.py"),
            "--story-id", STORY_ID,
            "--from-chapter", "1",
            "--to-chapter", str(args.char_map_to or CHAR_MAP_TO),
            "--text-source", "translated",
            "--sample-chapters", str(args.char_map_sample or 40),
            "--genre", DEFAULT_GENRE,
            "--append-only",
            "--num-ctx", "16384",
            "--ollama-url", args.ollama_url,
        ]
        print(f"  char_map extract ch1-{args.char_map_to or CHAR_MAP_TO} (sample={args.char_map_sample or 40}) …")
        rc = subprocess.run(cmd, cwd=ROOT).returncode
        if rc != 0:
            print(f"  [WARN] extract_char_map exited {rc} — continue with existing map")
    elif args.skip_char_map:
        print("  char_map extract skipped (--skip-char-map)")

    reset = _reset_pilot_chapters(
        from_ch, to_ch, dry_run=args.dry_run, skip_passed=not getattr(args, "force_reset", False)
    )
    print(f"  pilot reset chapters={reset['chapters_reset']} jobs_reset={reset['jobs_reset']}")

    if args.dry_run:
        print("[PREPARE] dry-run complete")
        return 0

    repo.update_story_metadata(STORY_ID, {
        "quality_pilot_status": "prepared",
        "quality_pilot_from": from_ch,
        "quality_pilot_to": to_ch,
        "quality_pilot_stage": f"{from_ch}-{to_ch}",
        "genre": DEFAULT_GENRE,
    })
    print("[PREPARE] done — run batch1:")
    print("  bash scripts/run_regressor_after_batch1.sh")
    return 0


def cmd_learn(args: argparse.Namespace) -> int:
    """Backfill catchup + promote glossary from polished chapters (self-train)."""
    from_ch = args.from_chapter or PILOT_FROM
    to_ch = args.to_chapter or PILOT_TO
    story = _story()
    slug = _slug(story)
    char_map = find_char_map_file(story_id=STORY_ID, slug=slug) or ""
    genre = resolve_genre_from_context(
        str(story.get("category") or ""),
        raw_language=str(story.get("language") or "en"),
        source_code=str(story.get("source_code") or ""),
        char_map_file=char_map,
        title=str(story.get("title") or ""),
    )

    from quality_catchup import promote_learnings_to_glossary, scan_story_and_learn

    if not args.promote_only:
        summary = scan_story_and_learn(
            STORY_ID,
            from_chapter=from_ch,
            to_chapter=to_ch,
            genre=genre,
            char_map=char_map,
            slug=slug,
        )
        print(f"[LEARN] scanned={summary['chapters_scanned']} "
              f"with_issues={summary['chapters_with_issues']} "
              f"catchup_repl={summary['replacements']} rules={summary['prompt_rules']}")

    promoted = promote_learnings_to_glossary(
        story_id=STORY_ID,
        slug=slug,
        genre=genre,
        include_catchup_replacements=True,
    )
    print(f"[LEARN] glossary promoted +{promoted} wrong_translation(s)")
    return 0


def cmd_analyze(args: argparse.Namespace) -> int:
    from quality_improvement_flow import print_flow_report, run_improvement_flow

    summary = run_improvement_flow(
        STORY_ID,
        from_chapter=args.from_chapter or PILOT_FROM,
        to_chapter=args.to_chapter or PILOT_TO,
        apply=False,
        repair=False,
    )
    print_flow_report(summary)
    return 1 if summary.chapters_failed else 0


def cmd_improve(args: argparse.Namespace) -> int:
    from quality_improvement_flow import print_flow_report, run_improvement_flow

    summary = run_improvement_flow(
        STORY_ID,
        from_chapter=args.from_chapter or PILOT_FROM,
        to_chapter=args.to_chapter or PILOT_TO,
        apply=True,
        repair=args.repair,
        dry_run=args.dry_run,
    )
    print_flow_report(summary)
    if summary.chapters_failed and not args.dry_run:
        print("\n[IMPROVE] Context updated — re-run translate/polish cho các chương fail.")
    return 1 if summary.chapters_failed else 0


def cmd_run(args: argparse.Namespace) -> int:
    """Audit gate → analyze/improve context → optional repair enqueue."""
    if not args.skip_audit:
        rc = cmd_audit(argparse.Namespace(
            from_chapter=args.from_chapter,
            to_chapter=args.to_chapter,
            judge_sample=3,
            dry_run=args.dry_run,
            ollama_url="http://127.0.0.1:11434",
        ))
        if rc == 0:
            print("[RUN] Audit passed — có thể bulk hoặc mở rộng range.")
            return 0
    print("[RUN] Audit chưa đạt — chạy improve flow …")
    return cmd_improve(argparse.Namespace(
        from_chapter=args.from_chapter,
        to_chapter=args.to_chapter,
        repair=not args.dry_run,
        dry_run=args.dry_run,
    ))


def cmd_audit(args: argparse.Namespace) -> int:
    from_ch = args.from_chapter or PILOT_FROM
    to_ch = args.to_chapter or PILOT_TO
    cmd = [
        _py(),
        str(SCRIPT_DIR / "quality_audit.py"),
        "--story-id", STORY_ID,
        "--from-chapter", str(from_ch),
        "--to-chapter", str(to_ch),
        "--tiers", "0,1,2",
        "--judge-sample", str(args.judge_sample),
        "--editor-review", "off",
        "--arc-review", "off",
        "--ollama-url", args.ollama_url,
    ]
    if args.dry_run:
        cmd.append("--dry-run")
    print(f"[AUDIT] ch{from_ch}-{to_ch} …")
    proc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
    print(proc.stdout)
    if proc.stderr:
        print(proc.stderr, file=sys.stderr)
    if proc.returncode != 0:
        return proc.returncode

    text = proc.stdout.strip()
    try:
        data = json.loads(text[text.rfind("{") :])
    except json.JSONDecodeError:
        return proc.returncode

    audited = int(data.get("audited") or 0)
    passed = int(data.get("passed") or 0)
    rate = passed / audited if audited else 0.0
    print(f"\n[PILOT] pass_rate={rate:.0%} ({passed}/{audited}) threshold={PASS_THRESHOLD:.0%}")
    if rate >= PASS_THRESHOLD:
        print("[PILOT] OK for bulk — bash scripts/run_regressor_retranslate.sh")
    else:
        print("[PILOT] below threshold — fix glossary/char map, prepare again, re-run batch1")
    return 0 if rate >= PASS_THRESHOLD else 1


def cmd_term_fix(args: argparse.Namespace) -> int:
    """Post-verify term/pronoun fix — only chapters that already passed pilot verify."""
    from story_memory import apply_seed_glossary_replacements, load_story_memory
    from term_fix_pass import needs_term_fix_pass, resolve_quality_genre, run_term_fix_pass

    from_ch = args.from_chapter or PILOT_FROM
    to_ch = args.to_chapter or PILOT_TO
    story = _story()
    slug = _slug(story)
    char_map = find_char_map_file(story_id=STORY_ID, slug=slug) or ""
    genre = resolve_genre_from_context(
        str(story.get("category") or ""),
        raw_language=str(story.get("language") or "en"),
        source_code=str(story.get("source_code") or ""),
        char_map_file=char_map,
        title=str(story.get("title") or ""),
    )
    quality_genre = resolve_quality_genre(genre, char_map, story_id=STORY_ID)
    fix_genre = quality_genre or genre
    story_memory = apply_seed_glossary_replacements(
        load_story_memory(story_id=STORY_ID, slug=slug, char_map_file=char_map),
        fix_genre,
    )
    # Also merge western_fantasy seed for Magic/Mana term drift on cultivation stories.
    if fix_genre == "korean_cultivation":
        story_memory = apply_seed_glossary_replacements(story_memory, "western_fantasy")
    fix_args = argparse.Namespace(
        ollama_url=args.ollama_url,
        num_ctx=args.num_ctx,
        timeout=args.timeout,
        term_fix_max_chars=3200,
        term_fix_story_memory_max_chars=1200,
        vi_model="qwen3:14b",
        model="qwen3:14b",
        retries=3,
        keep_alive="30m",
        min_output_ratio=0.70,
        story_memory_dir="",
        deterministic_only=bool(getattr(args, "deterministic_only", False)),
    )

    with connect() as conn:
        rows = conn.execute(
            """
            SELECT id, chapter_number, polished_text_content, raw_text_content, quality_status
            FROM chapters
            WHERE story_id = %s::uuid
              AND chapter_number BETWEEN %s AND %s
              AND is_polished = TRUE
              AND quality_status IN ('passed', 'pending_audit')
            ORDER BY chapter_number
            """,
            (STORY_ID, from_ch, to_ch),
        ).fetchall()

    if not rows:
        print(f"[TERM_FIX] no passed/pending_audit polished chapters in ch{from_ch}-{to_ch}")
        return 0

    fixed_count = 0
    for row in rows:
        ch = int(row["chapter_number"])
        text = (row["polished_text_content"] or "").strip()
        if not text:
            print(f"[TERM_FIX] ch{ch} skip — empty polished text")
            continue
        if not needs_term_fix_pass(
            text,
            story_memory=story_memory,
            genre=quality_genre or genre,
            char_map_file=char_map,
            story_id=STORY_ID,
            story_slug=slug,
        ):
            print(f"[TERM_FIX] ch{ch} skip — no term-fixable quality issues")
            continue

        if args.dry_run:
            print(f"[TERM_FIX] ch{ch} would run term-fix pass ({len(text)} chars)")
            fixed_count += 1
            continue

        print(f"[TERM_FIX] ch{ch} …")
        fixed = run_term_fix_pass(
            text,
            fix_args,
            genre=quality_genre or genre,
            char_map_file=char_map,
            story_id=STORY_ID,
            story_slug=slug,
            current_chapter=ch,
            source_text=str(row.get("raw_text_content") or ""),
            log=print,
        )
        if fixed.strip() == text:
            print(f"[TERM_FIX] ch{ch} unchanged")
            continue
        from chapter_save_guard import SaveGateError, commit_guarded_chapter_outputs

        gate_args = argparse.Namespace(
            llm_judge="warn",
            quality_gate="block",
            pilot_soft_save=bool(os.environ.get("REGRESSOR_PILOT_SOFT_SAVE", "1").strip().lower() in ("1", "true", "yes")),
        )
        try:
            commit_guarded_chapter_outputs(
                str(row["id"]),
                polished_text=fixed.strip(),
                clear_audio=True,
                verify_kwargs={
                    "genre": quality_genre or genre,
                    "story_id": STORY_ID,
                    "slug": slug,
                    "char_map": char_map,
                    "source_language": str(story.get("language") or "en"),
                    "story_memory_dir": "",
                    "args": gate_args,
                    "novel_engine": False,
                },
            )
        except SaveGateError as exc:
            print(f"[TERM_FIX] ch{ch} save blocked: {', '.join(exc.blocking)}")
            continue
        fixed_count += 1
        print(f"[TERM_FIX] ch{ch} saved ({len(text)} → {len(fixed)} chars)")

    print(f"[TERM_FIX] done — {fixed_count}/{len(rows)} chapter(s) updated")
    return 0


def _cancel_jobs_outside_range(from_ch: int, to_ch: int) -> int:
    with connect() as conn:
        rows = conn.execute(
            """
            DELETE FROM story_jobs j
            USING chapters c
            WHERE j.chapter_id = c.id
              AND j.story_id = %s::uuid
              AND j.job_type IN ('polish_chapter', 'translate_chapter')
              AND j.status IN ('pending', 'running')
              AND (c.chapter_number < %s OR c.chapter_number > %s)
            RETURNING j.id
            """,
            (STORY_ID, from_ch, to_ch),
        ).fetchall()
    return len(rows)


def _reset_stale_running_jobs() -> int:
    return int(repo.reset_stale_running_jobs("polish_chapter", stale_after_minutes=5) or 0)


def _repolish_chapters(
    chapters: list[int],
    *,
    ollama_url: str,
    skip_char_map: bool,
    start_worker: bool,
    skip_prepare: bool = False,
) -> None:
    if not chapters:
        return
    import os

    from_ch, to_ch = min(chapters), max(chapters)
    if skip_prepare:
        reset = _reset_pilot_chapters(
            from_ch,
            to_ch,
            dry_run=False,
            skip_passed=False,
            only_chapters=chapters,
        )
        print(
            f"[REPOLISH] targeted reset chapters={reset['chapters_reset']} "
            f"jobs_reset={reset['jobs_reset']} (skip_prepare)"
        )
    else:
        print(
            f"[REPOLISH] cancelled_outside={_cancel_jobs_outside_range(from_ch, to_ch)} "
            f"stale_reset={_reset_stale_running_jobs()}"
        )
        cmd_prepare(argparse.Namespace(
            from_chapter=from_ch,
            to_chapter=to_ch,
            char_map_to=CHAR_MAP_TO,
            char_map_sample=40,
            skip_char_map=skip_char_map,
            dry_run=False,
            force_reset=True,
            ollama_url=ollama_url,
        ))

    # Novel EN path: polish_worker reads raw_text_content and runs 7-pass (no inline translate here).
    if start_worker:
        worker_sh = ROOT / "scripts" / "start_regressor_phase1_worker.sh"
        env = {
            **os.environ,
            "PILOT_FROM": str(from_ch),
            "PILOT_TO": str(to_ch),
            "SKIP_PREPARE": "1",
            "SKIP_CHAR_MAP": "1",
            "AUTO_ENQUEUE_LIMIT": str(max(2, to_ch - from_ch + 1)),
        }
        print(f"[REPOLISH] starting worker ch{from_ch}-{to_ch} …")
        subprocess.Popen(
            ["bash", str(worker_sh)],
            cwd=ROOT,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )


def cmd_verify(args: argparse.Namespace) -> int:
    """Deterministic audit + ctx check; --apply re-translate/re-polish failed/pending chapters."""
    from audit_pipeline_health import print_report, run_audit

    from_ch = args.from_chapter or PILOT_FROM
    to_ch = args.to_chapter or PILOT_TO
    also = list(getattr(args, "also_chapters", None) or [])

    report = run_audit(
        story_ids=[STORY_ID],
        story_limit=1,
        sample=max(to_ch - from_ch + 1, 10),
        chapter_mode="early",
        from_chapter=from_ch,
        to_chapter=to_ch,
    )
    print_report(report)

    pending: list[int] = []
    failed: list[int] = []
    for s in report.stories:
        for fail in s.sample_failures:
            ch = int(fail.get("chapter") or 0)
            if any("pending" in str(w) for w in (fail.get("warnings") or [])):
                pending.append(ch)
            elif fail.get("blocking"):
                failed.append(ch)

    ctx_ok = report.ctx_high_pct == 0
    need = to_ch - from_ch + 1
    print(
        f"\n[VERIFY] ch{from_ch}-{to_ch} clean={report.clean_chapters}/{need} "
        f"blocking={report.blocking_chapters} pending={len(pending)} "
        f"ctx_70={report.ctx_alert_pct} ctx_80={report.ctx_high_pct}"
    )

    if also:
        ar = run_audit(
            story_ids=[STORY_ID],
            story_limit=1,
            sample=len(also),
            chapter_mode="early",
            from_chapter=min(also),
            to_chapter=max(also),
        )
        print(f"[VERIFY] related ch{min(also)}-{max(also)}: clean={ar.clean_chapters} blocking={ar.blocking_chapters}")
        for s in ar.stories:
            for fail in s.sample_failures:
                if fail.get("blocking"):
                    failed.append(int(fail["chapter"]))

    pilot_ok = report.blocking_chapters == 0 and not pending and ctx_ok and report.chapters_sampled >= need

    if args.apply:
        targets = sorted(set(pending + failed))
        bulk = _is_bulk_mode(from_ch, to_ch)
        if targets or not pilot_ok:
            if not targets:
                if bulk:
                    print(
                        "[VERIFY] bulk mode — no chapter-specific failures; "
                        "skip range-wide prepare (worker owns the queue)"
                    )
                    return 1 if not pilot_ok else 0
                targets = list(range(from_ch, to_ch + 1))
            _repolish_chapters(
                targets,
                ollama_url=args.ollama_url,
                skip_char_map=True,
                start_worker=not args.no_worker,
                skip_prepare=bulk,
            )
        return 0 if pilot_ok else 1

    if report.ctx_alert_pct:
        print(f"[VERIFY] monitor: {report.ctx_alert_pct} job(s) at ctx 70–79%")
    return 0 if pilot_ok else 1


def cmd_preflight(args: argparse.Namespace) -> int:
    """Verify pilot infra + known gates before declaring ready / after deploy."""
    import subprocess as sp

    from cursor_context_bootstrap import audit_context_override_risks, char_map_is_rich
    from regressor_office_context import seed_regressor_office_learnings
    from term_alignment_check import apply_term_alignment_auto_fixes, check_term_alignment

    from_ch = args.from_chapter or PILOT_FROM
    to_ch = args.to_chapter or PILOT_TO
    failures: list[str] = []

    story = _story()
    meta = story.get("metadata") or {}
    slug = _slug(story)
    if not char_map_is_rich(str(meta.get("char_map_content") or "")):
        failures.append("char_map not rich (missing ### per-character blocks)")

    audit = audit_context_override_risks(STORY_ID)
    for f in audit.get("findings", []):
        if f.get("status") == "action_needed":
            failures.append(f"audit: {f.get('area')} — {f.get('detail')}")

    if not args.skip_process_check:
        for name, pat in (
            ("polish_worker", f"polish_worker.py.*{STORY_ID}"),
            ("supervisor", "regressor_auto_supervisor.py"),
        ):
            if sp.run(["pgrep", "-f", pat], capture_output=True).returncode != 0:
                failures.append(f"process not running: {name}")

    # Regression term gate: EN Regression + VI quay lại must auto-fix to hồi quy
    sample_en = "He used Regression to return to the past."
    sample_vi = "Anh ta dùng quay lại để về quá khứ."
    fixed, n = apply_term_alignment_auto_fixes(sample_en, sample_vi, genre=DEFAULT_GENRE)
    if n < 1 or "quay lại" in fixed.lower():
        failures.append("term_alignment auto-fix: quay lại → hồi quy failed")
    if check_term_alignment(sample_en, fixed, genre=DEFAULT_GENRE):
        failures.append(f"term_alignment still blocking after auto-fix: {check_term_alignment(sample_en, fixed, genre=DEFAULT_GENRE)}")

    if args.seed_office and not args.dry_run:
        seed_regressor_office_learnings(story_id=STORY_ID, slug=slug, chapter_number=from_ch)

    if not args.skip_tests:
        rc = sp.run(
            [
                _py(), "-m", "pytest",
                "tests/story_pipeline/test_term_alignment_check.py",
                "tests/story_pipeline/test_golden_term_checklist.py",
                "-q", "--tb=short",
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        if rc.returncode != 0:
            failures.append(f"pytest failed (exit {rc.returncode})")
            print(rc.stdout[-2000:] if rc.stdout else "")
            print(rc.stderr[-1000:] if rc.stderr else "")

    print(f"[PREFLIGHT] ch{from_ch}-{to_ch} story={story.get('title')}")
    if failures:
        for f in failures:
            print(f"  FAIL: {f}")
        return 1
    print("  OK: char_map, processes, term_alignment auto-fix, tests")
    return 0


def cmd_bootstrap_auto(args: argparse.Namespace) -> int:
    """Fully automated context prep (no Cursor): repair + seed + catchup + char-map."""
    from cursor_context_bootstrap import run_bootstrap_auto

    base = argparse.Namespace(
        story_id=STORY_ID,
        from_chapter=args.from_chapter or 1,
        to_chapter=args.to_chapter or 20,
        genre=DEFAULT_GENRE,
        text_source="raw,translated",
        max_chars_per_chapter=12000,
        seed_limit=40,
        max_sample_chars=6000,
        ollama_url=getattr(args, "ollama_url", "http://127.0.0.1:11434"),
        model=getattr(args, "model", "qwen3:14b"),
        num_ctx=getattr(args, "num_ctx", 16384),
        timeout=getattr(args, "timeout", 900),
        char_map_to=getattr(args, "char_map_to", CHAR_MAP_TO),
        char_map_sample=getattr(args, "char_map_sample", 25),
        no_ollama_catchup=getattr(args, "no_ollama_catchup", False),
        no_refresh_char_map=getattr(args, "no_refresh_char_map", False),
        skip_inbox=getattr(args, "skip_inbox", False),
        force_char_map_refresh=getattr(args, "force_char_map_refresh", False),
        dry_run=args.dry_run,
    )
    result = run_bootstrap_auto(base)
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    if args.prepare_after and not args.dry_run:
        return cmd_prepare(argparse.Namespace(
            from_chapter=args.from_chapter or PILOT_FROM,
            to_chapter=args.to_chapter or PILOT_TO,
            char_map_to=args.char_map_to or CHAR_MAP_TO,
            char_map_sample=args.char_map_sample or 40,
            skip_char_map=True,
            dry_run=False,
            force_reset=getattr(args, "force_reset", False),
            ollama_url=getattr(args, "ollama_url", "http://127.0.0.1:11434"),
        ))
    return 0


def cmd_cursor_prep(args: argparse.Namespace) -> int:
    """Export/import Cursor bootstrap pack so Ollama runs headless later."""
    from cursor_context_bootstrap import cmd_export, cmd_import, cmd_ollama, cmd_run

    story = _story()
    slug = _slug(story)
    base = argparse.Namespace(
        story_id=STORY_ID,
        from_chapter=args.from_chapter or PILOT_FROM,
        to_chapter=args.to_chapter or 20,
        genre=DEFAULT_GENRE,
        text_source=getattr(args, "text_source", "raw,translated"),
        max_chars_per_chapter=getattr(args, "max_chars_per_chapter", 12000),
        seed_limit=getattr(args, "seed_limit", 40),
        clean=getattr(args, "clean", False),
        inbox=getattr(args, "inbox", "") or "",
        dry_run=args.dry_run,
        source="cursor_bootstrap",
        open_cursor=getattr(args, "open_cursor", False),
        ollama_fallback=getattr(args, "ollama_fallback", False),
        wait=getattr(args, "wait", 0),
        poll_interval=getattr(args, "poll_interval", 5),
        import_after=getattr(args, "import_after", False),
        ollama_url=getattr(args, "ollama_url", "http://127.0.0.1:11434"),
        model=getattr(args, "model", "qwen3:14b"),
        num_ctx=getattr(args, "num_ctx", 16384),
        timeout=getattr(args, "timeout", 900),
        max_sample_chars=getattr(args, "max_sample_chars", 6000),
    )
    action = args.cursor_action
    if action == "export":
        return cmd_export(base)
    if action == "import":
        return cmd_import(base)
    if action == "ollama":
        base.import_after = getattr(args, "import_after", False)
        return cmd_ollama(base)
    if action == "run":
        base.open_cursor = getattr(args, "open_cursor", True)
        base.ollama_fallback = getattr(args, "ollama_fallback", True)
        base.import_after = getattr(args, "import_after", True)
        return cmd_run(base)
    raise SystemExit(f"unknown cursor-prep action: {action}")


def cmd_next_stage(args: argparse.Namespace) -> int:
    """Widen pilot by STAGE_STEP after current range passes."""
    story = _story()
    meta = story.get("metadata") or {}
    cur_to = int(meta.get("quality_pilot_to") or args.to_chapter or PILOT_TO)
    cur_from = int(meta.get("quality_pilot_from") or args.from_chapter or PILOT_FROM)
    with connect() as conn:
        row = conn.execute(
            """
            SELECT count(*)::int need,
                   count(*) FILTER (WHERE is_polished AND quality_status = 'passed')::int ok
            FROM chapters
            WHERE story_id = %s::uuid AND chapter_number BETWEEN %s AND %s
            """,
            (STORY_ID, cur_from, cur_to),
        ).fetchone()
    need, ok = int(row["need"]), int(row["ok"])
    if ok < need:
        print(f"[NEXT] Stage ch{cur_from}-{cur_to} not passed ({ok}/{need}) — fix before widening")
        return 1
    new_from = cur_to + 1
    new_to = cur_to + STAGE_STEP
    print(f"[NEXT] Stage ch{cur_from}-{cur_to} passed → prepare ch{new_from}-{new_to} (skip passed)")
    return cmd_prepare(argparse.Namespace(
        from_chapter=new_from,
        to_chapter=new_to,
        char_map_to=args.char_map_to if hasattr(args, "char_map_to") else CHAR_MAP_TO,
        char_map_sample=40,
        skip_char_map=True,
        dry_run=False,
        ollama_url=getattr(args, "ollama_url", "http://127.0.0.1:11434"),
    ))


def main() -> int:
    parser = argparse.ArgumentParser(description=f"Quality pilot — {STORY_TITLE}")
    parser.add_argument("--ollama-url", default="http://127.0.0.1:11434")
    sub = parser.add_subparsers(dest="command", required=True)

    st = sub.add_parser("status", help="Show story + pilot chapter state")
    st.add_argument("--from-chapter", type=int, default=PILOT_FROM)
    st.add_argument("--to-chapter", type=int, default=PILOT_TO)

    prep = sub.add_parser("prepare", help="Repair context + reset pilot chapters")
    prep.add_argument("--from-chapter", type=int, default=PILOT_FROM)
    prep.add_argument("--to-chapter", type=int, default=PILOT_TO)
    prep.add_argument("--char-map-to", type=int, default=CHAR_MAP_TO)
    prep.add_argument("--char-map-sample", type=int, default=40)
    prep.add_argument("--skip-char-map", action="store_true")
    prep.add_argument("--dry-run", action="store_true")
    prep.add_argument(
        "--force-reset",
        action="store_true",
        help="Reset even chapters with quality_status=passed",
    )

    aud = sub.add_parser("audit", help="Run quality audit on pilot range")
    aud.add_argument("--from-chapter", type=int, default=PILOT_FROM)
    aud.add_argument("--to-chapter", type=int, default=PILOT_TO)
    aud.add_argument("--judge-sample", type=int, default=3)
    aud.add_argument("--dry-run", action="store_true")

    learn = sub.add_parser("learn", help="Scan QA issues → catchup → promote glossary")
    learn.add_argument("--from-chapter", type=int, default=PILOT_FROM)
    learn.add_argument("--to-chapter", type=int, default=PILOT_TO)
    learn.add_argument("--promote-only", action="store_true", help="Only promote catchup→glossary")

    ana = sub.add_parser("analyze", help="Phân tích lỗi QA: ở đâu, nên sửa thế nào")
    ana.add_argument("--from-chapter", type=int, default=PILOT_FROM)
    ana.add_argument("--to-chapter", type=int, default=PILOT_TO)

    imp = sub.add_parser("improve", help="Analyze + cập nhật glossary/char-map (+ optional repair)")
    imp.add_argument("--from-chapter", type=int, default=PILOT_FROM)
    imp.add_argument("--to-chapter", type=int, default=PILOT_TO)
    imp.add_argument("--repair", action="store_true", help="Enqueue repolish/retranslate sau khi học")
    imp.add_argument("--dry-run", action="store_true")

    run = sub.add_parser("run", help="Flow đầy đủ: audit → improve → repair (current pilot range)")
    run.add_argument("--from-chapter", type=int, default=PILOT_FROM)
    run.add_argument("--to-chapter", type=int, default=PILOT_TO)
    run.add_argument("--skip-audit", action="store_true")
    run.add_argument("--dry-run", action="store_true")

    ver = sub.add_parser("verify", help="Health audit + ctx check; --apply re-translate/re-polish")
    ver.add_argument("--from-chapter", type=int, default=PILOT_FROM)
    ver.add_argument("--to-chapter", type=int, default=PILOT_TO)
    ver.add_argument("--also-chapters", type=int, nargs="*", default=[], help="e.g. 13 15")
    ver.add_argument("--apply", action="store_true", help="Re-translate/re-polish failed or pending chapters")
    ver.add_argument("--no-worker", action="store_true", help="With --apply: enqueue only, do not start worker")

    nxt = sub.add_parser("next-stage", help="Widen pilot +2 chapters after current stage passes")
    nxt.add_argument("--char-map-to", type=int, default=CHAR_MAP_TO)

    tf = sub.add_parser(
        "term-fix",
        help="Post-verify term/pronoun pass on qa=passed chapters (deterministic first, optional LLM)",
    )
    tf.add_argument("--from-chapter", type=int, default=PILOT_FROM)
    tf.add_argument("--to-chapter", type=int, default=PILOT_TO)
    tf.add_argument("--num-ctx", type=int, default=16384)
    tf.add_argument("--timeout", type=int, default=600)
    tf.add_argument("--dry-run", action="store_true")
    tf.add_argument(
        "--deterministic-only",
        action="store_true",
        help="Chỉ apply glossary/char-map replacements — không gọi Ollama (tiết kiệm GPU).",
    )
    cp = sub.add_parser(
        "cursor-prep",
        help="Bootstrap char-map/glossary via Cursor pack (persist for headless Ollama)",
    )
    cp.add_argument(
        "cursor_action",
        choices=("export", "import", "ollama", "run"),
        help="export=pack | import=merge inbox | ollama=local LLM | run=full flow",
    )
    cp.add_argument("--from-chapter", type=int, default=1)
    cp.add_argument("--to-chapter", type=int, default=20)
    cp.add_argument("--inbox", default="")
    cp.add_argument("--dry-run", action="store_true")
    cp.add_argument("--clean", action="store_true")
    cp.add_argument("--open-cursor", action="store_true")
    cp.add_argument("--ollama-fallback", action="store_true")
    cp.add_argument("--import-after", action="store_true")
    cp.add_argument("--wait", type=int, default=0)
    cp.add_argument("--ollama-url", default="http://127.0.0.1:11434")
    cp.add_argument("--model", default="qwen3:14b")
    cp.add_argument("--num-ctx", type=int, default=16384)

    ba = sub.add_parser(
        "bootstrap-auto",
        help="Auto prep context (repair + glossary + catchup + char-map) — no Cursor",
    )
    ba.add_argument("--from-chapter", type=int, default=1)
    ba.add_argument("--to-chapter", type=int, default=20)
    ba.add_argument("--char-map-to", type=int, default=CHAR_MAP_TO)
    ba.add_argument("--char-map-sample", type=int, default=25)
    ba.add_argument("--no-ollama-catchup", action="store_true")
    ba.add_argument("--no-refresh-char-map", action="store_true")
    ba.add_argument("--skip-inbox", action="store_true")
    ba.add_argument("--force-char-map-refresh", action="store_true")
    ba.add_argument("--prepare-after", action="store_true", help="Run prepare (pilot reset) after bootstrap")
    ba.add_argument("--force-reset", action="store_true")
    ba.add_argument("--dry-run", action="store_true")
    ba.add_argument("--ollama-url", default="http://127.0.0.1:11434")
    ba.add_argument("--model", default="qwen3:14b")
    ba.add_argument("--num-ctx", type=int, default=16384)

    pf = sub.add_parser("preflight", help="Verify infra + gates + tests before pilot done")
    pf.add_argument("--from-chapter", type=int, default=PILOT_FROM)
    pf.add_argument("--to-chapter", type=int, default=PILOT_TO)
    pf.add_argument("--skip-process-check", action="store_true")
    pf.add_argument("--skip-tests", action="store_true")
    pf.add_argument("--seed-office", action="store_true", help="Re-seed office catchup replacements")
    pf.add_argument("--dry-run", action="store_true")

    args = parser.parse_args()
    cmds = {
        "status": cmd_status,
        "prepare": cmd_prepare,
        "audit": cmd_audit,
        "learn": cmd_learn,
        "analyze": cmd_analyze,
        "improve": cmd_improve,
        "run": cmd_run,
        "verify": cmd_verify,
        "term-fix": cmd_term_fix,
        "next-stage": cmd_next_stage,
        "cursor-prep": cmd_cursor_prep,
        "bootstrap-auto": cmd_bootstrap_auto,
        "preflight": cmd_preflight,
    }
    return cmds[args.command](args)


if __name__ == "__main__":
    raise SystemExit(main())
