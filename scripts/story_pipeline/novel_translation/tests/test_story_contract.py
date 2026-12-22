"""Story contract lock inject + conditional post-dict (slice 2)."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
SCRIPT = ROOT / "scripts" / "story_pipeline"
for p in (str(ROOT), str(SCRIPT)):
    if p not in sys.path:
        sys.path.insert(0, p)

from novel_translation.conditional_post_dict import (
    CondRule,
    apply_conditional_post_dict,
    apply_conditional_post_dict_paired,
)
from novel_translation.context import Relationship, StoryContext
from novel_translation.story_contract import (
    ContractPair,
    StoryContract,
    apply_contract_lock_to_turns,
    build_story_contract_from_context,
)


def test_apply_contract_lock_overrides_matching_turn():
    contract = StoryContract(
        story_id="s1",
        pairs=[
            ContractPair(
                speaker="seo",
                addressee="jeon",
                self_pronoun="tôi",
                you_pronoun="anh",
                forbidden_you=["mày", "ngươi"],
            )
        ],
    )
    turns = [
        {
            "line_id": "d1",
            "speaker": "Seo",
            "addressee": "Jeon",
            "self_pronoun_vi": "ta",
            "you_pronoun_vi": "ngươi",
        },
        {
            "line_id": "d2",
            "speaker": "stranger",
            "addressee": "seo",
            "self_pronoun_vi": "tao",
            "you_pronoun_vi": "mày",
        },
    ]
    out, stats = apply_contract_lock_to_turns(turns, contract)
    assert stats["hits"] == 1
    assert out[0]["self_pronoun_vi"] == "tôi"
    assert out[0]["you_pronoun_vi"] == "anh"
    assert out[0].get("contract_locked") is True
    assert out[1]["you_pronoun_vi"] == "mày"


def test_build_contract_from_context_requires_both_pronouns():
    ctx = StoryContext(story_id="s1", slug="s", genre="korean_cultivation")
    ctx.relationships = [
        Relationship(
            speaker="a", addressee="b", self_pronoun="tôi", you_pronoun="cậu",
            third_reference="anh ta",
        ),
        Relationship(
            speaker="a", addressee="c", self_pronoun="tôi", you_pronoun="",
            third_reference="anh ta",
        ),
    ]
    c = build_story_contract_from_context(ctx)
    assert len(c.pairs) == 1
    assert c.pairs[0].you_pronoun == "cậu"
    assert "self=tôi you=cậu" in c.prompt_block()


def test_conditional_post_dict_requires_signal():
    rules = [
        CondRule(when="dest", signal="Trung", find="Thiếu tá", replace="Trung sĩ"),
    ]
    out, corr = apply_conditional_post_dict(
        "Gặp Thiếu tá ở doanh trại.",
        source_text="He met the captain.",
        rules=rules,
    )
    assert out == "Gặp Thiếu tá ở doanh trại."
    assert corr == []
    out2, corr2 = apply_conditional_post_dict(
        "Trung sĩ? Không, gặp Thiếu tá.",
        source_text="",
        rules=rules,
    )
    assert "Trung sĩ" in out2
    assert corr2 == ["post_dict:Thiếu tá->Trung sĩ"]


def test_conditional_post_dict_negate_signal():
    rules = [
        CondRule(when="dest", signal="!mày", find="ngươi", replace="cậu"),
    ]
    out, _ = apply_conditional_post_dict("Hắn nhìn ngươi.", source_text="", rules=rules)
    assert out == "Hắn nhìn cậu."
    out2, corr2 = apply_conditional_post_dict(
        "Tao bảo mày đừng gọi ngươi.", source_text="", rules=rules
    )
    assert "ngươi" in out2
    assert corr2 == []


def test_source_gated_fail_closed_on_assembled_chapter():
    """Codex: single-newline / same-paragraph must NOT chapter-replace."""
    rules = [
        CondRule(when="source", signal="Sergeant", find="Thiếu tá", replace="Trung sĩ"),
    ]
    source = "Sergeant An saluted.\nMajor Binh arrived later."
    dest = "Trung sĩ An chào.\nThiếu tá Bình đến sau."
    out, corr = apply_conditional_post_dict(dest, source_text=source, rules=rules)
    assert out == dest
    assert corr == []
    # same line mixed
    out2, corr2 = apply_conditional_post_dict(
        "Trung sĩ An và Thiếu tá Bình",
        source_text="Sergeant An and Major Binh",
        rules=rules,
    )
    assert "Thiếu tá Bình" in out2
    assert corr2 == []


def test_source_gated_works_with_paired_segments():
    rules = [
        CondRule(when="source", signal="Sergeant", find="Thiếu tá", replace="Trung sĩ"),
    ]
    pairs = [
        ("Sergeant An saluted.", "Thiếu tá An chào."),
        ("Major Binh arrived.", "Thiếu tá Bình đến."),
    ]
    segs, corr = apply_conditional_post_dict_paired(pairs, rules=rules)
    assert segs[0] == "Trung sĩ An chào."
    assert segs[1] == "Thiếu tá Bình đến."  # no Sergeant signal
    assert corr == ["post_dict:Thiếu tá->Trung sĩ"]


def test_conditional_post_dict_phrase_boundary():
    rules = [CondRule(when="dest", signal="marker", find="ta", replace="tôi")]
    out, corr = apply_conditional_post_dict(
        "marker: vàng sáng. ta về.",
        source_text="",
        rules=rules,
    )
    assert "vàng sáng" in out
    assert "tôi về" in out
    assert corr


def test_conditional_post_dict_case_insensitive_find():
    rules = [
        CondRule(
            when="dest",
            signal="khả năng",
            find="khả năng liên kết nguyên tố",
            replace="Affinity",
        ),
    ]
    out, corr = apply_conditional_post_dict(
        "Khả năng liên kết nguyên tố của anh ấy thấp.",
        source_text="",
        rules=rules,
    )
    assert "Affinity" in out
    assert "liên kết nguyên tố" not in out
    assert corr == ["post_dict:khả năng liên kết nguyên tố->Affinity"]


def test_contract_rejects_empty_identity_lock():
    contract = StoryContract(
        story_id="s1",
        pairs=[
            ContractPair(
                speaker="", addressee="", self_pronoun="tôi", you_pronoun="cậu"
            ),
            ContractPair(
                speaker="seo", addressee="jeon", self_pronoun="tôi", you_pronoun="anh"
            ),
        ],
    )
    turns = [
        {"speaker": "", "addressee": "", "self_pronoun_vi": "ta", "you_pronoun_vi": "ngươi"},
        {"speaker": "Seo", "addressee": "Jeon", "self_pronoun_vi": "ta", "you_pronoun_vi": "ngươi"},
    ]
    out, stats = apply_contract_lock_to_turns(turns, contract)
    assert out[0]["you_pronoun_vi"] == "ngươi"
    assert out[0].get("contract_locked") is not True
    assert out[1]["you_pronoun_vi"] == "anh"
    assert stats["hits"] == 1


def test_load_contract_skips_empty_speaker(tmp_path, monkeypatch):
    import novel_translation.story_contract as sc

    monkeypatch.setattr(sc, "STORY_BOUND", tmp_path)
    path = tmp_path / "s1.contract.json"
    path.write_text(
        '{"pairs":[{"speaker":"","addressee":"x","self":"tôi","you":"cậu"},'
        '{"speaker":"a","addressee":"b","self":"tôi","you":"anh"}]}',
        encoding="utf-8",
    )
    c = sc.load_story_contract_file("s1")
    assert c is not None
    assert len(c.pairs) == 1
    assert c.pairs[0].speaker == "a"
