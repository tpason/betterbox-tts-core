#!/usr/bin/env python3
"""TP D3 chunk-seam echo-trim tests (strip_echoed_preceding).

Run: viterbox/venv/bin/python -I -m pytest scripts/story_pipeline/test_seam_trim.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import check_translation_quality as ctq  # noqa: E402

PRECEDING = (
    "Mỗi ngày đều là một cuộc tập luyện địa ngục. "
    "Cho đến khi võ thuật gọi là Đoạn Sơn Kiếm Pháp hoàn toàn hòa vào thân thể tôi!"
)


def test_leading_echo_stripped():
    # The next chunk re-emits the last sentence of the preceding context, then continues.
    out = (
        "Cho đến khi võ thuật gọi là Đoạn Sơn Kiếm Pháp hoàn toàn hòa vào thân thể tôi! "
        "Sau khi đánh bại các tu chân, tòa nhà của môn phái lại một lần nữa yên bình."
    )
    trimmed, n = ctq.strip_echoed_preceding(out, PRECEDING)
    assert n == 1, n
    assert "Sau khi đánh bại các tu chân" in trimmed
    assert "Đoạn Sơn Kiếm Pháp" not in trimmed  # the echoed sentence is gone


def test_multi_sentence_leading_echo():
    out = (
        "Mỗi ngày đều là một cuộc tập luyện địa ngục. "
        "Cho đến khi võ thuật gọi là Đoạn Sơn Kiếm Pháp hoàn toàn hòa vào thân thể tôi! "
        "Rồi tôi bước ra khỏi sơn môn với thanh kiếm trên lưng."
    )
    trimmed, n = ctq.strip_echoed_preceding(out, PRECEDING)
    assert n == 2, n
    assert trimmed.startswith("Rồi tôi bước ra khỏi sơn môn")


def test_no_echo_untouched():
    out = "Một buổi sáng hoàn toàn khác bắt đầu. Sương mù phủ kín thung lũng phía xa."
    trimmed, n = ctq.strip_echoed_preceding(out, PRECEDING)
    assert n == 0
    assert trimmed == out


def test_interior_repeat_not_touched():
    # A repeat that is NOT at the very start must be left for the de-dup pass, not here.
    out = (
        "Một ngày mới mở ra trước mắt tôi với bao dự định dang dở. "
        "Cho đến khi võ thuật gọi là Đoạn Sơn Kiếm Pháp hoàn toàn hòa vào thân thể tôi!"
    )
    trimmed, n = ctq.strip_echoed_preceding(out, PRECEDING)
    assert n == 0  # echo is interior (2nd sentence), seam-trim only touches the lead
    assert trimmed == out


def test_never_removes_whole_output():
    # If every sentence echoes the context, do nothing (avoid destroying the chunk).
    out = PRECEDING
    trimmed, n = ctq.strip_echoed_preceding(out, PRECEDING)
    assert n == 0
    assert trimmed == out


def test_short_echo_ignored():
    # A sub-threshold leading sentence must not be stripped even if it matches.
    prec = "Vâng."
    out = "Vâng. Rồi mọi chuyện bắt đầu thay đổi theo một hướng không ai ngờ tới."
    trimmed, n = ctq.strip_echoed_preceding(out, prec)
    assert n == 0
    assert trimmed == out


def test_empty_preceding_noop():
    out = "Một câu văn bình thường để kiểm tra điều kiện biên của hàm."
    assert ctq.strip_echoed_preceding(out, "") == (out, 0)
    assert ctq.strip_echoed_preceding("", PRECEDING) == ("", 0)


def test_paragraph_structure_preserved():
    out = (
        "Cho đến khi võ thuật gọi là Đoạn Sơn Kiếm Pháp hoàn toàn hòa vào thân thể tôi!\n\n"
        "Đoạn văn thứ hai mở ra một khung cảnh mới mẻ và rộng lớn hơn trước.\n\n"
        "Đoạn văn thứ ba khép lại chương với một lời hứa hẹn đầy bí ẩn."
    )
    trimmed, n = ctq.strip_echoed_preceding(out, PRECEDING)
    assert n == 1
    assert trimmed.count("\n\n") == 1  # two paragraphs remain, one separator
    assert trimmed.startswith("Đoạn văn thứ hai")


def test_flag_default_off():
    saved = os.environ.pop("POLISH_SAFE_SEAM_TRIM", None)
    try:
        assert ctq.safe_seam_trim_enabled() is False
        for v in ("1", "true", "yes", "on", "ON", "True"):
            os.environ["POLISH_SAFE_SEAM_TRIM"] = v
            assert ctq.safe_seam_trim_enabled() is True
        for v in ("", "0", "false", "no"):
            os.environ["POLISH_SAFE_SEAM_TRIM"] = v
            assert ctq.safe_seam_trim_enabled() is False
    finally:
        os.environ.pop("POLISH_SAFE_SEAM_TRIM", None)
        if saved is not None:
            os.environ["POLISH_SAFE_SEAM_TRIM"] = saved


if __name__ == "__main__":
    import pytest

    raise SystemExit(pytest.main([__file__, "-q"]))
