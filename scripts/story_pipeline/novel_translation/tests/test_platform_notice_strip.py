"""Tests for platform anti-scrape notice stripping."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
SCRIPT_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(SCRIPT_DIR))

from platform_notice_strip import (
    is_platform_notice_issue,
    is_platform_notice_line,
    strip_platform_notices,
)


def test_strip_en_royal_road_paragraph():
    raw = (
        "I walked for two hours.\n\n"
        "This story originates from Royal Road. Ensure the author gets the support they deserve.\n\n"
        "Then I saw the gate."
    )
    cleaned, n = strip_platform_notices(raw)
    assert n >= 1
    assert "Royal Road" not in cleaned
    assert "I walked for two hours" in cleaned
    assert "gate" in cleaned


def test_strip_en_obfuscated_site_does_not_wipe_chapter():
    """Soldier ch179: single \\n\\n after title; watermark + Author's Note later."""
    body_lines = [
        "My heartbeat increased as soon as the young noble said my name.",
        "This story originates from a different website. "
        "Ensure the author gets the support they deserve by reading it there.",
        "Julius looked at me excitedly.",
        "Author’s Note: [Stoneheart Avatar] was finally finished.",
    ]
    # One big paragraph block (RR-style), not double-newline-separated notice.
    raw = "Chapter 176 - Julius Petrae\n\n" + "\n".join(body_lines)
    cleaned, n = strip_platform_notices(raw)
    assert n >= 1
    assert "originates from a different website" not in cleaned
    assert "My heartbeat increased" in cleaned
    assert "Julius looked at me" in cleaned
    assert "Author’s Note" in cleaned
    assert len(cleaned) > 100


def test_strip_vi_unauthorized_notice():
    raw = (
        "Tôi đứng lặng lại.\n\n"
        "Nội dung này đã bị sử dụng trái phép từ Royal Road; nếu phát hiện truyện này ở nơi khác, vui lòng báo cáo.\n\n"
        "Cảm xúc đó... tôi biết rõ."
    )
    cleaned, n = strip_platform_notices(raw)
    assert n >= 1
    assert "trái phép" not in cleaned.lower()
    assert "Tôi đứng lặng lại" in cleaned
    assert "Cảm xúc đó" in cleaned


def test_strip_amazon_vi_line():
    line = "Sử dụng trái phép: truyện này đang được đăng trên Amazon mà không có sự cho phép của tác giả. Báo cáo nếu phát hiện."
    assert is_platform_notice_line(line)
    cleaned, n = strip_platform_notices(f"Trước.\n\n{line}\n\nSau.")
    assert n >= 1
    assert "Amazon" not in cleaned
    assert "Trước" in cleaned and "Sau" in cleaned


def test_strip_short_vi_lay_di_watermark():
    """Soldier ch143 leak: no 'của tác giả' / Amazon tokens."""
    line = "Nội dung này được lấy đi mà không có sự cho phép. Báo cáo nếu phát hiện."
    assert is_platform_notice_line(line)
    cleaned, n = strip_platform_notices(f"Trước.\n\n{line}\n\nSau.")
    assert n >= 1
    assert "lấy đi" not in cleaned
    assert "Trước" in cleaned and "Sau" in cleaned


def test_strip_vi_bai_viet_elsewhere_watermark():
    """Soldier ch111/150/156: model paraphrase without RR/Amazon tokens."""
    line = (
        "Bài viết này cũng được đăng ở nơi khác bởi tác giả. "
        "Hãy giúp họ bằng cách đọc phiên bản chính thống."
    )
    assert is_platform_notice_line(line)
    cleaned, n = strip_platform_notices(f"Trước.\n\n{line}\n\nSau.")
    assert n >= 1
    assert "phiên bản chính thống" not in cleaned
    assert "Trước" in cleaned and "Sau" in cleaned


def test_strip_vi_author_note_wrapper_watermark():
    """Soldier ch193: prefixed lưu ý + curly quotes around chính thống CTA."""
    line = (
        "Đây là một lưu ý từ tác giả: "
        "“Hãy giúp họ bằng cách đọc phiên bản chính thống.”"
    )
    assert is_platform_notice_line(line)
    cleaned, n = strip_platform_notices(f"Trước.\n\n{line}\n\nSau.")
    assert n >= 1
    assert "phiên bản chính thống" not in cleaned
    assert "Trước" in cleaned and "Sau" in cleaned


