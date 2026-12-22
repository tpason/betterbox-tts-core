from scripts.story_pipeline.translate_story_metadata_ollama import (
    clean_description,
    clean_one_line,
    looks_vietnamese,
    needs_localization,
    parse_fields,
)


def test_looks_vietnamese():
    assert looks_vietnamese("Chuyến phiêu lưu của pháp sư")
    assert not looks_vietnamese("Second Life as a Soldier")


def test_needs_localization_chapter_and_en():
    assert needs_localization("Chapter 1: A Second Sunrise", language="en")
    assert needs_localization("Voidwalker - A LitRPG Adventure", language="en")
    assert not needs_localization("Chương 1: Bình minh thứ hai", language="en")
    assert not needs_localization("Vĩnh Thoái Hiệp Sĩ", language="vi")


def test_clean_description_strips_rr_tag_salad():
    raw = "Một pháp sư tái sinh.\n\nOriginal ONGOING LitRPG Portal Fantasy\nCòn lại đoạn này."
    out = clean_description(raw)
    assert "ONGOING" not in out
    assert "pháp sư" in out
    assert clean_one_line('  "Hello"  ') == "Hello"


def test_parse_fields():
    assert parse_fields("all") == {"title", "chapters", "description"}
    assert parse_fields("title,description") == {"title", "description"}
