"""Tests for rule-based chapter intent block."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PKG = Path(__file__).resolve().parent
for p in (str(PKG), str(ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)

from entity_placeholders import EntityRecord
from novel_translation.chapter_intent import build_chapter_intent_block
from novel_translation.context import GlossaryEntry, StoryContext
from novel_translation.segmenter import Chunk, Segment


def test_chapter_intent_from_glossary_and_entities():
    ctx = StoryContext(
        story_id="x",
        slug="x",
        genre="korean_cultivation",
        glossary=[
            GlossaryEntry(
                source="Qi Refining",
                target_vi="Luyện Khí",
                priority=True,
            )
        ],
    )
    ents = [
        EntityRecord(
            id="luyen_khi",
            target_surface="Luyện Khí",
            source_surfaces=["Qi Refining"],
            wrong_translations=["Tinh Khí"],
            priority=True,
        )
    ]
    chunk = Chunk(
        chunk_id="c1",
        chapter_id="ch1",
        segments=[Segment(line_id="p1", text="He reached Qi Refining stage.", kind="narration")],
        risk="low",
    )
    block = build_chapter_intent_block(chunk, ctx, ents)
    assert "MUST_KEEP" in block
    assert "Luyện Khí" in block
    assert "Tinh Khí" in block


def test_intent_before_entity_mask_pipeline_order():
    """Regression: intent must be built from pre-mask source (Codex P3 review)."""
    from entity_placeholders import apply_placeholders_to_chunk_segments

    ctx = StoryContext(
        story_id="x",
        slug="x",
        genre="korean_cultivation",
        glossary=[
            GlossaryEntry(source="Qi Refining", target_vi="Luyện Khí", priority=True),
        ],
    )
    ents = [
        EntityRecord(
            id="luyen_khi",
            target_surface="Luyện Khí",
            source_surfaces=["Qi Refining"],
            wrong_translations=["Tinh Khí"],
            priority=True,
        )
    ]
    chunk = Chunk(
        chunk_id="c1",
        chapter_id="ch1",
        segments=[Segment(line_id="p1", text="He reached Qi Refining stage.", kind="narration")],
        risk="high",
    )
    intent = build_chapter_intent_block(chunk, ctx, ents)
    assert "Luyện Khí" in intent
    assert "Tinh Khí" in intent
    apply_placeholders_to_chunk_segments(chunk.segments, ents, mode="translate")
    assert "__ENT_luyen_khi__" in chunk.segments[0].text
    after_mask = build_chapter_intent_block(chunk, ctx, ents)
    # Entity-derived rules disappear after mask; glossary priority may remain.
    assert "luyen_khi" not in after_mask
    assert "Tinh Khí" not in after_mask


def test_chapter_intent_empty_when_no_match():
    ctx = StoryContext(story_id="x", slug="x", genre="western_fantasy")
    chunk = Chunk(
        chunk_id="c1",
        chapter_id="ch1",
        segments=[Segment(line_id="p1", text="Hello world.", kind="narration")],
        risk="low",
    )
    assert build_chapter_intent_block(chunk, ctx, None) == ""
