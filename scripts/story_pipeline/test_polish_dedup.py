#!/usr/bin/env python3
"""TP D1 — safe de-dup extension tests.

The paragraph-level `dedupe_polished_repeats` catches whole-paragraph dups and
>=3-paragraph runs, but missed two chunk-boundary signatures seen on repolished
Regressor chapters: (1) prefix echoes — a standalone paragraph that is the verbatim
prefix of the next paragraph; (2) sentence-level verbatim repeats inside larger
paragraphs. `POLISH_SAFE_DEDUP` (OFF by default) adds both passes. OFF must be
byte-identical to historical behavior; dialogue echoes and paraphrases must be kept.
"""
import os
import sys
from pathlib import Path

import pytest

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import check_translation_quality as ctq  # noqa: E402


@pytest.fixture
def flag(monkeypatch):
    def _set(on: bool):
        if on:
            monkeypatch.setenv("POLISH_SAFE_DEDUP", "1")
        else:
            monkeypatch.delenv("POLISH_SAFE_DEDUP", raising=False)
    yield _set
    monkeypatch.delenv("POLISH_SAFE_DEDUP", raising=False)


# Real ch9 signature: standalone echo paragraph then superset paragraph.
PREFIX_ECHO = (
    "Mỗi ngày đều là một cuộc tập luyện địa ngục. "
    "Cho đến khi võ thuật gọi là Đoạn Sơn Kiếm Pháp hoàn toàn hòa vào thân thể ta!\n\n"
    "Mỗi ngày đều là một cuộc tập luyện địa ngục. "
    "Cho đến khi võ thuật gọi là Đoạn Sơn Kiếm Pháp hoàn toàn hòa vào thân thể ta! "
    "Sau khi đánh bại và xua đuổi các tu chân, tòa nhà của môn phái chúng ta bị coi là bất hợp pháp."
)

# Real ch13 signature: an exact verbatim sentence repeated a couple sentences later
# while embedded in a larger paragraph.
SENTENCE_REPEAT = (
    "Tôi nhanh chóng chuyển sang tư thế thấp, phản đòn ở cùng độ cao với thanh côn tay của anh ta. "
    "Anh ta lùi lại một bước để giữ khoảng cách. "
    "Tôi nhanh chóng chuyển sang tư thế thấp, phản đòn ở cùng độ cao với thanh côn tay của anh ta. "
    "Rồi tôi tung đòn quyết định."
)

# ch36 signature: a short dialogue echo that is a SUBSTRING of a longer line — must be kept.
DIALOGUE_ECHO = (
    'Cậu có thể thề rằng suốt đời sẽ không bao giờ cầm kiếm nữa không? '
    'Không bao giờ cầm kiếm nữa?'
)


# ---- OFF (default) must be byte-identical --------------------------------------

def test_off_leaves_prefix_echo_untouched(flag):
    flag(False)
    out, n = ctq.dedupe_polished_repeats(PREFIX_ECHO)
    assert n == 0
    assert out == PREFIX_ECHO


def test_off_leaves_sentence_repeat_untouched(flag):
    flag(False)
    out, n = ctq.dedupe_polished_repeats(SENTENCE_REPEAT)
    assert n == 0
    assert out == SENTENCE_REPEAT


# ---- ON removes the real chunk-boundary signatures -----------------------------

def test_on_drops_prefix_echo(flag):
    flag(True)
    out, n = ctq.dedupe_polished_repeats(PREFIX_ECHO)
    assert n >= 1
    # the standalone echo is gone; the superset (with the continuation) stays
    assert out.count("Mỗi ngày đều là một cuộc tập luyện địa ngục") == 1
    assert "Sau khi đánh bại và xua đuổi các tu chân" in out


def test_on_drops_sentence_repeat(flag):
    flag(True)
    out, n = ctq.dedupe_polished_repeats(SENTENCE_REPEAT)
    assert n >= 1
    assert out.count("Tôi nhanh chóng chuyển sang tư thế thấp") == 1
    assert "Rồi tôi tung đòn quyết định." in out
    assert "Anh ta lùi lại một bước" in out


# ---- Safety: dialogue echo / paraphrase must survive even when ON --------------

def test_on_keeps_short_dialogue_echo(flag):
    flag(True)
    out, n = ctq.dedupe_polished_repeats(DIALOGUE_ECHO)
    assert n == 0
    assert "Không bao giờ cầm kiếm nữa?" in out
    assert "Cậu có thể thề rằng" in out


# ---- Detector tracks the flag --------------------------------------------------

def test_detector_off_misses_prefix_echo(flag):
    flag(False)
    assert ctq._has_repeated_content(PREFIX_ECHO) is False


def test_detector_on_flags_prefix_echo(flag):
    flag(True)
    assert ctq._has_repeated_content(PREFIX_ECHO) is True


def test_detector_on_flags_sentence_repeat(flag):
    flag(True)
    assert ctq._has_repeated_content(SENTENCE_REPEAT) is True


# ---- First occurrence is always the one kept -----------------------------------

def test_keeps_first_occurrence_order(flag):
    flag(True)
    text = (
        "Câu mở đầu giữ nguyên vị trí đầu tiên trong đoạn văn này nhé. "
        "Một câu đệm trung gian ở giữa. "
        "Câu mở đầu giữ nguyên vị trí đầu tiên trong đoạn văn này nhé. "
        "Câu kết thúc độc nhất."
    )
    out, n = ctq.dedupe_polished_repeats(text)
    assert n == 1
    assert out.index("Câu mở đầu") < out.index("Câu kết thúc độc nhất")
    assert out.count("Câu mở đầu giữ nguyên vị trí đầu tiên") == 1


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
