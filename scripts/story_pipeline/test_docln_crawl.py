#!/usr/bin/env python3
"""Unit tests for DocLN catalog/chapter extraction (no network)."""
from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.story_pipeline.crawl_docln_chapters import (  # noqa: E402
    classify_chapter_title,
    classify_volume_title,
    extract_chapter_text,
    extract_chapters,
)
from scripts.story_pipeline.crawl_utils import decode_hako_protected_content  # noqa: E402
from scripts.story_pipeline.discover_hot_stories import (  # noqa: E402
    _docln_story_path,
)
from bs4 import BeautifulSoup  # noqa: E402


CATALOG_HTML = """
<html><body>
<ul class="list-chapters at-series">
  <li><div class="chapter-name">
    <a href="/sang-tac/20681-nguoi-giay/c304120-chuong-1-nguoi-la" title="Chương 1: Người lạ">Chương 1: Người lạ</a>
  </div></li>
  <li class="none"><div class="chapter-name">
    <a href="/sang-tac/20681-nguoi-giay/c306428-chuong-2-giai-oan" title="Chương 2: Giải oan">Chương 2: Giải oan</a>
  </div></li>
  <li><div class="chapter-name">
    <a href="/sang-tac/20681-nguoi-giay/c999-minh-hoa-nhan-vat" title="Minh họa nhân vật: Ken">Minh họa nhân vật: Ken</a>
  </div></li>
  <li><div class="chapter-name">
    <a href="/truyen/139-mushoku/c111-chap-1-mo-dau" title="Chap 1: Mở đầu">Chap 1: Mở đầu</a>
  </div></li>
  <li><div class="chapter-name">
    <a href="/ai-dich/23471-hoi-quy/c1-seo-eun-hyun" title="Seo Eun Hyun">Seo Eun Hyun</a>
  </div></li>
  <li><div class="chapter-name">
    <a href="/ai-dich/23471-hoi-quy/c2-ngoai-truyen-1" title="Ngoại Truyện 1">Ngoại Truyện 1</a>
  </div></li>
  <li><div class="chapter-name">
    <a href="/ai-dich/23471-hoi-quy/c3-thong-bao" title="Thông báo: nghỉ dịch">Thông báo: nghỉ dịch</a>
  </div></li>
</ul>
</body></html>
"""

VOLUME_CATALOG_HTML = """
<html><body>
<header class="sect-header" id="volume_1"><span class="sect-title">Minh Họa</span></header>
<div class="list-chapters">
  <ul class="list-chapters">
    <li><a href="/ai-dich/23471/c1-seo" title="Seo Eun Hyun">Seo Eun Hyun</a></li>
    <li><a href="/ai-dich/23471/c2-banner" title="Banner AI by GayPT">Banner AI by GayPT</a></li>
  </ul>
</div>
<header class="sect-header" id="volume_2"><span class="sect-title">Cảnh Giới Tu Luyện</span></header>
<div>
  <ul class="list-chapters">
    <li><a href="/ai-dich/23471/c3-tieu-canh" title="Tiểu Cảnh Giới">Tiểu Cảnh Giới</a></li>
  </ul>
</div>
<header class="sect-header" id="volume_3"><span class="sect-title">ARC 1 - Thiên Khước</span></header>
<div>
  <ul class="list-chapters">
    <li><a href="/ai-dich/23471/c10-tu" title="Tự (序) - Vòng lặp thứ 0">Tự (序) - Vòng lặp thứ 0</a></li>
    <li><a href="/ai-dich/23471/c11-chuong-1" title="Chương 1 - Ngày đầu tiên">Chương 1 - Ngày đầu tiên</a></li>
    <li><a href="/ai-dich/23471/c12-thong-bao" title="Thông báo nhỏ">Thông báo nhỏ</a></li>
  </ul>
</div>
<header class="sect-header" id="volume_4"><span class="sect-title">Ngoại Truyện</span></header>
<div>
  <ul class="list-chapters">
    <li><a href="/ai-dich/23471/c99-ngoai-1" title="Ngoại Truyện 1">Ngoại Truyện 1</a></li>
  </ul>
</div>
</body></html>
"""

# Encrypted stub: xor_shuffle with key "ab", payload encodes "<p>Hello DocLN</p>"
# Built in test_decode for clarity — here we only assert extract_chapters filters.


