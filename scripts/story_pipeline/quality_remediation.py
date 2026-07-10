#!/usr/bin/env python3
"""Map quality issues → repolish | retranslate and enqueue atomic repairs."""
from __future__ import annotations

import os
from typing import Any

from story_db.story_pipeline_db import repository as repo

from check_translation_quality import issue_to_repair_hint
from ollama_context import cap_repair_hints

MAX_REPAIR_ATTEMPTS = int(os.environ.get("QUALITY_MAX_REPAIR_ATTEMPTS", "3"))

# Issues that only need VI polish pass on existing translation.
_REPOLISH_PREFIXES = (
    "repeated_content",
    "forbidden_term",
    "structure_drift",
    "judge:unnatural",
    "judge:word_for_word",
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


def route_repair_action(issues: list[str]) -> str:
    """Return 'retranslate' or 'repolish' based on blocking issues.

    Retranslate signals win over repolish-only issues (editor escalation must not
    be downgraded by co-occurring judge:unnatural, etc.).
    Empty issues (e.g. novel pipeline exception without structured codes) → retranslate.
    """
    if not issues:
        return "retranslate"
    if any(_issue_needs_retranslate(issue) for issue in issues):
        return "retranslate"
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


def _bulk_mode_blocks_repair() -> bool:
    """Prevent verify/watch from wiping polished bulk chapters."""
    if os.environ.get("FORCE_QUALITY_REPAIR", "").strip().lower() in ("1", "true", "yes"):
        return False
    if os.environ.get("BULK_MODE", "").strip().lower() in ("1", "true", "yes"):
        return True
    try:
        story = repo.get_story_by_id("1a1af87a-e85e-476f-87b7-1aeac2dadb1d") or {}
        meta = story.get("metadata") or {}
        if str(meta.get("quality_pilot_status") or "").lower() == "bulk":
            return True
    except Exception:  # noqa: BLE001
        pass
    return False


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
    """Enqueue repolish or retranslate for one chapter. Atomic job reset."""
    action = action or route_repair_action(issues)
    if action == "repolish" and not _chapter_has_translation(chapter_id):
        action = "retranslate"
    # Bulk: retranslate wipes polished_text_content — block unless FORCE_QUALITY_REPAIR=1.
    if action == "retranslate" and _bulk_mode_blocks_repair():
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
