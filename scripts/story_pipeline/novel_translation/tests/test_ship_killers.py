"""Ship-killer root prevention — SAVE must block recurring bad modes."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
SCRIPT = ROOT / "scripts" / "story_pipeline"
for p in (str(ROOT), str(SCRIPT)):
    if p not in sys.path:
        sys.path.insert(0, p)

from novel_translation.ship_killers import (
    QualityContext,
    evaluate_ship_killers,
    find_corner_bracket_leaks,
    find_forbidden_narrator_hits,
    find_segment_json_leaks,
    narrative_spans_only,
)
from novel_translation.story_contract import StoryContract, load_story_contract_file
from strip_pipeline_artifacts import (
    fix_narrator_pronouns_outside_quotes,
    strip_pipeline_artifacts,
)


def test_narrative_spans_ignore_dialogue_hắn():
    text = 'Tôi nhìn cổng.\n\nHắn quát: "Đứng lại!"\n\nTôi im lặng.'
    # Dialogue-only Hắn in quotes should not count if we only ban outside quotes —
    # here Hắn is outside quotes (narrator). Put inside quotes:
    text2 = 'Tôi nhìn cổng.\n\nAi đó hét: "Hắn đứng kia!"\n\nTôi im lặng.'
    assert "Hắn" not in narrative_spans_only(text2) or "Hắn" not in find_forbidden_narrator_hits(
        text2, ["hắn"]
    )


def test_forbidden_narrator_blocks_outside_quotes():
    text = "Hắn dừng lại giữa đường, quay lưng lại nhìn tôi."
    hits = find_forbidden_narrator_hits(text, ["hắn", "nàng"])
    assert "hắn" in [h.lower() for h in hits]


def test_chắc_chắn_not_false_positive_for_hắn():
    text = "Chắc chắn tôi sẽ đến."
    assert find_forbidden_narrator_hits(text, ["hắn"]) == []


def test_evaluate_blocks_residual_notice_and_narrator():
    notice = (
        "Cuốn sách này ban đầu được xuất bản trên Royal Road. "
        "Hãy ghé qua đó để trải nghiệm thực sự."
    )
    text = f"{notice}\n\nHắn dừng lại giữa đường."
    ctx = QualityContext(forbidden_narrator=("hắn", "nàng"))
    issues = evaluate_ship_killers(text, "", ctx)
    codes = [i.code for i in issues]
    assert "platform_notice_residual" in codes
    assert "forbidden_narrator" in codes


def test_y_phuc_not_forbidden_narrator_false_positive():
    text = "Y phục của anh ta đã rách."
    assert find_forbidden_narrator_hits(text, ["y", "hắn"]) == []


def test_single_letter_y_never_blocks_even_if_listed():
    text = "Có lẽ y đang đứng đó."
    assert find_forbidden_narrator_hits(text, ["y"]) == []


def test_soldier_contract_loads_forbidden_narrator():
    c = load_story_contract_file("0f3e3695-cb82-4e51-bc60-9d766c206f4e")
    assert c is not None
    assert "hắn" in [x.lower() for x in c.forbidden_narrator]
    assert "y" not in [x.lower() for x in c.forbidden_narrator]
    block = c.prompt_block()
    assert "NARRATION" in block
    assert "hắn" in block.lower()


def test_ong_lao_not_forbidden_narrator_false_positive():
    """Soldier ch12: 'ông lão' = old man, not archaic narrator pronoun."""
    text = "Một ông lão gân guốc bước lên phía trước. Đó là sĩ quan hậu cần."
    assert find_forbidden_narrator_hits(text, ["lão", "hắn"]) == []
    # Still block true narrator pronoun
    assert "lão" in [
        h.lower()
        for h in find_forbidden_narrator_hits("Lão quay lại nhìn tôi.", ["lão"])
    ]


def test_lao_thanh_not_forbidden_narrator_false_positive():
    """Soldier ch42: 'lão thành' = veteran, not archaic narrator pronoun."""
    text = "Vị lão thành mũi vẹo dùng cốc của mình chỉ thẳng về phía tôi."
    assert find_forbidden_narrator_hits(text, ["lão", "hắn"]) == []
    assert find_forbidden_narrator_hits("Lão gật đầu.", ["lão"]) == ["lão"]


def test_lao_luyen_not_forbidden_narrator_false_positive():
    """Soldier ch52: 'lão luyện' = seasoned/skilled, not archaic narrator pronoun."""
    text = "Walter đi bộ với tư thế lão luyện như thường lệ, giáp chỉ cài một nửa."
    assert find_forbidden_narrator_hits(text, ["lão", "hắn"]) == []
    assert find_forbidden_narrator_hits("Lão quay lại.", ["lão"]) == ["lão"]


def test_truong_lao_and_lao_gia_not_forbidden_narrator_fp():
    """Soldier pre-audio: trưởng lão / lão già are nouns, not narrator pronouns."""
    text = (
        "Tại cổng làng, trưởng lão đã đến đón chúng tôi. "
        "Một lão già đứng chặn ngay ngưỡng cửa."
    )
    assert find_forbidden_narrator_hits(text, ["lão", "hắn"]) == []
    # Bare pronoun still blocks
    assert find_forbidden_narrator_hits("lão dẫn đường nói ngay.", ["lão"]) == ["lão"]


def test_segment_json_and_corner_brackets_are_ship_killers():
    dirty = (
        'Private gật đầu.\n'
        '},\n'
        '{\n'
        '"line_id": "p002_n04"\n'
        "\n"
        "Tôi muốn đủ số giáp.\n"
        '『Tôi nghe nói nhiệm vụ tốt』, thiếu úy nói.'
    )
    assert find_segment_json_leaks(dirty)
    assert find_corner_bracket_leaks(dirty)
    ctx = QualityContext(forbidden_narrator=())
    codes = [i.code for i in evaluate_ship_killers(dirty, "", ctx)]
    assert "pipeline_segment_json" in codes
    assert "pipeline_corner_brackets" in codes
    cleaned, tags = strip_pipeline_artifacts(dirty)
    assert "line_id" not in cleaned
    assert "『" not in cleaned and "』" not in cleaned
    assert any(t.startswith("line_id") or t.startswith("corner") for t in tags)


def test_pre_save_strip_clears_ch146_style_blockers():
    """Strip+narrator mop before ship_killers must clear SAVE blockers."""
    dirty = (
        '“Xin lỗi, trung sĩ,” hắn nói.\n'
        '{\n'
        '"line_id": "p003_n01"\n'
        "\n"
        "『Anh biết điều đó』, Blake nói.\n"
        "Hắn nhìn tôi rồi quay đi."
    )
    cleaned, _ = strip_pipeline_artifacts(dirty)
    cleaned, n = fix_narrator_pronouns_outside_quotes(cleaned)
    assert n >= 1
    assert "line_id" not in cleaned
    assert "『" not in cleaned
    ctx = QualityContext(forbidden_narrator=("hắn", "nàng", "lão"))
    codes = [i.code for i in evaluate_ship_killers(cleaned, "", ctx)]
    assert "pipeline_segment_json" not in codes
    assert "pipeline_corner_brackets" not in codes
    assert "forbidden_narrator" not in codes


def test_mop_nang_after_dialogue_same_line():
    """Savant-style: dialogue line then nàng in trailing narration must mop."""
    dirty = (
        '"Ngươi phải làm như vậy chứ, đúng không?" Astrid hỏi, lắc đầu. '
        "Dù nụ cười trên môi nàng đang rộng dần ra."
    )
    cleaned, n = fix_narrator_pronouns_outside_quotes(dirty)
    assert n >= 1
    assert "nàng" not in cleaned.lower()
    assert "cô ấy" in cleaned
    hits = find_forbidden_narrator_hits(cleaned, ["nàng", "hắn", "ngươi"])
    assert hits == []


def test_strip_polish_notes_leak_ch146():
    """Polisher JSON polish_notes mid-chapter must strip + ship-block before strip."""
    dirty = (
        '"Chúng tôi sẽ cố gắng," anh ấy nói.\n'
        "\n"
        "],\n"
        '"polish_notes": [\n'
        '"Đã thay thế "tôi" thành "tao" để phù hợp giọng.\n'
        "\n"
        "Vừa mới quay lưng bước đi, Silas, tôi gọi anh ta lại.\n"
    )
    assert find_segment_json_leaks(dirty)
    cleaned, tags = strip_pipeline_artifacts(dirty)
    assert "polish_notes" not in cleaned
    assert "]," not in cleaned
    assert "Vừa mới quay lưng" in cleaned
    assert "Chúng tôi sẽ cố gắng" in cleaned
    assert any(t.startswith("polish_notes") for t in tags)
    ctx = QualityContext(forbidden_narrator=())
    codes = [i.code for i in evaluate_ship_killers(cleaned, "", ctx)]
    assert "pipeline_segment_json" not in codes
