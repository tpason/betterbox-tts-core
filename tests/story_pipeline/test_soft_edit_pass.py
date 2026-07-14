"""Tests for soft-edit diff cap + voice brief + genre-gated golden."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "story_pipeline"))

from soft_edit_pass import (  # noqa: E402
    export_chapter_preview,
    soft_edit_fingerprint,
    sha256_text,
    token_edit_ratio,
)
from soft_voice import apply_post_polish_deterministic_fixes, load_soft_voice_pack  # noqa: E402
from voice_brief import build_voice_brief_from_raw  # noqa: E402


def setup_function() -> None:
    load_soft_voice_pack.cache_clear()


def test_token_edit_ratio_identical() -> None:
    assert token_edit_ratio("a b c", "a b c") == 0.0


def test_token_edit_ratio_small_change() -> None:
    before = " ".join(["word"] * 100)
    after = " ".join(["word"] * 95 + ["soft"] * 5)
    ratio = token_edit_ratio(before, after)
    assert 0.0 < ratio <= 0.12


def test_token_edit_ratio_full_rewrite() -> None:
    assert token_edit_ratio("một hai ba", "alpha beta gamma") > 0.5


def test_fingerprint_stable() -> None:
    a = soft_edit_fingerprint(
        chapter_id="c1",
        polished="hello",
        model="qwen3:14b",
        max_edit_ratio=0.1,
        voice_sha="abc",
    )
    b = soft_edit_fingerprint(
        chapter_id="c1",
        polished="hello",
        model="qwen3:14b",
        max_edit_ratio=0.1,
        voice_sha="abc",
    )
    assert a == b
    c = soft_edit_fingerprint(
        chapter_id="c1",
        polished="hello!",
        model="qwen3:14b",
        max_edit_ratio=0.1,
        voice_sha="abc",
    )
    assert a != c


def test_voice_brief_from_raw() -> None:
    brief = build_voice_brief_from_raw(
        {
            1: "I opened my eyes. \"What happened?\" Manager Kim asked. " * 20,
            2: "The workshop was gone. I remembered the landslide.",
        },
        title="Regressor",
    )
    assert brief["version"] == 1
    assert "Regressor" in brief["text"]
    assert 1 in brief["source_chapters"]
    assert "Do not copy another novel" in brief["text"]


def test_golden_gated_by_genre() -> None:
    text = "Anh ta hồi phục về quá khứ. Thế kỷ 21."
    keep, _ = apply_post_polish_deterministic_fixes(text, genre="lang_man")
    assert "hồi phục" in keep.lower()
    assert "thế kỷ" in keep.lower() or "Thế kỷ" in keep

    fixed, corr = apply_post_polish_deterministic_fixes(text, genre="korean_cultivation")
    assert "hồi phục" not in fixed.lower()
    assert "hồi quy" in fixed.lower()
    assert corr


def test_export_chapter_preview_writes_reject_candidate(tmp_path: Path) -> None:
    out = export_chapter_preview(
        tmp_path,
        chapter_number=3,
        before="trước",
        after="sau bị reject",
        stats={"status": "reject", "reason": "edit_ratio_exceeded", "edit_ratio": 0.2},
    )
    assert (out / "before.txt").read_text(encoding="utf-8") == "trước"
    assert (out / "after.txt").read_text(encoding="utf-8") == "sau bị reject"
    stats = json.loads((out / "diff_stats.json").read_text(encoding="utf-8"))
    assert stats["status"] == "reject"


def test_sha256_stable() -> None:
    assert sha256_text("a") == sha256_text("a")
    assert sha256_text("a") != sha256_text("b")


def test_surface_fixes_soften_mot_cach() -> None:
    from soft_voice import apply_post_polish_deterministic_fixes, load_soft_voice_pack

    load_soft_voice_pack.cache_clear()
    text = "Anh hỏi một cách thoải mái. Giọng lộ rõ nỗ lực che giấu cảm xúc."
    fixed, corr = apply_post_polish_deterministic_fixes(text, genre="korean_cultivation")
    assert "một cách thoải mái" not in fixed.lower()
    assert "nỗ lực che giấu" not in fixed.lower()
    assert corr

    from soft_edit_pass import auto_gate_soft_edit_result, count_stiff_hits

    assert count_stiff_hits("Anh nói một cách lạnh lùng.") >= 1
    assert auto_gate_soft_edit_result({"status": "ok"}).get("write_ok") is True
    assert auto_gate_soft_edit_result({"status": "reject", "reason": "x"}).get("write_ok") is False
    assert (
        auto_gate_soft_edit_result(
            {"status": "ok", "voice_match": {"should_block": True, "warnings": ["rhythm_regress"]}}
        ).get("write_ok")
        is False
    )
    hold = auto_gate_soft_edit_result(
        {"status": "ok"},
        stiff_before=3,
        stiff_after=3,
        require_stiff_drop=True,
    )
    assert hold.get("write_ok") is False
    assert hold.get("decision") == "hold"


def test_resolve_soft_edit_db_overwrite_gates() -> None:
    from soft_edit_pass import resolve_soft_edit_db_overwrite

    assert resolve_soft_edit_db_overwrite({"overwrite": False}, env_auto="") is False
    assert resolve_soft_edit_db_overwrite({"overwrite": True}, env_auto="") is False
    assert resolve_soft_edit_db_overwrite({"overwrite": True}, env_auto="1") is True
    assert (
        resolve_soft_edit_db_overwrite(
            {"overwrite": True, "human_approved_overwrite": True},
            env_auto="",
        )
        is True
    )
    # Quality-gate auto path (default SOFT_EDIT_AUTO_APPLY_ON_GATE=1)
    assert (
        resolve_soft_edit_db_overwrite(
            {"auto_apply_on_gate": True},
            env_auto="",
            env_auto_apply="1",
        )
        is True
    )
    assert (
        resolve_soft_edit_db_overwrite(
            {"auto_apply_on_gate": True},
            env_auto="",
            env_auto_apply="0",
        )
        is False
    )


def test_apply_passers_requires_overwrite_trust() -> None:
    """Codex major: apply_passers alone must not resolve to DB write."""
    from soft_edit_pass import resolve_soft_edit_db_overwrite

    assert (
        resolve_soft_edit_db_overwrite({"overwrite": True, "human_approved_overwrite": False}, env_auto="")
        is False
    )
    assert (
        resolve_soft_edit_db_overwrite(
            {"overwrite": True, "human_approved_overwrite": True},
            env_auto="",
        )
        is True
    )


def test_apply_voice_match_gate_warn_keeps_ok() -> None:
    from soft_edit_pass import apply_voice_match_gate

    result = apply_voice_match_gate(
        {"status": "ok", "text": "after"},
        before="before short. " * 20,
        after=("Sau khi chỉnh sửa quá dài " * 30),
        pack={"confidence": "low", "stats": {"avg_sentence_chars": 30, "dialogue_ratio": 0.2}},
        mode="block",
    )
    assert result["status"] == "ok"  # low conf → cannot block
    assert result["voice_match"]["should_block"] is False


def test_ensure_author_voice_persists_without_polished_overwrite(monkeypatch) -> None:
    """Metadata author_voice must persist even when overwrite=false (Codex major)."""
    from soft_edit_pass import ensure_and_persist_author_voice

    persisted: list[tuple[str, dict]] = []

    def fake_persist(story_id: str, pack: dict) -> None:
        persisted.append((story_id, pack))

    monkeypatch.setattr("soft_edit_pass.persist_author_voice", fake_persist)

    raw = {
        1: 'I opened my eyes. "What happened?" Manager Kim asked. ' * 30,
        2: "The workshop was gone. I remembered the landslide. " * 20,
    }
    polished_before = "bản VI đã polish — không được đụng"
    meta = {}
    pack, updated, built = ensure_and_persist_author_voice(
        story_id="story-test",
        title="Regressor",
        raw_by_chapter=raw,
        meta=meta,
        force=False,
    )
    assert built is True
    assert persisted and persisted[0][0] == "story-test"
    assert updated["author_voice"]["text"]
    assert polished_before == "bản VI đã polish — không được đụng"
    # Reuse path must not re-persist.
    persisted.clear()
    _pack2, _updated2, built2 = ensure_and_persist_author_voice(
        story_id="story-test",
        title="Regressor",
        raw_by_chapter=raw,
        meta=updated,
        force=False,
    )
    assert built2 is False
    assert persisted == []
