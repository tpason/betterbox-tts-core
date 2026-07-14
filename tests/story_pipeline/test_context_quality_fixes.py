"""Tests for char-map pronoun normalization and glossary surface pruning."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = ROOT / "scripts" / "story_pipeline"
for p in (str(ROOT), str(SCRIPT_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from genre_prompts import normalize_char_map_for_genre, validate_char_map, load_char_map
from story_memory import (
    StoryMemory,
    apply_seed_glossary_replacements,
    find_story_memory_quality_issues,
    is_overbroad_glossary_surface,
    load_seed_glossary,
)


def test_normalize_char_map_strips_han_for_korean_cultivation() -> None:
    raw = """## Thể loại: Tu tiên Hàn Quốc (korean cultivation)

### Seo Eun-Hyun
- Ngôi thứ ba: anh ta/hắn
- Tự xưng: tôi
"""
    fixed, changes = normalize_char_map_for_genre(raw, "korean_cultivation")
    assert "hắn" not in fixed.split("Ngôi thứ ba:")[1].splitlines()[0]
    assert changes
    assert validate_char_map(fixed) == []


def test_normalize_char_map_noop_for_tien_hiep() -> None:
    raw = """## Thể loại: tiên hiệp

### Lý Mộ Trần
- Ngôi thứ ba: hắn
"""
    fixed, changes = normalize_char_map_for_genre(raw, "tien_hiep")
    assert fixed == raw
    assert changes == []


def test_load_char_map_applies_normalize_by_default(tmp_path: Path) -> None:
    cm_file = tmp_path / "map.txt"
    cm_file.write_text(
        """## Thể loại: western fantasy

### Hero
- Ngôi thứ ba: hắn
""",
        encoding="utf-8",
    )
    loaded = load_char_map(str(cm_file), genre="western_fantasy")
    assert "hắn" not in loaded
    assert "anh ta" in loaded


def test_overbroad_glossary_surface_quay_tro_lai() -> None:
    assert is_overbroad_glossary_surface("quay trở lại", "Hồi Quy")
    assert not is_overbroad_glossary_surface("Thuốc Cửu Chuyển Bảo Tâm x1", "Thuốc Bảo Tâm Quyền Cửu Chuyển x1")


def test_seed_glossary_no_quay_tro_lai_in_regression_wrong() -> None:
    items = load_seed_glossary("korean_cultivation")
    regression = next(i for i in items if i.get("canonical_vi") == "Hồi Quy")
    wrong = {w.lower() for w in regression.get("wrong_translations", [])}
    assert "quay trở lại" not in wrong
    assert "return" not in wrong


def test_find_story_memory_quality_skips_overbroad_phrase() -> None:
    mem = StoryMemory()
    apply_seed_glossary_replacements(mem, "korean_cultivation")
    text = "Anh ta quay trở lại căn phòng và ngồi xuống."
    issues = find_story_memory_quality_issues(text, mem, genre="korean_cultivation")
    assert not any("quay trở lại" in i for i in issues)


def test_find_story_memory_quality_skips_lowercase_common_word() -> None:
    mem = StoryMemory(
        glossary=[{
            "canonical_vi": "Cảm Ngộ",
            "wrong_translations": ["Cảm Nhận", "cảm nhận"],
            "priority": True,
        }]
    )
    mem.replacements.update({"cảm nhận": "Cảm Ngộ"})
    text = "Hắn có cảm nhận kỳ lạ về linh khí."
    issues = find_story_memory_quality_issues(text, mem, genre="korean_cultivation")
    assert not any("cảm nhận" in i for i in issues)


def test_find_story_memory_skips_title_case_common_word() -> None:
    mem = StoryMemory(
        glossary=[{
            "canonical_vi": "Sư Phụ",
            "wrong_translations": ["Thầy"],
            "priority": True,
        }]
    )
    text = "Thầy dạy hắn tu luyện."
    issues = find_story_memory_quality_issues(text, mem, genre="korean_cultivation")
    assert not any("Thầy" in i for i in issues)


def test_filter_char_map_fits_context_budget() -> None:
    from genre_prompts import load_char_map, find_char_map_file, filter_char_map_for_text
    from polish_chapter_texts_ollama import build_messages, SYSTEM_PROMPT

    sid = "55a98abd-8584-474b-8385-53e2823f9539"
    cm = load_char_map(find_char_map_file(story_id=sid), sid)
    chunk = "Dong Ryong looked at Songhwa. " * 200
    focused = filter_char_map_for_text(cm, chunk)
    assert len(focused) <= 4600, f"focused char-map too large: {len(focused)}"
    msgs = build_messages(chunk[:3500], "full", "western_fantasy", cm, "", "")
    total = len(msgs[0]["content"]) + len(msgs[1]["content"])
    assert total < 22000, f"prompt still bloated: {total} chars (~{total//3} tokens)"


def test_qa_gate_false_skips_glossary_enforcement() -> None:
    mem = StoryMemory(
        glossary=[{
            "canonical_vi": "Ma Thuật",
            "wrong_translations": ["Phép Thuật"],
            "qa_gate": False,
        }]
    )
    text = "Hắn dùng phép thuật tấn công."
    issues = find_story_memory_quality_issues(text, mem, genre="western_fantasy")
    assert not any("Phép Thuật" in i for i in issues)