def test_strip_soldier_polished_amazon_rr_leaks():
    samples = [
        "Truyện đã bị lấy trộm trái phép; nếu bạn tìm thấy nó trên Amazon, vui lòng báo cáo vi phạm.",
        "Hãy ủng hộ những tác giả yêu thích của bạn. Đọc tiểu thuyết này trên Royal Road.",
        "Đoạn văn này được trích từ Royal Road. Hãy giúp tác giả bằng cách đọc phiên bản gốc tại đó.",
        "Bản truyện này được đăng trái phép; nếu mày thấy nó trên Amazon, hãy báo ngay.",
        "Nếu bạn thấy truyện này trên Amazon, hãy biết rằng nó đã bị trộm. Báo cáo hành vi vi phạm.",
        "Truyện này được đăng tải mà không có sự cho phép; nếu bạn thấy nó trên Amazon, hãy báo cáo sự việc.",
        "Sử dụng nội dung chưa được phép: nếu bạn phát hiện đoạn văn này trên Amazon, hãy báo cáo hành vi vi phạm.",
        "Một trường hợp trộm cắp: câu chuyện này không thuộc về Amazon; nếu bạn phát hiện ra, vui lòng báo cáo hành vi vi phạm.",
        "Một trường hợp trộm cắp văn học: câu chuyện này không thuộc về Amazon; nếu bạn thấy nó, hãy báo cáo vi phạm.",
        "Câu chuyện này đã bị lạm dụng; nếu bạn phát hiện bất kỳ trường hợp nào liên quan, vui lòng báo cáo trên Amazon.",
        "Chuyện này không nên xuất hiện trên Amazon, nếu ai đó nhìn thấy thì phải báo ngay.",
    ]
    for line in samples:
        assert is_platform_notice_line(line), line
        cleaned, n = strip_platform_notices(f"Trước.\n\n{line}\n\nSau.")
        assert n >= 1, line
        assert "Amazon" not in cleaned and "Royal Road" not in cleaned
        assert "Trước" in cleaned and "Sau" in cleaned


def test_strip_vi_stolen_copy_and_like_story_watermarks():
    a = "Bạn có thể đang đọc một bản sao bị đánh cắp. Vui lòng truy cập Royal Road để xem phiên bản chính thống."
    b = "Thích truyện này? Hãy tìm phiên bản chính thống trên nền tảng yêu thích của tác giả và ủng hộ công việc của họ!"
    assert is_platform_notice_line(a)
    assert is_platform_notice_line(b)
    cleaned, n = strip_platform_notices(f"A.\n\n{a}\n\nB.\n\n{b}\n\nC.")
    assert n >= 2
    assert "đánh cắp" not in cleaned
    assert "Thích truyện" not in cleaned
    assert "A." in cleaned and "C." in cleaned


def test_keep_normal_royal_road_mention_in_dialogue_context():
    # Short narrative mention without notice phrasing should stay
    raw = "Anh ấy nói: \"Mình đọc trên diễn đàn.\"\n\nTôi gật đầu."
    cleaned, n = strip_platform_notices(raw)
    assert n == 0
    assert cleaned.strip() == raw.strip() or "gật đầu" in cleaned


def test_is_platform_notice_issue_for_final_qa():
    assert is_platform_notice_issue(
        "gross_error Unauthorized content notice ('Nội dung này đã bị sử dụng trái phép từ Royal Road"
    )
    assert is_platform_notice_issue(
        "anti-scrape watermark from Royal Road"
    )
    assert not is_platform_notice_issue("wrong character identity: Ed vs Edward")
    assert not is_platform_notice_issue(
        "major mistranslation: nhân vật thực hiện giao dịch trái phép nhưng bản dịch bỏ mất tình tiết"
    )
    # Codex: bare plot theft must NOT demote Final-QA.
    assert not is_platform_notice_issue(
        "gross_error Bản dịch bỏ mất trường hợp trộm cắp trong kho quân nhu. Khôi phục tình tiết này."
    )
    assert is_platform_notice_issue(
        "trường hợp trộm cắp: câu chuyện này không thuộc về Amazon; báo cáo vi phạm"
    )


def test_strip_keeps_neighbor_story_on_same_line():
    """Codex: notice span only — do not delete flanking narrative."""
    raw = (
        "I drew my sword. This story originates from Royal Road. The enemy charged."
    )
    cleaned, n = strip_platform_notices(raw)
    assert n >= 1
    assert "I drew my sword" in cleaned
    assert "The enemy charged" in cleaned
    assert "Royal Road" not in cleaned


