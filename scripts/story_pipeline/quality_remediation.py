#!/usr/bin/env python3
"""Map quality issues → repolish | retranslate and enqueue atomic repairs."""
from __future__ import annotations

import os
from typing import Any

from story_db.story_pipeline_db import repository as repo

from check_translation_quality import issue_to_repair_hint
from ollama_context import cap_repair_hints

MAX_REPAIR_ATTEMPTS = int(os.environ.get("QUALITY_MAX_REPAIR_ATTEMPTS", "3"))

# Style/surface issues → soft_edit_pass (diff-capped), NOT full polish_file / repolish.
_SOFT_EDIT_PREFIXES = (
    "stiff_calque",
    "stiff_style",
    "stiff_prose",
    "dry_rhythm",
    "en_title_leak",
    "monologue_misquote",
)
_READING_VOICE_PREFIXES = ("stiff_prose", "dry_rhythm", "monologue_misquote")
_SOFT_EDIT_JUDGE_SUBS = frozenset({"unnatural", "word_for_word"})

# Issues that only need VI polish pass on existing translation.
_REPOLISH_PREFIXES = (
    "repeated_content",
    "forbidden_term",
    "structure_drift",
    "register drift",
    "dialogue register",
    "format drift",
    "editor:polish",
    "arc:polish",
)

# wrong_pronoun below this count → repolish; at/above → retranslate (upstream EN/VI also poisoned).
_HEAVY_WRONG_PRONOUN_THRESHOLD = 8

# Issues that need full re-translate from source.
_RETRANSLATE_PREFIXES = (
    "term_alignment:",
    "golden:",
    "chunk_qa:cjk_leakage",
    "chunk_qa:glossary_error",
    "final_qa:",
    "cjk_not_translated",
    "large_en_block",
    "not_vietnamese",
    "length_ratio_low",
    "truncated_output",
    "output_too_short",
    "no_polished_text",
    "judge:mistranslation",
    "judge:omission",
    "untranslated_slang",
    "editor:retranslate",
    "arc:retranslate",
)


def _issue_needs_retranslate(issue: str) -> bool:
    if issue.startswith("structure_drift:dialogue_lines"):
        return True
    if issue.startswith("editor:"):
        return issue.split(":", 1)[1] == "retranslate"
    if issue.startswith("arc:"):
        sub = issue.split(":", 1)[1]
        return sub == "retranslate" or sub.startswith("retranslate")
    if issue.startswith("wrong_pronoun:"):
        try:
            count = int(issue.split(":", 1)[1])
            return count >= _HEAVY_WRONG_PRONOUN_THRESHOLD
        except (IndexError, ValueError):
            return False
    base = issue.split(":")[0]
    if base == "judge":
        sub = issue.split(":", 1)[1] if ":" in issue else ""
        return sub in {"mistranslation", "omission"}
    return any(issue.startswith(p) or base == p.rstrip(":") for p in _RETRANSLATE_PREFIXES)


def _issue_is_soft_edit(issue: str) -> bool:
    """True if issue is style-only and should use soft_edit_pass, not full repolish."""
    if issue.startswith("judge:"):
        sub = issue.split(":", 1)[1] if ":" in issue else ""
        return sub in _SOFT_EDIT_JUDGE_SUBS
    base = issue.split(":")[0]
    return any(issue.startswith(p) or base == p for p in _SOFT_EDIT_PREFIXES)


def route_repair_action(issues: list[str]) -> str:
    """Return 'retranslate' | 'repolish' | 'soft_edit' based on blocking issues.

    Retranslate signals win over everything. Soft-only style issues route to
    soft_edit (CLI / diff-capped) — not full polish_file repolish.
    Mixed soft + other polish issues still → repolish.
    Empty issues → retranslate.
    """
    if not issues:
        return "retranslate"
    if any(_issue_needs_retranslate(issue) for issue in issues):
        return "retranslate"
    if all(_issue_is_soft_edit(issue) for issue in issues):
        return "soft_edit"
    return "repolish"


def _chapter_has_translation(chapter_id: str) -> bool:
    content = repo.get_chapter_translated_content(chapter_id)
    return bool((content or "").strip())


def build_repair_hints(issues: list[str]) -> str:
    lines: list[str] = []
    seen: set[str] = set()
    for issue in issues:
        hint = issue_to_repair_hint(issue)
        if hint not in seen:
            seen.add(hint)
            lines.append(f"- {hint}")
    return cap_repair_hints("\n".join(lines))


