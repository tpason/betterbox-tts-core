"""EN dialogue residue must block save for EN→VI (mid-quote English)."""
from __future__ import annotations

from check_translation_quality import check_polished_quality, find_en_dialogue_residue


def test_find_en_dialogue_residue_catches_mid_quote_english():
    text = (
        'Anh ấy nói: "According to kingdom law, unawakened individuals '
        "can't be deployed to active battle. You're not sixteen either.\" "
        "Rồi anh ta ngừng lại."
    )
    hits = find_en_dialogue_residue(text)
    assert hits, "expected EN dialogue residue"
    assert "According to kingdom" in hits[0]


def test_find_en_dialogue_residue_skips_short_or_vi():
    assert find_en_dialogue_residue('"OK," anh ta nói.') == []
    assert find_en_dialogue_residue('"Theo luật vương quốc, cậu chưa đủ tuổi."') == []


def test_find_en_dialogue_residue_skips_name_gloss_quote():
    """Soldier ch44: quoted name/place gloss is not untranslated EN dialogue."""
    text = (
        'Trên bảng ghi: "Edward của Oxspell. Michael của Silvergrove. '
        'Thomas của Stonegate. Ben của Rivermouth." Tôi đọc lướt.'
    )
    assert find_en_dialogue_residue(text) == []
    issues = check_polished_quality(text, source_language="en", genre="xuyen_khong")
    assert not any(i.startswith("large_en_block:dialogue:") for i in issues)


def test_check_polished_quality_blocks_en_dialogue_for_en_source():
    text = (
        '“According to kingdom law, unawakened individuals can’t be deployed '
        'to active battle. You’re not sixteen either. But...” anh ấy ngập ngừng.'
    )
    issues = check_polished_quality(text, source_language="en", genre="xuyen_khong")
    assert any(i.startswith("large_en_block:dialogue:") for i in issues)


def test_find_en_dialogue_residue_skips_vi_with_english_names():
    """Blessed ch77: Vietnamese quote plus Latin names is not leftover EN."""
    samples = [
        '"thì xin Thiên Chúa ban cho anh sự khoan dung, Levi Ironwood."',
        '"Một tia chiến thắng thoáng qua trong mắt Levi."',
        '"Theo hiểu biết của anh, Qorbin Ravenbane có giết Alan Montague hay Theodore Montague không?"',
    ]
    for text in samples:
        assert find_en_dialogue_residue(text) == [], text


def test_find_en_dialogue_residue_long_quote_over_400_chars():
    # Codex: former 400-char ceiling missed long EN dialogue.
    body = (
        "According to kingdom law, unawakened individuals cannot be deployed to "
        "active battlefields until they meet age and Class requirements. "
        "You are not sixteen either, and that creates a serious problem for us. "
        "However, there is a special training track for younger recruits who "
        "still want to serve the crown without waiting for a full awakening. "
        "Does that make sense to you right now, or should I explain the rules again?"
    )
    assert len(body) > 400
    text = f'Anh ta nói: "{body}" Rồi im lặng.'
    hits = find_en_dialogue_residue(text)
    assert hits, "long EN dialogue must be detected"
    assert "According to kingdom" in hits[0]