def test_strip_keeps_trailing_story_after_notice_first():
    """Codex: notice-first line must not wipe narrative suffix."""
    en = (
        "This story originates from Royal Road. "
        "Ensure the author gets the support they deserve. "
        "The enemy charged."
    )
    cleaned, n = strip_platform_notices(en)
    assert n >= 1
    assert "The enemy charged" in cleaned
    assert "Royal Road" not in cleaned
    assert "Ensure the author" not in cleaned
    cleaned2, n2 = strip_platform_notices(cleaned)
    assert n2 == 0
    assert cleaned2 == cleaned

    vi = (
        "Nội dung này đã bị sử dụng trái phép từ Royal Road. "
        "Tôi rút kiếm và lao vào trận chiến."
    )
    cleaned_vi, n_vi = strip_platform_notices(vi)
    assert n_vi >= 1
    assert "rút kiếm" in cleaned_vi
    assert "Royal Road" not in cleaned_vi


def test_notice_issue_requires_platform_for_unlawful_collection():
    assert not is_platform_notice_issue(
        "gross_error Bản dịch bỏ mất việc thu thập trái phép thông tin quân sự "
        "của kẻ phản bội. Khôi phục tình tiết này."
    )
    assert not is_platform_notice_issue(
        "gross_error Bản dịch bỏ việc thu thập trái phép thông tin rồi gửi báo cáo "
        "cho quân địch."
    )
    assert is_platform_notice_issue(
        "thu thập trái phép mà không có sự cho phép trên Amazon"
    )


def test_strip_does_not_delete_abuse_dialogue_without_amazon():
    line = 'Hắn nói: "Câu chuyện này đã bị lạm dụng để vu oan cho tôi."'
    assert not is_platform_notice_line(line)
    cleaned, n = strip_platform_notices(f"Trước.\n\n{line}\n\nSau.")
    assert n == 0
    assert "lạm dụng" in cleaned


def test_strip_does_not_delete_chinh_thong_will_plot():
    line = "Tôi muốn xem phiên bản chính thống của bản di chúc trước khi ký."
    assert not is_platform_notice_line(line)
    cleaned, n = strip_platform_notices(line)
    assert n == 0
    assert "phiên bản chính thống" in cleaned


def test_strip_idempotent_on_clean_text():
    raw = "Tôi bước tiếp.\n\nCổng thành mở."
    a, n1 = strip_platform_notices(raw)
    b, n2 = strip_platform_notices(a)
    assert n1 == 0 and n2 == 0
    assert a == b


def test_strip_keeps_legitimate_dialogue_and_amazon_plot():
    dialogue = 'Hắn quát: "Báo cáo nếu phát hiện kẻ phản bội!"\n\nTôi im lặng.'
    cleaned, n = strip_platform_notices(dialogue)
    assert n == 0
    assert "Báo cáo nếu phát hiện kẻ phản bội" in cleaned

    plot = (
        "The artifact was not posted on Amazon; it was hidden in her vault.\n\n"
        "She smiled."
    )
    cleaned2, n2 = strip_platform_notices(plot)
    assert n2 == 0
    assert "Amazon" in cleaned2


def test_strip_model_translated_royal_road_publish_notice():
    """Soldier ch5 leak: VI paraphrase of RR watermark must strip pre-save."""
    line = (
        "Cuốn sách này ban đầu được xuất bản trên Royal Road. "
        "Hãy ghé qua đó để trải nghiệm thực sự."
    )
    assert is_platform_notice_line(line)
    cleaned, n = strip_platform_notices(f"Tôi đứng dậy.\n\n{line}\n\nCổng thành mở.")
    assert n >= 1
    assert "Royal Road" not in cleaned
    assert "Tôi đứng dậy" in cleaned
    assert "Cổng thành" in cleaned


def test_strip_vi_unlawful_amazon_paraphrases():
    """Soldier ch6/7/11/30: model-translated Amazon watermarks without 'Royal Road'."""
    samples = [
        "Bản truyện này được thu thập trái phép mà không có sự cho phép của tác giả. Báo cáo bất kỳ lần xuất hiện nào trên Amazon.",
        "Tác giả đã bị trích dẫn sai; hãy báo cáo bất kỳ trường hợp nào của câu chuyện này trên Amazon.",
        "Xin vui lòng báo lại vì nó được lấy đi mà không có sự cho phép của tác giả.",
        "Xin lưu ý rằng nó được đăng tải mà không có sự cho phép của tác giả. Xin báo cáo điều này.",
    ]
    for line in samples:
        assert is_platform_notice_line(line), line
        cleaned, n = strip_platform_notices(f"Trước.\n\n{line}\n\nSau.")
        assert n >= 1, line
        assert "Amazon" not in cleaned
        assert "trái phép" not in cleaned.lower() or "Sau" in cleaned
        assert "Trước" in cleaned and "Sau" in cleaned
