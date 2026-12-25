"""Terminology-safe policy must suppress only the ordinary hồi phục retry."""
import check_translation_quality as quality


def _issues(monkeypatch, flag):
    if flag:
        monkeypatch.setenv("POLISH_SAFE_TERMINOLOGY_MOP", "1")
    else:
        monkeypatch.delenv("POLISH_SAFE_TERMINOLOGY_MOP", raising=False)
    monkeypatch.setattr(
        quality, "soft_voice_quality_issues",
        lambda text, genre="": ["stiff_calque:hồi phục", "stiff_calque:other"])
    text = ("Đây là một đoạn tiếng Việt dài để kiểm tra chất lượng và giữ nguyên "
            "ngữ cảnh hồi phục thông thường trong toàn bộ câu văn.") * 3
    return quality.check_polished_quality(text, genre="korean_cultivation")


def test_safe_terminology_off_keeps_historical_stiff_calque(monkeypatch):
    issues = _issues(monkeypatch, False)
    assert "stiff_calque:hồi phục" in issues
    assert "stiff_calque:other" in issues


def test_safe_terminology_on_suppresses_only_hồi_phục(monkeypatch):
    issues = _issues(monkeypatch, True)
    assert "stiff_calque:hồi phục" not in issues
    assert "stiff_calque:other" in issues
