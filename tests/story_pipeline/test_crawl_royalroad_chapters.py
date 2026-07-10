from __future__ import annotations

from scripts.story_pipeline.crawl_royalroad_chapters import (
    extract_chapter_text,
    is_forbidden_page,
    normalize_chapter_url,
    parse_chapter_number_from_title,
    parse_chapter_id,
)


def test_normalize_chapter_url_joins_relative_href() -> None:
    story = "https://www.royalroad.com/fiction/43318/the-butcher-of-gadobhra/"
    href = "/fiction/43318/the-butcher-of-gadobhra/chapter/1302287/chapter-325-coffee"
    assert normalize_chapter_url(story, href).endswith("/chapter-325-coffee")


def test_parse_chapter_number_from_title() -> None:
    assert parse_chapter_number_from_title("Chapter 325: Coffee", 9) == 325
    assert parse_chapter_number_from_title("Author note", 9) == 9


def test_parse_chapter_id_short_url() -> None:
    assert parse_chapter_id("https://www.royalroad.com/fiction/chapter/1088155", 1) == "1088155"


def test_is_forbidden_page_detects_title() -> None:
    html = "<html><head><title>Forbidden | Royal Road</title></head><body></body></html>"
    assert is_forbidden_page(html) is True


def test_extract_chapter_text_fallback_inner() -> None:
    html = """
    <html><body>
      <div class="chapter-inner">
        <p>Line one.</p><p>Line two.</p>
      </div>
    </body></html>
    """
    text = extract_chapter_text(html)
    assert "Line one." in text
    assert "Line two." in text
