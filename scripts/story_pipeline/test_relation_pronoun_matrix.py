"""Tests for GalTransl-style relation pronoun matrix — no Ollama/DB required."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = Path(__file__).resolve().parent
for p in (str(SCRIPT_DIR), str(ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)

from relation_pronoun_matrix import (
    apply_matrix_lock_to_turns,
    build_relation_prompt_block,
    check_gpt_dict_use,
    collect_relation_register_issues,
    find_forbidden_pronoun_violations,
    format_gpt_dict_prompt,
    load_relation_matrix,
    lookup_pair,
    merge_relation_register_into_lists,
    merge_seed_and_override,
    pair_present_in_text,
    primary_pronoun,
    relevant_gpt_dict,
    relevant_relations,
)
from novel_translation.context import load_story_context
from novel_translation.translator import _format_pronoun_block


STORY_ID = "1a1af87a-e85e-476f-87b7-1aeac2dadb1d"


def test_load_seed_matrix_for_regressor():
    matrix = load_relation_matrix(genre="korean_cultivation", story_id=STORY_ID)
    assert len(matrix.entries) >= 4
    assert len(matrix.gpt_dict) >= 3
    pairs = {(e.speaker, e.addressee) for e in matrix.entries}
    assert ("Kim Young-hoon", "Seo Eun-hyun") in pairs


def test_scope_excludes_other_genre():
    matrix = load_relation_matrix(genre="western_fantasy", story_id="other")
    assert matrix.entries == []
    assert matrix.gpt_dict == []


def test_presence_filter_relations():
    matrix = merge_seed_and_override(genre="korean_cultivation", story_id=STORY_ID)
    text = "Kim Young-hoon nhìn Seo Eun-hyun rồi nói: cậu làm tốt lắm."
    rels = relevant_relations(matrix, text)
    assert any(r.speaker == "Kim Young-hoon" for r in rels)
    text2 = "Trời tối và gió rét, không có tên người."
    assert relevant_relations(matrix, text2) == []


def test_forbidden_rough_on_mentor_pair():
    matrix = merge_seed_and_override(genre="korean_cultivation", story_id=STORY_ID)
    text = "Kim Young-hoon quát Seo Eun-hyun: mày im đi!"
    active = relevant_relations(matrix, text)
    assert active
    viol = find_forbidden_pronoun_violations(text, active)
    assert any("relation_rough_pronoun" in v for v in viol)


def test_gpt_dict_presence_and_check():
    matrix = merge_seed_and_override(genre="korean_cultivation", story_id=STORY_ID)
    src = "Seo Eun-hyun met Kim Young-hoon in the yard."
    gpt = relevant_gpt_dict(matrix, src)
    assert any(g.src == "Seo Eun-hyun" for g in gpt)
    table = format_gpt_dict_prompt(gpt)
    assert "| Src | Dst" in table
    assert "Seo Eun-hyun" in table
    # Dest missing name → unused
    bad = check_gpt_dict_use(source_text=src, dest_text="Anh ta gặp huynh ấy ngoài sân.", entries=gpt)
    assert any("gpt_dict_unused:Seo Eun-hyun" in p for p in bad)
    good = check_gpt_dict_use(
        source_text=src,
        dest_text="Seo Eun-hyun gặp Kim Young-hoon ngoài sân.",
        entries=gpt,
    )
    assert good == []


def test_prompt_block_injects_both():
    block = build_relation_prompt_block(
        text="Jeon Myeong-hoon gọi Seo Eun-hyun vào phòng.",
        genre="korean_cultivation",
        story_id=STORY_ID,
    )
    assert "RELATION_PRONOUN_MATRIX" in block
    assert "Jeon Myeong-hoon" in block
    assert "# Glossary" in block


def test_load_story_context_merges_matrix():
    ctx = load_story_context(
        story_id=STORY_ID,
        slug="a-regressors-tale-of-cultivation",
        genre="korean_cultivation",
        memory_dir=None,
    )
    assert any(
        r.speaker == "Kim Young-hoon" and r.addressee == "Seo Eun-hyun"
        for r in ctx.relationships
    )
    mentor = next(
        r for r in ctx.relationships
        if r.speaker == "Kim Young-hoon" and r.addressee == "Seo Eun-hyun"
    )
    assert "mày" in mentor.forbidden_you
    assert mentor.note


def test_pair_present_requires_both_sides():
    matrix = merge_seed_and_override(genre="korean_cultivation", story_id=STORY_ID)
    entry = next(e for e in matrix.entries if e.speaker == "Kim Young-hoon")
    assert not pair_present_in_text(entry, "Kim Young-hoon đứng một mình.")
    assert pair_present_in_text(entry, "Kim Young-hoon và Seo Eun-hyun đứng cạnh nhau.")


def test_save_artifact_polish_clears_audio(monkeypatch):
    from mop_rough_pronouns import save_artifact_polish

    calls: list[dict] = []

    def fake_update(chapter_id, **kwargs):
        calls.append({"chapter_id": chapter_id, **kwargs})
        return {}

    monkeypatch.setattr(
        "mop_rough_pronouns.repo.update_chapter_text_outputs",
        fake_update,
    )
    save_artifact_polish("cid-1", "Mày ơi… wait fixed")
    assert calls
    assert calls[0]["clear_audio"] is True
    assert calls[0]["polished_text_content"]
    assert calls[0]["quality_status"] == "pending_audit"

    try:
        save_artifact_polish("cid-2", "   ")
        assert False, "expected ValueError on empty"
    except ValueError:
        pass


def test_primary_pronoun_takes_first_alternative():
    assert primary_pronoun("tôi|ta") == "tôi"
    assert primary_pronoun("anh|huynh") == "anh"


def test_lookup_pair_aliases_ch7_style():
    """ch7-style resolver labels (short aliases) must still lock mentor/office pairs."""
    mentor = lookup_pair(
        "Young-hoon",
        "Eun-hyun",
        genre="korean_cultivation",
        story_id=STORY_ID,
    )
    assert mentor is not None
    assert mentor.speaker == "Kim Young-hoon"
    assert "mày" in mentor.forbidden_you

    office = lookup_pair(
        "Jeon Myeong-hoon",
        "Seo Eun-hyun",
        genre="korean_cultivation",
        story_id=STORY_ID,
    )
    assert office is not None
    assert primary_pronoun(office.self_pronoun) == "tôi"
    assert primary_pronoun(office.you_pronoun) == "anh"

    office_seniors = lookup_pair(
        "Seo Eun-hyun",
        "Giám đốc",
        genre="korean_cultivation",
        story_id=STORY_ID,
    )
    assert office_seniors is not None
    assert office_seniors.addressee == "office_seniors"


def test_apply_matrix_lock_overrides_llm_guess():
    turns, stats = apply_matrix_lock_to_turns(
        [
            {
                "line_id": "d1",
                "speaker": "Young-hoon",
                "addressee": "Eun-hyun",
                "self_pronoun_vi": "tao",
                "you_pronoun_vi": "mày",
            }
        ],
        genre="korean_cultivation",
        story_id=STORY_ID,
    )
    assert stats["hits"] == 1
    assert turns[0]["matrix_locked"] is True
    assert turns[0]["self_pronoun_vi"] == "ta"
    assert turns[0]["you_pronoun_vi"] == "cậu"
    assert "mày" in turns[0]["forbidden_you"]


def test_format_pronoun_block_marks_locked():
    block = _format_pronoun_block(
        {
            "dialogue_turns": [
                {
                    "line_id": "d1",
                    "speaker": "Jeon",
                    "addressee": "Seo",
                    "self_pronoun_vi": "tôi",
                    "you_pronoun_vi": "anh",
                    "scene_register": "formal",
                    "matrix_locked": True,
                    "forbidden_you": ["mày", "tao"],
                }
            ]
        }
    )
    assert "LOCKED" in block
    assert "register=formal" in block
    assert "forbidden=[mày, tao]" in block


def test_relation_register_block_env(monkeypatch):
    text = "Kim Young-hoon quát Seo Eun-hyun: mày im đi!"
    issues = collect_relation_register_issues(
        text, genre="korean_cultivation", story_id=STORY_ID
    )
    assert any("relation_rough_pronoun" in i for i in issues)

    monkeypatch.delenv("QUALITY_BLOCK_RELATION_REGISTER", raising=False)
    blocking, warnings = merge_relation_register_into_lists(
        text, genre="korean_cultivation", story_id=STORY_ID
    )
    assert not blocking
    assert any("register:relation_rough_pronoun" in w for w in warnings)

    monkeypatch.setenv("QUALITY_BLOCK_RELATION_REGISTER", "1")
    blocking2, warnings2 = merge_relation_register_into_lists(
        text, genre="korean_cultivation", story_id=STORY_ID
    )
    assert any("register:relation_rough_pronoun" in b for b in blocking2)
    assert not any("register:relation_rough_pronoun" in w for w in warnings2)


def test_verifier_promotes_relation_when_env_on(monkeypatch):
    from chapter_quality_verifier import verify_chapter_text

    text = "Kim Young-hoon quát Seo Eun-hyun: mày im đi!"
    monkeypatch.delenv("QUALITY_BLOCK_RELATION_REGISTER", raising=False)
    warn_report = verify_chapter_text(
        text, genre="korean_cultivation", story_id=STORY_ID
    )
    assert any("relation_rough" in w for w in warn_report.warnings)
    assert not any("relation_rough" in b for b in warn_report.blocking)

    monkeypatch.setenv("QUALITY_BLOCK_RELATION_REGISTER", "1")
    block_report = verify_chapter_text(
        text, genre="korean_cultivation", story_id=STORY_ID
    )
    assert any("relation_rough" in b for b in block_report.blocking)


def test_package_import_matrix_lock_available():
    """Package-style import must resolve apply_matrix_lock (Codex major)."""
    from scripts.story_pipeline.relation_pronoun_matrix import apply_matrix_lock_to_turns

    turns, stats = apply_matrix_lock_to_turns(
        [
            {
                "line_id": "d1",
                "speaker": "Young-hoon",
                "addressee": "Eun-hyun",
                "self_pronoun_vi": "tao",
                "you_pronoun_vi": "mày",
            }
        ],
        genre="korean_cultivation",
        story_id=STORY_ID,
    )
    assert stats["hits"] == 1
    assert turns[0]["matrix_locked"] is True


def test_voice_rewrite_opt_in_defaults(monkeypatch):
    from novel_translation.voice_rewriter import (
        translate_voice_draft_enabled,
        voice_rewrite_enabled,
        voice_rewrite_mode,
    )

    monkeypatch.delenv("NOVEL_VOICE_REWRITE", raising=False)
    monkeypatch.delenv("NOVEL_VOICE_REWRITE_MODE", raising=False)
    monkeypatch.delenv("NOVEL_TRANSLATE_MODE", raising=False)
    assert voice_rewrite_enabled() is False
    assert translate_voice_draft_enabled() is False
    assert voice_rewrite_mode() == "always"

    monkeypatch.setenv("NOVEL_VOICE_REWRITE", "1")
    monkeypatch.setenv("NOVEL_VOICE_REWRITE_MODE", "stiff_only")
    assert voice_rewrite_enabled() is True
    assert voice_rewrite_mode() == "stiff_only"


def test_relation_forbidden_mop_mentor_and_office():
    from relation_pronoun_matrix import (
        apply_relation_forbidden_mop,
        collect_relation_register_issues,
        find_forbidden_pronoun_violations,
        merge_seed_and_override,
        relevant_relations,
    )

    text = (
        "Kim Young-hoon nhìn Seo Eun-hyun rồi nói: mày làm tốt lắm. "
        "Jeon Myeong-hoon bảo Seo Eun-hyun: cô vào phòng đi."
    )
    out, corr = apply_relation_forbidden_mop(
        text, genre="korean_cultivation", story_id=STORY_ID
    )
    assert corr
    assert "mày" not in out.lower()
    assert "cô vào" not in out.lower()
    leftover = collect_relation_register_issues(
        out, genre="korean_cultivation", story_id=STORY_ID
    )
    assert leftover == []

    matrix = merge_seed_and_override(genre="korean_cultivation", story_id=STORY_ID)
    # "cô" must not match inside "công"
    cong = "Jeon Myeong-hoon và Seo Eun-hyun bàn công pháp."
    assert find_forbidden_pronoun_violations(cong, relevant_relations(matrix, cong)) == []
