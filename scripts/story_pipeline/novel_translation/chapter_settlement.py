"""InkOS-style post-chapter settlement → story_memory (0 LLM).

Rule-based recap stub + self-learning wrong_translations from memory replacements.
Never blocks the pipeline on failure.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any


def build_rule_recap(
    chapter_number: int,
    polished_text: str,
    *,
    max_chars: int = 400,
) -> str:
    """Compact recap from first meaningful paragraph (no LLM)."""
    text = (polished_text or "").strip()
    if not text:
        return ""
    paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    body = paras[0] if paras else text
    body = re.sub(r"\s+", " ", body).strip()
    prefix = f"Chương {chapter_number}: "
    budget = max(80, max_chars - len(prefix))
    if len(body) > budget:
        body = body[:budget].rsplit(" ", 1)[0] + "…"
    return prefix + body


def settle_chapter_memory(
    memory_dir: str | Path,
    chapter_number: int,
    polished_text: str,
    *,
    skip_recap: bool = False,
) -> dict[str, Any]:
    """Persist rule recap + glossary self-learning. Returns stats dict."""
    stats: dict[str, Any] = {
        "recap_saved": False,
        "wrong_translations_added": 0,
    }
    if chapter_number <= 0 or not (polished_text or "").strip():
        return stats
    directory = Path(memory_dir)
    if not directory.is_dir():
        return stats

    try:
        from story_memory import (
            apply_story_memory_replacements_tracked,
            auto_update_wrong_translations,
            load_story_memory,
            save_chapter_recap,
        )
    except ImportError:
        from scripts.story_pipeline.story_memory import (  # type: ignore
            apply_story_memory_replacements_tracked,
            auto_update_wrong_translations,
            load_story_memory,
            save_chapter_recap,
        )

    memory = load_story_memory(story_memory_dir=str(directory))
    _, corrections = apply_story_memory_replacements_tracked(polished_text, memory)
    if corrections:
        stats["wrong_translations_added"] = auto_update_wrong_translations(
            memory, corrections
        )

    if not skip_recap:
        recap = build_rule_recap(chapter_number, polished_text)
        if recap:
            stats["recap_saved"] = save_chapter_recap(directory, chapter_number, recap)

    return stats