def _bulk_mode_blocks_repair(*, chapter_id: str = "", story_id: str = "") -> bool:
    """Prevent verify/watch from wiping polished bulk chapters.

    Prefer the target chapter/story metadata over a hardcoded Regressor UUID.
    """
    if os.environ.get("FORCE_QUALITY_REPAIR", "").strip().lower() in ("1", "true", "yes"):
        return False
    if os.environ.get("BULK_MODE", "").strip().lower() in ("1", "true", "yes"):
        return True
    try:
        sid = (story_id or "").strip()
        if not sid and chapter_id:
            from story_db.story_pipeline_db.db import connect

            with connect() as conn:
                r = conn.execute(
                    "SELECT story_id FROM chapters WHERE id = %s",
                    (chapter_id,),
                ).fetchone()
                sid = str(r["story_id"]) if r else ""
        if not sid:
            return False
        story = repo.get_story_by_id(sid)
        meta = (story or {}).get("metadata") or {}
        if str(meta.get("quality_pilot_status") or "").lower() == "bulk":
            return True
    except Exception:  # noqa: BLE001
        pass
    return False


def enqueue_soft_edit_chapter(
    chapter_id: str,
    issues: list[str],
    *,
    dry_run: bool = False,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Enqueue story_jobs.job_type=soft_edit_chapter (default overwrite=false).

    ok=True means enqueue / dedupe succeeded — NOT that polished text was repaired.
    Idempotent on (chapter_id, soft_edit_fingerprint).
    """
    import json

    from psycopg.types.json import Jsonb

    from soft_edit_pass import soft_edit_fingerprint, soft_pack_version
    from story_db.story_pipeline_db.db import connect
    from voice_brief import voice_brief_sha

    # Auto-repair must never silently opt into DB overwrite.
    overwrite = False if overwrite is False else bool(overwrite)
    if os.environ.get("SOFT_EDIT_AUTO_OVERWRITE", "").strip().lower() not in ("1", "true", "yes"):
        overwrite = False

    with connect() as conn:
        row = conn.execute(
            """
            SELECT c.id, c.chapter_number, c.story_id,
                   coalesce(c.polished_text_content, '') AS polished_text,
                   s.slug, s.metadata, src.code AS source_code
            FROM chapters c
            JOIN stories s ON s.id = c.story_id
            JOIN sources src ON src.id = s.source_id
            WHERE c.id = %s
            """,
            (chapter_id,),
        ).fetchone()
        if row is None:
            return {"ok": False, "action": "soft_edit", "error": "chapter_not_found"}

        polished = str(row["polished_text"] or "")
        if not polished.strip():
            return {
                "ok": False,
                "action": "soft_edit",
                "error": "empty_polished",
                "skipped": True,
            }

        meta = row["metadata"] or {}
        if isinstance(meta, str):
            meta = json.loads(meta)
        model = (
            os.environ.get("SOFT_EDIT_MODEL")
            or os.environ.get("POLISH_VI_MODEL")
            or "qwen3.5:9b"
        ).strip()
        reading_voice = any(
            str(i).startswith(p) or str(i).split(":", 1)[0] == p
            for i in issues
            for p in _READING_VOICE_PREFIXES
        )
        heavy_voice = any(
            str(i).startswith("stiff_prose:dung_vay")
            or str(i).startswith("stiff_prose:lai_xe")
            or str(i).startswith("stiff_prose:workshop")
            or str(i).startswith("monologue_misquote:")
            for i in issues
        )
        if heavy_voice:
            edit_mode = "voice_rewrite"
            max_edit_ratio = float(os.environ.get("SOFT_EDIT_VOICE_REWRITE_RATIO", "0.25"))
        elif reading_voice:
            edit_mode = "prose_soften"
            max_edit_ratio = float(os.environ.get("SOFT_EDIT_PROSE_RATIO", "0.20"))
        else:
            edit_mode = "stiff_paragraphs"
            max_edit_ratio = float(os.environ.get("SOFT_EDIT_MAX_RATIO", "0.10"))
        if reading_voice and edit_mode == "stiff_paragraphs":
            max_edit_ratio = float(os.environ.get("SOFT_EDIT_MAX_RATIO", "0.10"))
        fp = soft_edit_fingerprint(
            chapter_id=chapter_id,
            polished=polished,
            model=model,
            max_edit_ratio=max_edit_ratio,
            voice_sha=voice_brief_sha(meta),
            mode=edit_mode,
        )

        existing = conn.execute(
            """
            SELECT id, status, payload
            FROM story_jobs
            WHERE job_type = 'soft_edit_chapter' AND chapter_id = %s
            """,
            (chapter_id,),
        ).fetchone()
        if existing is not None:
            existing = dict(existing)
            old_fp = str((existing.get("payload") or {}).get("soft_edit_fingerprint") or "")
            st = str(existing.get("status") or "")
            if old_fp == fp and st in {"pending", "running", "done"}:
                return {
                    "ok": True,
                    "action": "soft_edit",
                    "deduped": True,
                    "job_id": str(existing["id"]),
                    "status": st,
                    "fingerprint": fp,
                    "overwrite": False,
                    "message": "soft_edit_job_deduped",
                    "issues": list(issues),
                    "edit_mode": edit_mode,
                }
            if old_fp == fp and st == "failed":
                return {
                    "ok": False,
                    "action": "soft_edit",
                    "skipped": True,
                    "job_id": str(existing["id"]),
                    "status": st,
                    "fingerprint": fp,
                    "message": "soft_edit_same_fingerprint_failed",
                    "issues": list(issues),
                    "edit_mode": edit_mode,
                }

        if dry_run:
            return {
                "ok": True,
                "action": "soft_edit",
                "dry_run": True,
                "fingerprint": fp,
                "overwrite": bool(overwrite),
                "issues": list(issues),
                "edit_mode": edit_mode,
                "max_edit_ratio": max_edit_ratio,
            }

        payload = {
            "soft_edit": True,
            "soft_edit_fingerprint": fp,
            "soft_pack_version": soft_pack_version(),
            "overwrite": False,
            # Auto path from polish quality-gate: worker may write if SOFT_EDIT_AUTO_APPLY_ON_GATE
            # (default 1) and soft-edit auto_gate passes (incl. stiff drop when applicable).
            "auto_apply_on_gate": True,
            "edit_mode": edit_mode,
            "max_edit_ratio": max_edit_ratio,
            "attempt": 1,
            "chapter_number": int(row["chapter_number"] or 0),
            "story_slug": row.get("slug") or "",
            "issues": list(issues)[:20],
            "model": model,
        }

        if existing is not None and str(
            (existing.get("payload") or {}).get("soft_edit_fingerprint") or ""
        ) != fp:
            conn.execute(
                """
                UPDATE story_jobs
                SET status = 'pending',
                    attempts = 0,
                    run_after = now(),
                    locked_by = NULL,
                    locked_at = NULL,
                    last_error = NULL,
                    payload = COALESCE(payload, '{}'::jsonb) || %s,
                    model = %s,
                    updated_at = now()
                WHERE id = %s
                """,
                (Jsonb(payload), model, existing["id"]),
            )
            return {
                "ok": True,
                "action": "soft_edit",
                "requeued": True,
                "job_id": str(existing["id"]),
                "fingerprint": fp,
                "overwrite": False,
                "message": "soft_edit_chapter_requeued",
                "issues": list(issues),
            }

        story_id = str(row["story_id"])
        source_code = str(row.get("source_code") or "")

    job = repo.enqueue_chapter_job(
        "soft_edit_chapter",
        chapter_id,
        story_id=story_id,
        source_code=source_code,
        model=model,
        payload=payload,
        priority=80,
        max_attempts=2,
    )
    return {
        "ok": True,
        "action": "soft_edit",
        "job_id": str(job.get("id")),
        "status": job.get("status"),
        "fingerprint": fp,
        "overwrite": False,
        "message": "soft_edit_chapter_enqueued",
        "issues": list(issues),
    }


def request_chapter_repair(
    chapter_id: str,
    issues: list[str],
    *,
    action: str = "",
    dry_run: bool = False,
    force_running: bool = False,
    max_attempts: int = MAX_REPAIR_ATTEMPTS,
    increment_attempts: bool = True,
) -> dict[str, Any]:
    """Enqueue repair for one chapter. Soft-edit → soft_edit_chapter job (no polish_file)."""
    action = action or route_repair_action(issues)
    if action == "soft_edit":
        return enqueue_soft_edit_chapter(chapter_id, issues, dry_run=dry_run, overwrite=False)
    if action == "repolish" and not _chapter_has_translation(chapter_id):
        action = "retranslate"
    # Bulk: retranslate wipes polished_text_content — block unless FORCE_QUALITY_REPAIR=1.
    if action == "retranslate" and _bulk_mode_blocks_repair(chapter_id=chapter_id):
        return {
            "ok": False,
            "error": "bulk_mode_blocks_retranslate_wipe",
            "action": action,
            "skipped": True,
        }
    hints = build_repair_hints(issues)
    return repo.request_quality_repair(
        chapter_id,
        action,
        repair_hints=hints,
        dry_run=dry_run,
        force_running=force_running,
        max_attempts=max_attempts,
        increment_attempts=increment_attempts,
    )


def request_force_repair_range(
    chapter_ids: list[str],
    action: str,
    *,
    dry_run: bool = False,
    force_running: bool = False,
) -> list[dict[str, Any]]:
    """Force repolish or retranslate for chapters (no issue-based routing)."""
    out: list[dict[str, Any]] = []
    for chapter_id in chapter_ids:
        out.append(
            request_chapter_repair(
                chapter_id,
                [],
                action=action,
                dry_run=dry_run,
                force_running=force_running,
            )
        )
    return out
