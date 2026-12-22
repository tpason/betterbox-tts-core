"""Phase B entity placeholder tests — no Ollama/DB required."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = Path(__file__).resolve().parent
for p in (str(SCRIPT_DIR), str(ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)

from entity_placeholders import (
    EntityRecord,
    PlaceholderSession,
    apply_placeholders,
    apply_placeholders_to_vi_lines,
    apply_wrong_translation_fixes,
    entity_from_seed_item,
    load_entities,
    merge_sessions,
    residual_placeholders,
    restore_placeholders,
    restore_vi_lines,
    save_blocking_placeholder_issues,
)
import re


def test_polish_round_trip():
    ents = [
        EntityRecord(
            id="doan_son",
            target_surface="Đoạn Sơn",
            source_surfaces=["Duan Shan", "Dan Mountain"],
            aliases_vi=["Doan Son"],
            priority=True,
        )
    ]
    src = "Anh ta đến Đoạn Sơn và gặp Doan Son ở đó."
    masked, sess = apply_placeholders(src, ents, mode="polish")
    assert "__ENT_doan_son__" in masked
    assert "Đoạn Sơn" not in masked
    assert sess.counts_in.get("doan_son", 0) >= 1
    # Simulate LLM keeping placeholders
    report = restore_placeholders(masked, sess)
    assert report.ok, report.issues
    assert "Đoạn Sơn" in report.text
    assert not residual_placeholders(report.text)


def test_translate_en_to_vi_target():
    ents = [
        EntityRecord(
            id="doan_son",
            target_surface="Đoạn Sơn",
            source_surfaces=["Duan Shan", "Dan Mountain"],
            priority=True,
        )
    ]
    src = "He climbed Duan Shan before dawn."
    masked, sess = apply_placeholders(src, ents, mode="translate")
    assert "__ENT_doan_son__" in masked
    assert "Duan Shan" not in masked
    # LLM keeps token
    out = "Anh ta leo lên __ENT_doan_son__ trước bình minh."
    report = restore_placeholders(out, sess)
    assert report.ok, report.issues
    assert "Đoạn Sơn" in report.text


def test_longest_match_wins():
    ents = [
        EntityRecord(
            id="short",
            target_surface="Sơn",
            source_surfaces=["Shan"],
            priority=True,
        ),
        EntityRecord(
            id="doan_son",
            target_surface="Đoạn Sơn",
            source_surfaces=["Duan Shan"],
            priority=True,
        ),
    ]
    masked, sess = apply_placeholders("See Duan Shan now.", ents, mode="translate")
    assert "__ENT_doan_son__" in masked
    assert "__ENT_short__" not in masked


def test_dropped_placeholder_fails_restore():
    ents = [
        EntityRecord(
            id="doan_son",
            target_surface="Đoạn Sơn",
            source_surfaces=["Duan Shan"],
            priority=True,
        )
    ]
    _, sess = apply_placeholders("Duan Shan is tall.", ents, mode="translate")
    # LLM dropped the token AND wrote wrong meaning
    report = restore_placeholders("Ngọn núi kia rất cao.", sess)
    assert not report.ok
    assert any("entity_placeholder" in i for i in report.issues)


def test_llm_expanded_to_target_is_ok():
    """LLM often writes canonical VI instead of keeping __ENT_ token — accept."""
    ents = [
        EntityRecord(
            id="luyen_khi",
            target_surface="Luyện Khí",
            source_surfaces=["Qi Refining"],
            priority=True,
        )
    ]
    _, sess = apply_placeholders("Qi Refining stage one.", ents, mode="translate")
    report = restore_placeholders("Cảnh giới Luyện Khí tầng một.", sess)
    assert report.ok, report.issues
    assert "Luyện Khí" in report.text


def test_save_blocks_residual():
    issues = save_blocking_placeholder_issues("còn __ENT_foo__ đây")
    assert issues


def test_load_priority_seed_entities():
    ents = load_entities(genre="korean_cultivation", story_id="")
    assert ents, "expected priority seed entities"
    assert all(e.target_surface for e in ents)
    # Dan Field / Đan Điền is priority in seed
    assert any("Đan Điền" in e.target_surface or "Luyện Khí" in e.target_surface for e in ents)


def test_skip_false_friend_may():
    item = {
        "canonical_vi": "mày",
        "source_terms": ["you"],
        "priority": True,
    }
    assert entity_from_seed_item(item) is None


def test_slugify_id_from_messy_glossary_id():
    item = {
        "id": "Ki Refining",
        "canonical_vi": "Luyện Khí",
        "source_terms": ["Qi Refining"],
        "priority": True,
    }
    ent = entity_from_seed_item(item)
    assert ent is not None
    assert ent.id == "ki_refining"
    assert re.fullmatch(r"[a-z0-9_]+", ent.id)
    masked, sess = apply_placeholders("Qi Refining stage.", [ent], mode="translate")
    assert "__ENT_ki_refining__" in masked
    assert sess.counts_in["ki_refining"] == 1


def test_malformed_ent_token_blocks_save():
    # Even if somehow a non-slug id leaked, bare __ENT_ must block save
    issues = save_blocking_placeholder_issues("leak __ENT_Ki Refining__ here")
    assert issues


def test_force_restore_residuals():
    from entity_placeholders import EntityRecord, force_restore_residuals

    ents = [
        EntityRecord(
            id="giam_oc_kim",
            target_surface="Giám đốc Kim",
            source_surfaces=["Manager Kim"],
            priority=True,
        )
    ]
    text = "Gặp __ENT_giam_oc_kim__ ở hành lang."
    out, unresolved = force_restore_residuals(text, ents)
    assert out == "Gặp Giám đốc Kim ở hành lang."
    assert unresolved == []


def test_merge_sessions_uses_max_not_sum():
    tr = PlaceholderSession(mode="translate", counts_in={"luyen_khi": 2}, id_to_target={"luyen_khi": "Luyện Khí"})
    pl = PlaceholderSession(mode="polish", counts_in={"luyen_khi": 1}, id_to_target={"luyen_khi": "Luyện Khí"})
    merged = merge_sessions(tr, pl)
    assert merged.counts_in["luyen_khi"] == 2


def test_translate_polish_double_mask_restore_ok():
    ents = [
        EntityRecord(
            id="luyen_khi",
            target_surface="Luyện Khí",
            source_surfaces=["Qi Refining"],
            aliases_vi=["Luyện Khí"],
            priority=True,
        )
    ]
    _, sess_tr = apply_placeholders("Qi Refining stage.", ents, mode="translate")
    lines = [{"line_id": "p1", "text_vi": "Cảnh giới Luyện Khí tầng một."}]
    sess_pl = apply_placeholders_to_vi_lines(lines, ents, mode="polish")
    merged = merge_sessions(sess_tr, sess_pl)
    restored, rep = restore_vi_lines(lines, merged)
    assert rep.ok, rep.issues
    assert "Luyện Khí" in restored[0]["text_vi"]


def test_wrong_translation_fix_before_restore():
    ents = [
        EntityRecord(
            id="luyen_khi",
            target_surface="Luyện Khí",
            source_surfaces=["Qi Refining"],
            wrong_translations=["Tinh Khí"],
            priority=True,
        )
    ]
    _, sess = apply_placeholders("Qi Refining.", ents, mode="translate")
    fixed, n = apply_wrong_translation_fixes("Giai đoạn Tinh Khí đầu.", ents)
    assert n >= 1
    assert "Luyện Khí" in fixed
    report = restore_placeholders(fixed, sess)
    assert report.ok, report.issues


def test_voice_rewrite_entity_mask(monkeypatch):
    """Voice rewrite must mask/restore priority terms before LLM paraphrase."""
    import os

    os.environ["ENTITY_PLACEHOLDERS"] = "1"
    from novel_translation import voice_rewriter

    ents = [
        EntityRecord(
            id="kim_dan",
            target_surface="Kim Đan",
            aliases_vi=["Kết Đan"],
            priority=True,
        )
    ]
    src = "Hắn đạt Kim Đan sau ba năm tu luyện."

    def _identity(chunk: str, **kwargs: object) -> str:
        return chunk

    monkeypatch.setattr(voice_rewriter, "_call_rewrite", _identity)
    out, warnings = voice_rewriter.rewrite_chapter_text(
        src,
        genre="korean_cultivation",
        entities=ents,
    )
    assert "Kim Đan" in out
    assert "__ENT_" not in out
    assert not any("entity_placeholder" in w for w in warnings)


def test_load_calque_hints():
    from novel_translation.voice_rewriter import _load_calque_hints

    hints = _load_calque_hints()
    assert "lái xe đúng cách" in hints or "lai xe" in hints.lower()
