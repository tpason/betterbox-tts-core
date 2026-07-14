#!/usr/bin/env python3
"""Per-story voice brief — thin wrapper over author_voice (compat).

Prefer stories.metadata.author_voice. voice_brief stays synced for older callers.
"""
from __future__ import annotations

from typing import Any

from author_voice import (
    author_voice_as_brief,
    author_voice_prompt_block,
    author_voice_sha,
    build_author_voice_from_raw,
    load_or_build_author_voice,
    persist_author_voice,
)


def build_voice_brief_from_raw(
    raw_by_chapter: dict[int, str],
    *,
    title: str = "",
    max_chars_per_chapter: int = 3500,
) -> dict[str, Any]:
    pack = build_author_voice_from_raw(
        raw_by_chapter,
        title=title,
        max_chars_per_chapter=max_chars_per_chapter,
    )
    return author_voice_as_brief(pack)


def voice_brief_text(meta: dict[str, Any] | None) -> str:
    # Prefer richer author_voice prompt; fall back to legacy brief.
    text = author_voice_prompt_block(meta)
    if text:
        return text
    brief = (meta or {}).get("voice_brief") or {}
    if isinstance(brief, dict):
        return str(brief.get("text") or "").strip()
    return str(brief or "").strip()


def voice_brief_sha(meta: dict[str, Any] | None) -> str:
    sha = author_voice_sha(meta)
    if sha:
        return sha
    import hashlib

    text = voice_brief_text(meta)
    if not text:
        return ""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def load_or_build_voice_brief(
    *,
    story_id: str,
    title: str,
    raw_by_chapter: dict[int, str],
    existing_meta: dict[str, Any] | None,
    force: bool = False,
) -> tuple[dict[str, Any], bool]:
    meta = existing_meta or {}
    # Upgrade path: prefer author_voice; also reuse legacy brief text if present.
    if not force:
        existing_av = meta.get("author_voice")
        if isinstance(existing_av, dict) and existing_av.get("text"):
            return author_voice_as_brief(existing_av), False
        existing = meta.get("voice_brief")
        if isinstance(existing, dict) and existing.get("text"):
            return existing, False
    pack, built = load_or_build_author_voice(
        story_id=story_id,
        title=title,
        raw_by_chapter=raw_by_chapter,
        existing_meta=meta,
        force=force,
    )
    return author_voice_as_brief(pack), built


def persist_voice_brief(story_id: str, brief: dict[str, Any]) -> None:
    """Persist as author_voice (+ synced voice_brief). Accepts brief or full pack."""
    if "ngrams" in brief or "anchors" in brief:
        persist_author_voice(story_id, brief)
        return
    # Rebuild minimal pack shape from brief-only payload.
    pack = {
        "version": int(brief.get("version") or 1),
        "source_chapters": list(brief.get("source_chapters") or []),
        "text": str(brief.get("text") or "").strip(),
        "stats": dict(brief.get("stats") or {}),
        "ngrams": [],
        "anchors": [],
        "updated_at": brief.get("updated_at"),
    }
    persist_author_voice(story_id, pack)
