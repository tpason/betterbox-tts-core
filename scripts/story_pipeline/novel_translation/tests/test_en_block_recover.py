"""Unit tests for EN-block recovery (no Ollama)."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))

from scripts.story_pipeline.novel_translation import en_block_recover as ebr


def test_find_large_en_blocks_en_source_uses_loose_threshold():
    short = "A" * 100  # below 200-char loose threshold
    long = (
        "The ancient cultivator walked slowly across the mountain ridge under the moonlight "
        "and whispered secrets about the long path of cultivation he once walked for many years "
        "while the cold wind brushed against his worn robes near the cliff edge."
    )
    assert len(long) >= 200
    text = f"Câu Việt.\n\n{short}\n\n{long}\n\nHết."
    blocks = ebr.find_large_en_blocks(text, "en")
    assert len(blocks) == 1
    assert long.strip() in blocks[0] or blocks[0] in long


def test_find_large_en_blocks_non_en_uses_tight_threshold():
    mid = "B" * 90
    blocks = ebr.find_large_en_blocks(f"Việt {mid} xong", "zh")
    assert len(blocks) == 1


def test_find_large_en_blocks_includes_dialogue_residue():
    """Soldier ch44: quoted EN dialogue (<200 chars) must be recoverable."""
    dlg = (
        '"Listen carefully soldier, we march at dawn and you will not get another chance '
        'to prove yourself on this frontier wall tonight."'
    )
    text = f"Tôi gật đầu.\n\n{dlg}\n\nHọ im lặng."
    blocks = ebr.find_large_en_blocks(text, "en")
    assert blocks, "expected dialogue residue in find_large_en_blocks"
    assert any("march at dawn" in b for b in blocks)


def test_accept_vi_rejects_still_english():
    en = "The ancient cultivator walked slowly across the mountain ridge under the moonlight whispering."
    ok, reason = ebr._accept_vi(en, en + " more English words here for padding length.")
    assert ok is False
    assert reason == "still_english"


def test_accept_vi_ok_vietnamese():
    en = "The ancient cultivator walked slowly across the mountain ridge under the moonlight whispering secrets of old."
    vi = (
        "Tu sĩ cổ đại bước chậm trên sống núi dưới ánh trăng, thì thầm những bí mật cũ kỹ "
        "về con đường tu luyện mà hắn từng đi qua trong nhiều năm."
    )
    ok, reason = ebr._accept_vi(en, vi)
    assert ok is True, reason


def test_recover_replaces_block(monkeypatch):
    en = (
        "The ancient cultivator walked slowly across the mountain ridge under the moonlight "
        "and whispered secrets about the long path of cultivation he once walked for many years "
        "while the cold wind brushed against his worn robes near the cliff edge."
    )
    assert len(en) >= 200
    vi = (
        "Tu sĩ cổ đại bước chậm trên sống núi dưới ánh trăng và thì thầm những bí mật "
        "về con đường tu luyện dài mà anh ta từng đi qua nhiều năm, khi gió lạnh "
        "quét trên áo bào cũ gần mép vực."
    )
    text = f"Mở đầu tiếng Việt.\n\n{en}\n\nKết thúc."

    monkeypatch.setattr(ebr, "_call_translate_span", lambda *a, **k: vi)
    out, warnings, n = ebr.recover_large_en_blocks(text, source_language="en", genre="korean_cultivation")
    assert n == 1
    assert en not in out
    assert vi in out
    assert ebr.find_large_en_blocks(out, "en") == []


def test_recover_disabled(monkeypatch):
    monkeypatch.setenv("NOVEL_EN_BLOCK_RECOVER", "0")
    out, warnings, n = ebr.recover_large_en_blocks("x" * 300, source_language="en")
    assert n == 0
    assert "en_block_recover_disabled" in warnings


def test_name_roster_detect_and_rewrite_clears_gate():
    roster = (
        "Nok-hyeon, Hui-ah, Cheong-ju, Jang-samso, Guoh-oh, Seomun-rim, Geum-lan, Gae-jin, "
        "Gu-sam, Il-mae, Seo-jin, Gijin-tae, Baegi-tae, Heo-jinsu, Sang-hyeon, San-ho, "
        "Geum-jok, Dae-a, Chil-deuk, Pal-oh, Pall-yuk anh em, Yeor-yeok, Geum-sam"
    )
    assert ebr.looks_like_name_roster(roster)
    rewritten = ebr.rewrite_name_roster_span(roster)
    assert ebr.find_large_en_blocks(rewritten, "en") == []
    assert rewritten.startswith("Trong số họ có:")


def test_recover_name_roster_without_llm():
    roster = (
        "Nok-hyeon, Hui-ah, Cheong-ju, Jang-samso, Guoh-oh, Seomun-rim, Geum-lan, Gae-jin, "
        "Gu-sam, Il-mae, Seo-jin, Gijin-tae, Baegi-tae, Heo-jinsu, Sang-hyeon, San-ho, "
        "Geum-jok, Dae-a, Chil-deuk, Pal-oh, Pall-yuk anh em, Yeor-yeok, Geum-sam"
    )
    assert len(roster) >= 200
    text = f"Đoạn Việt trước.\n\n{roster}\n\nĐoạn sau."
    out, warnings, n = ebr.recover_large_en_blocks(text, source_language="en")
    assert n == 1
    assert roster not in out
    assert ebr.find_large_en_blocks(out, "en") == []


def test_name_roster_rejects_english_stat_list():
    stats = (
        "Strength, Agility, Intelligence, Wisdom, Dexterity, Vitality, "
        "Cooking, Farming, Mining, Smithing, Alchemy, Enchanting"
    )
    assert not ebr.looks_like_name_roster(stats)
    text = f"Việt.\n\n{stats}\n\nHết."
    out, warnings, n = ebr.recover_large_en_blocks(text, source_language="en")
    assert n == 0


def test_call_translate_span_disables_think(monkeypatch):
    captured: dict = {}

    class _Resp:
        def raise_for_status(self):
            return None

        def json(self):
            return {"message": {"content": "Bản dịch tiếng Việt đủ dài để chấp nhận."}}

    def fake_post(url, json=None, timeout=None):
        captured["payload"] = json
        return _Resp()

    import requests as req_mod

    monkeypatch.setattr(req_mod, "post", fake_post)
    out = ebr._call_translate_span(
        "Hello world English span for recovery.",
        genre="korean_cultivation",
        ollama_url="http://127.0.0.1:11434",
        model="qwen3:14b",
        timeout=30,
        num_ctx=2048,
        keep_alive="1m",
    )
    assert out.startswith("Bản dịch")
    assert captured["payload"].get("think") is False