class DoclnCrawlTests(unittest.TestCase):
    def test_classify_pdf_illustrations_as_meta(self) -> None:
        self.assertEqual(classify_chapter_title("PDF & Illustrations"), "meta")
        self.assertEqual(classify_chapter_title("Illustrations"), "meta")
        # "thông báo" is classified as notice before the promo keyword.
        self.assertEqual(classify_chapter_title("Thông báo quảng bá tác phẩm mới"), "notice")
        self.assertEqual(classify_chapter_title("Promo teaser volume 1"), "promo")

    def test_docln_story_path_accepts_boards_skips_chapters(self) -> None:
        self.assertEqual(
            _docln_story_path("/ai-dich/26164-reincarnated-into-two-bodies"),
            "/ai-dich/26164-reincarnated-into-two-bodies",
        )
        self.assertEqual(
            _docln_story_path("/truyen/139-that-nghiep-tai-sinh/"),
            "/truyen/139-that-nghiep-tai-sinh",
        )
        self.assertEqual(
            _docln_story_path("https://docln.net/sang-tac/20681-nguoi-giay"),
            "/sang-tac/20681-nguoi-giay",
        )
        self.assertIsNone(_docln_story_path("/ai-dich"))
        self.assertIsNone(_docln_story_path("/ai-dich/26164-foo/c1-chuong-1"))
        self.assertIsNone(_docln_story_path("/the-loai/tien-hiep"))

    def test_docln_slug_title_fallback_shape(self) -> None:
        # Cover-only cards: discovery derives a readable title from the slug.
        path = _docln_story_path("/ai-dich/26164-reincarnated-into-two-bodies")
        self.assertIsNotNone(path)
        assert path is not None
        slug_tail = re.sub(r"^\d+-", "", path.rsplit("/", 1)[-1])
        self.assertEqual(slug_tail.replace("-", " "), "reincarnated into two bodies")

    def test_extract_chapters_accepts_sang_tac_and_skips_fanart(self) -> None:
        soup = BeautifulSoup(CATALOG_HTML, "html.parser")
        chapters = extract_chapters(soup, "https://docln.net/truyen/20681-nguoi-giay")
        titles = [c.title for c in chapters]
        self.assertIn("Chương 1: Người lạ", titles)
        self.assertIn("Chương 2: Giải oan", titles)
        self.assertIn("Chap 1: Mở đầu", titles)
        # Flat TOC: character-name-only kept historically; notice/minh họa filtered.
        self.assertIn("Seo Eun Hyun", titles)
        self.assertIn("Ngoại Truyện 1", titles)
        self.assertTrue(all("Minh họa" not in t for t in titles))
        self.assertTrue(all("Thông báo" not in t for t in titles))
        self.assertTrue(any("/sang-tac/" in c.url for c in chapters))
        self.assertTrue(any("/truyen/" in c.url for c in chapters))
        self.assertTrue(any("/ai-dich/" in c.url for c in chapters))
        self.assertEqual([c.number for c in chapters], list(range(1, len(chapters) + 1)))

    def test_volume_aware_skips_meta_volumes(self) -> None:
        soup = BeautifulSoup(VOLUME_CATALOG_HTML, "html.parser")
        self.assertEqual(classify_volume_title("Minh Họa"), "meta")
        self.assertEqual(classify_volume_title("ARC 1 - Thiên Khước"), "story")
        self.assertEqual(classify_volume_title("Ngoại Truyện"), "ngoai")
        chapters = extract_chapters(soup, "https://docln.net/ai-dich/23471-hoi-quy")
        titles = [c.title for c in chapters]
        self.assertEqual(
            titles,
            [
                "Tự (序) - Vòng lặp thứ 0",
                "Chương 1 - Ngày đầu tiên",
                "Ngoại Truyện 1",
            ],
        )
        self.assertEqual([c.number for c in chapters], [1, 2, 3])
        self.assertEqual(chapters[0].volume, "ARC 1 - Thiên Khước")
        self.assertEqual(chapters[0].volume_kind, "story")
        self.assertEqual(chapters[2].volume_kind, "ngoai")
        self.assertNotIn("Seo Eun Hyun", titles)
        self.assertNotIn("Tiểu Cảnh Giới", titles)
        self.assertNotIn("Thông báo nhỏ", titles)

    def test_volume_include_meta(self) -> None:
        soup = BeautifulSoup(VOLUME_CATALOG_HTML, "html.parser")
        chapters = extract_chapters(
            soup, "https://docln.net/ai-dich/23471-hoi-quy", include_meta=True
        )
        kinds = {c.title: c.kind for c in chapters}
        self.assertEqual(kinds.get("Seo Eun Hyun"), "meta")
        self.assertEqual(kinds.get("Thông báo nhỏ"), "notice")
        self.assertTrue(any(c.is_locked and c.lock_reason == "docln_meta" for c in chapters if c.title == "Seo Eun Hyun"))

    def test_decode_xor_shuffle_roundtrip(self) -> None:
        import base64
        import json

        key = "ab"
        plain = "<p>Hello DocLN chapter</p>"
        raw = plain.encode("utf-8")
        xored = bytes(b ^ key.encode()[i % 2] for i, b in enumerate(raw))
        payload = "0000" + base64.b64encode(xored).decode("ascii")
        node = BeautifulSoup(
            f'<div id="chapter-c-protected" data-s="xor_shuffle" data-k="{key}" '
            f'data-c={json.dumps([payload])!r}></div>',
            "html.parser",
        ).select_one("#chapter-c-protected")
        self.assertEqual(decode_hako_protected_content(node), "Hello DocLN chapter")

    def test_extract_chapter_text_uses_protected_payload(self) -> None:
        import base64
        import json

        key = "xy"
        plain = "<p>" + ("Đây là nội dung chương DocLN. " * 8) + "</p>"
        raw = plain.encode("utf-8")
        xored = bytes(b ^ key.encode()[i % len(key)] for i, b in enumerate(raw))
        payload = "0000" + base64.b64encode(xored).decode("ascii")
        html = f"""
        <html><body>
          <h4 class="title-item">Chương 1</h4>
          <div id="chapter-content">
            <p style="display:none">Chương 1</p>
            <div id="chapter-c-protected" data-s="xor_shuffle" data-k="{key}"
                 data-c='{json.dumps([payload])}' style="display:none"></div>
            <div class="note-reg">Ghi chú phụ không phải nội dung chính</div>
          </div>
        </body></html>
        """
        text = extract_chapter_text(html)
        self.assertIn("Đây là nội dung chương DocLN", text)
        self.assertNotIn("Ghi chú phụ", text)


if __name__ == "__main__":
    unittest.main()
