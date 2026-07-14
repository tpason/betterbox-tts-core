#!/usr/bin/env python3
"""Unit tests for category_taxonomy (no DB required)."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from story_db.story_pipeline_db.category_taxonomy import (
    PRIMARY_FALLBACK_SLUG,
    browse_normalized_name,
    canonical_to_pipeline_genre,
    is_junk_tag,
    map_source_tags_to_canonical,
    map_tag_to_canonical,
    pick_primary,
)


def test_title_hints() -> None:
    from story_db.story_pipeline_db.category_taxonomy import collect_canonical_slugs

    assert "trong-sinh" in collect_canonical_slugs(
        title="A Regressor's Tale of Cultivation",
        description="",
    )
    assert "tien-hiep" in collect_canonical_slugs(
        title="A Regressor's Tale of Cultivation",
        description="",
    )
    assert collect_canonical_slugs(category="Original, English") == []
    assert "ngon-tinh" in collect_canonical_slugs(title="Xuyên Nhanh: Nữ Phụ Ngôn Tình")


def test_junk_n_chapters() -> None:
    assert is_junk_tag("1551 Chapters")
    assert is_junk_tag("Original")
    assert is_junk_tag("English")
    assert is_junk_tag("ONGOING")
    assert not is_junk_tag("LitRPG")
    assert not is_junk_tag("Tiên Hiệp")


def test_map_rr_tags() -> None:
    tags = [
        "Original",
        "ONGOING",
        "LitRPG",
        "Portal Fantasy / Isekai",
        "1551 Chapters",
        "English",
        "Royal Road",
        "Fantasy",
    ]
    mapped = map_source_tags_to_canonical(tags, source_code="royalroad", language="en")
    assert "he-thong" in mapped  # LitRPG
    assert "xuyen-khong" in mapped  # isekai
    assert pick_primary(mapped) in {"he-thong", "xuyen-khong", "phuong-tay"}


def test_rr_soup_demotes_cn_without_title() -> None:
    from story_db.story_pipeline_db.category_taxonomy import collect_canonical_slugs

    soup = (
        "Original, Time Loop, Adventure, Fantasy, Mystery, Magic, LitRPG, "
        "Cultivation, Wuxia, Portal Fantasy / Isekai, Sci-fi"
    )
    # Without cultivation in title, CN genres should not win primary on RR
    slugs = collect_canonical_slugs(
        category=soup,
        title="A Nerubian's Journey",
        source_code="royalroad",
        language="en",
    )
    assert pick_primary(slugs) != "tien-hiep"
    assert pick_primary(slugs) in {"trong-sinh", "he-thong", "xuyen-khong", "phuong-tay", "khoa-huyen"}

    # Title with cultivation should allow tien-hiep
    slugs2 = collect_canonical_slugs(
        category="LitRPG, Fantasy",
        title="A Regressor's Tale of Cultivation",
        source_code="royalroad",
        language="en",
    )
    assert "tien-hiep" in slugs2 or "trong-sinh" in slugs2


def test_map_vi_tags() -> None:
    assert map_tag_to_canonical("Tiên Hiệp") == "tien-hiep"
    assert map_tag_to_canonical("Ngôn Tình") == "ngon-tinh"
    mapped = map_source_tags_to_canonical(["Tiên Hiệp", "Huyền Huyễn", "Original"])
    assert mapped[0] == "tien-hiep"  # priority order
    assert pick_primary(mapped) == "tien-hiep"


def test_empty_fallback_khac() -> None:
    assert pick_primary([]) == PRIMARY_FALLBACK_SLUG
    assert map_source_tags_to_canonical(["Original", "English", "99 Chapters"]) == []
    assert pick_primary(map_source_tags_to_canonical(["Original"])) == PRIMARY_FALLBACK_SLUG


def test_pipeline_map() -> None:
    assert canonical_to_pipeline_genre("tien-hiep") == "tien_hiep"
    assert canonical_to_pipeline_genre("phuong-tay") == "western_fantasy"
    assert canonical_to_pipeline_genre("he-thong") == "he_thong"


def test_browse_normalized_name() -> None:
    assert browse_normalized_name("do-thi") == "do thi"
    assert browse_normalized_name("dam-my") == "dam my"
    assert browse_normalized_name("light-novel") == "light novel"
    # Must not ASCII-fold display names (Đô Thị → o thi).
    assert browse_normalized_name("do-thi") != "o thi"


if __name__ == "__main__":
    test_junk_n_chapters()
    test_map_rr_tags()
    test_rr_soup_demotes_cn_without_title()
    test_map_vi_tags()
    test_empty_fallback_khac()
    test_pipeline_map()
    test_browse_normalized_name()
    test_title_hints()
    print("OK category_taxonomy tests")
