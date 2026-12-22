"""InkOS-style compose-lite: rule-based must-keep / must-avoid per chunk (0 LLM)."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

from .context import StoryContext
from .segmenter import Chunk

if TYPE_CHECKING:
    from scripts.story_pipeline.entity_placeholders import EntityRecord


def build_chapter_intent_block(
    chunk: Chunk,
    ctx: StoryContext,
    entities: list[Any] | None = None,
) -> str:
    """Compact intent block injected before SOURCE_CHUNK in translator prompt."""
    source = chunk.source_text
    src_lower = source.lower()
    keep: list[str] = []
    avoid: list[str] = []

    for entry in ctx.relevant_glossary(source):
        target = (entry.target_vi or "").strip()
        if not target:
            continue
        keep.append(f"- {entry.source} → «{target}»")
        if entry.notes:
            avoid.append(f"- không diễn giải sai: {entry.notes[:120]}")

    for ent in entities or []:
        surfaces = getattr(ent, "translate_surfaces", lambda: [])()
        if not any((s or "").lower() in src_lower for s in surfaces):
            continue
        target = (getattr(ent, "target_surface", "") or "").strip()
        if target:
            keep.append(f"- {getattr(ent, 'id', '?')}: giữ «{target}»")
        for wrong in (getattr(ent, "wrong_translations", None) or [])[:5]:
            w = (wrong or "").strip()
            if w and w != target:
                avoid.append(f"- không «{w}» (dùng «{target}»)")

    if not keep and not avoid:
        return ""

    parts = ["CHAPTER_INTENT (bắt buộc trước khi dịch):"]
    if keep:
        parts.append("MUST_KEEP:\n" + "\n".join(keep[:14]))
    if avoid:
        parts.append("MUST_AVOID:\n" + "\n".join(avoid[:12]))
    return "\n".join(parts)
