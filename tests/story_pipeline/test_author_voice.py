"""Tests for author_voice pack (Phase A/B)."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "story_pipeline"))

from author_voice import (  # noqa: E402
    author_voice_as_brief,
    author_voice_prompt_block,
    author_voice_sha,
    build_author_voice_from_raw,
    signature_ngrams,
)
from voice_brief import build_voice_brief_from_raw  # noqa: E402


def _en_raw() -> dict[int, str]:
    ch1 = (
        'I opened my eyes. "What happened?" Manager Kim asked. '
        "The workshop was gone after the landslide. I remembered the regression. "
    ) * 25
    ch2 = (
        "The heavens above the cultivation realm felt distant. "
        "I clenched my fist. Sacred Master spoke softly. "
    ) * 20
    return {1: ch1, 2: ch2}


def _zh_raw() -> dict[int, str]:
    # Enough CJK chars to trigger char-ngram path (>=40).
    base = "李明睁开眼睛，看着天空。仙人离去，他踏上了修炼之路。" * 8
    return {1: base, 2: base + "他又想起了上辈子。"}


def test_build_author_voice_has_stats_ngrams_anchors() -> None:
    pack = build_author_voice_from_raw(_en_raw(), title="Regressor")
    assert pack["version"] == 1
    assert "Regressor" in pack["text"]
    assert 1 in pack["source_chapters"]
    assert pack["stats"]["avg_sentence_chars"] > 0
    assert "short_sentence_ratio" in pack["stats"]
    assert isinstance(pack["ngrams"], list)
    assert pack["ngrams"], "expected repeated EN ngrams"
    assert pack["anchors"]
    assert "Do not copy another novel" in pack["text"]
    assert len(author_voice_prompt_block({"author_voice": pack})) <= 700


def test_voice_brief_wrapper_compat() -> None:
    brief = build_voice_brief_from_raw(_en_raw(), title="Regressor")
    assert brief["version"] == 1
    assert "Regressor" in brief["text"]
    assert "Do not copy another novel" in brief["text"]


def test_prompt_block_prefers_author_voice() -> None:
    pack = build_author_voice_from_raw(_en_raw(), title="A")
    meta = {
        "author_voice": pack,
        "voice_brief": {"text": "LEGACY_ONLY_BRIEF"},
    }
    text = author_voice_prompt_block(meta)
    assert "LEGACY_ONLY_BRIEF" not in text
    assert "Story: A" in text
    assert author_voice_sha(meta)


def test_prompt_block_falls_back_to_voice_brief() -> None:
    meta = {"voice_brief": {"text": "legacy rhythm note"}}
    assert author_voice_prompt_block(meta) == "legacy rhythm note"


def test_prompt_block_capped() -> None:
    long_text = "x" * 2000
    meta = {"author_voice": {"text": long_text}}
    out = author_voice_prompt_block(meta, max_chars=100)
    assert len(out) <= 100
    assert out.endswith("...")


def test_korean_vs_chinese_packs_differ() -> None:
    en = build_author_voice_from_raw(_en_raw(), title="EN")
    zh = build_author_voice_from_raw(_zh_raw(), title="ZH")
    assert en["ngrams"] != zh["ngrams"]
    assert signature_ngrams(_zh_raw()[1], limit=5)


def test_as_brief_shape() -> None:
    pack = build_author_voice_from_raw(_en_raw(), title="T")
    brief = author_voice_as_brief(pack)
    assert set(brief) >= {"version", "source_chapters", "text", "stats", "updated_at"}
    assert "ngrams" not in brief


def test_one_chapter_is_low_confidence() -> None:
    from author_voice import infer_voice_confidence

    pack = build_author_voice_from_raw({1: _en_raw()[1]}, title="OneCh")
    assert pack["confidence"] == "low"
    assert "sketch only" in pack["text"]
    assert infer_voice_confidence(chapter_count=1, raw_chars=5000) == "low"
    assert infer_voice_confidence(chapter_count=5, raw_chars=20000) == "high"


def test_voice_match_warn_never_blocks_low_confidence() -> None:
    from author_voice import voice_match_score

    pack = build_author_voice_from_raw({1: _en_raw()[1]}, title="OneCh")
    before = "Tôi mở mắt. Câu ngắn. " * 40
    # Force longer, less dialogue — drift away from short-sentence pack.
    after = (
        "Tôi mở mắt một cách rất dài lê thê và kể lể liên tục không thoại "
        "trong một đoạn văn kéo dài đến mức lệch nhịp rõ rệt so với bản trước. "
    ) * 30
    match = voice_match_score(before, after, pack, mode="block")
    assert match["confidence"] == "low"
    assert match["mode"] == "warn"  # forced warn when low confidence
    assert match["should_block"] is False
    assert "voice_pack_low_confidence" in match["warnings"]


def test_voice_match_block_when_high_confidence_regresses() -> None:
    from author_voice import voice_match_score

    # Use multi-chapter pack (medium/high) then force large rhythm delta.
    pack = build_author_voice_from_raw(_en_raw(), title="Multi")
    # Bump confidence artificially for the block path unit test.
    pack = {**pack, "confidence": "high"}
    before = "Short. Punchy. " * 50
    after = ("Một câu rất dài " * 40 + ". ") * 20
    match = voice_match_score(before, after, pack, mode="block")
    assert match["mode"] == "block"
    # Should recommend block if rhythm regresses substantially.
    if match["rhythm_delta"] > 0.08:
        assert match["should_block"] is True
