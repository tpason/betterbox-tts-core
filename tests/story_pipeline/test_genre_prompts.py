from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = ROOT / "scripts" / "story_pipeline"
for path in (ROOT, SCRIPT_DIR):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from genre_prompts import (
    GENRE_HE_THONG,
    GENRE_HUYEN_HUYEN,
    GENRE_KOREAN_CULTIVATION,
    GENRE_TIEN_HIEP,
    GENRE_WESTERN_FANTASY,
    detect_genre,
    get_translate_genre_addendum,
    infer_genre_from_story_signals,
    resolve_genre_from_context,
)


class GenrePromptsTest(unittest.TestCase):
    def test_korean_web_novel_defaults_to_western_fantasy(self) -> None:
        self.assertEqual(
            detect_genre("Korean Web Novel", raw_language="ko", source_code="naver_series"),
            GENRE_WESTERN_FANTASY,
        )

    def test_korean_or_naver_fantasy_is_not_chinese_huyen_huyen(self) -> None:
        self.assertEqual(
            detect_genre("Korean, Naver Series, Fantasy", raw_language="ko", source_code="naver_series"),
            GENRE_WESTERN_FANTASY,
        )

    def test_english_fantasy_is_western_fantasy(self) -> None:
        self.assertEqual(
            detect_genre("Fantasy, Academy, Action", raw_language="en", source_code="royalroad"),
            GENRE_WESTERN_FANTASY,
        )

    def test_chinese_fantasy_still_uses_huyen_huyen(self) -> None:
        self.assertEqual(
            detect_genre("Fantasy, Huyền huyễn", raw_language="zh", source_code="qidian"),
            GENRE_HUYEN_HUYEN,
        )

    def test_chinese_xianxia_keeps_tien_hiep_priority(self) -> None:
        self.assertEqual(
            detect_genre("Tiên hiệp, Hệ thống", raw_language="zh", source_code="qidian"),
            GENRE_TIEN_HIEP,
        )

    def test_system_addendum_distinguishes_chinese_from_litrpg(self) -> None:
        addendum = get_translate_genre_addendum(GENRE_HE_THONG)

        self.assertIn("Trung/tu luyện", addendum)
        self.assertIn("LitRPG/fantasy Hàn/Tây", addendum)

    def test_char_map_fills_missing_genre(self) -> None:
        char_map = "## Thể loại: Fantasy kiểu Korean light novel\n## Không dùng từ Hán Việt cổ phong"

        self.assertEqual(
            resolve_genre_from_context("", raw_language="vi", source_code="hako", char_map=char_map),
            GENRE_WESTERN_FANTASY,
        )

    def test_char_map_overrides_ambiguous_fantasy(self) -> None:
        char_map = "## Thể loại: Fantasy phương Tây\n### Enkrid\n- Ngôi thứ ba: anh ta"

        self.assertEqual(
            resolve_genre_from_context("Fantasy", raw_language="vi", source_code="hako", char_map=char_map),
            GENRE_WESTERN_FANTASY,
        )

    def test_regressor_cultivation_title_detects_korean_cultivation(self) -> None:
        genre = infer_genre_from_story_signals(
            title="A Regressor's Tale of Cultivation",
            raw_language="en",
            source_code="wetriedtls",
        )
        self.assertEqual(genre, GENRE_KOREAN_CULTIVATION)

    def test_reincarnation_cultivation_adds_trong_sinh_not_regressor(self) -> None:
        genre = infer_genre_from_story_signals(
            title="My Reincarnation Tale of Cultivation",
            raw_language="en",
            source_code="wetriedtls",
        )
        self.assertEqual(genre, f"{GENRE_KOREAN_CULTIVATION},trong_sinh")

    def test_blank_category_wetriedtls_cultivation_not_western_fantasy(self) -> None:
        self.assertEqual(
            detect_genre("A Regressor's Tale of Cultivation", raw_language="en", source_code="wetriedtls"),
            GENRE_KOREAN_CULTIVATION,
        )
        self.assertEqual(
            resolve_genre_from_context(
                "",
                title="A Regressor's Tale of Cultivation",
                raw_language="en",
                source_code="wetriedtls",
            ),
            GENRE_KOREAN_CULTIVATION,
        )

    def test_filter_char_map_keeps_leads_off_screen(self) -> None:
        from genre_prompts import filter_char_map_for_text

        char_map = """## Story voice
- No hắn/nàng

### Enkrid
- vai trò: male_lead
- ngôi thứ ba: anh ta

### Shinar
- vai trò: female_lead
- ngôi thứ ba: cô ta

### RandomNpc
- vai trò: phụ
- tên: Bob
"""
        filtered = filter_char_map_for_text(char_map, "Bob walked into the room.")
        assert "Enkrid" in filtered or "male_lead" in filtered
        assert "Shinar" in filtered or "female_lead" in filtered


if __name__ == "__main__":
    unittest.main()
