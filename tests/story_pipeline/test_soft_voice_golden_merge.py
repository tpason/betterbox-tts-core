"""Post-polish deterministic layer must include golden surfaces (hồi phục→hồi quy)."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "story_pipeline"))

from soft_voice import (  # noqa: E402
    apply_post_polish_deterministic_fixes,
    load_soft_voice_pack,
    soft_voice_quality_issues,
)


def setup_function() -> None:
    load_soft_voice_pack.cache_clear()


def test_post_polish_fixes_hoi_phuc() -> None:
    text = "Anh ta hồi phục về quá khứ. Manager Kim đứng dậy."
    fixed, corr = apply_post_polish_deterministic_fixes(text, genre="korean_cultivation")
    assert "hồi phục" not in fixed.lower()
    assert "hồi quy" in fixed.lower()
    assert "Manager" not in fixed
    assert "Quản lý" in fixed or "quản lý" in fixed.lower()
    assert corr


def test_soft_voice_blocks_hoi_phuc() -> None:
    issues = soft_voice_quality_issues("Ngày đầu của người hồi phục.", genre="korean_cultivation")
    assert any("hồi phục" in i for i in issues)


def test_tien_hiep_keeps_hoi_phuc_and_trong_sinh() -> None:
    text = "Hắn trọng sinh rồi hồi phục linh lực."
    fixed, corr = apply_post_polish_deterministic_fixes(text, genre="tien_hiep")
    assert "trọng sinh" in fixed.lower()
    assert "hồi phục" in fixed.lower()
    assert "hồi quy" not in fixed.lower()
    assert "golden_auto_fixes" not in corr
    issues = soft_voice_quality_issues(text, genre="tien_hiep")
    assert not any("hồi phục" in i or "trọng sinh" in i for i in issues)


def test_huyen_huyen_keeps_trong_sinh() -> None:
    text = "Sau trọng sinh, hắn bắt đầu tu luyện."
    fixed, _ = apply_post_polish_deterministic_fixes(text, genre="huyen_huyen")
    assert "trọng sinh" in fixed.lower()
    issues = soft_voice_quality_issues(text, genre="huyen_huyen")
    assert not any("trọng sinh" in i for i in issues)


def test_bare_chief_is_fixed_not_only_detected() -> None:
    text = "Chief looked at Oh. Section Chief stayed quiet. Chief Oh nodded."
    fixed, corr = apply_post_polish_deterministic_fixes(text, genre="korean_cultivation")
    assert "Chief" not in fixed  # bare + compounds replaced
    assert "Trưởng phòng" in fixed or "trưởng phòng" in fixed.lower()
    assert "Giám đốc Oh" in fixed or "giám đốc oh" in fixed.lower()
    issues = soft_voice_quality_issues(fixed, genre="korean_cultivation")
    assert not any("en_title_leak" in i for i in issues)


def test_tien_hiep_prompt_omits_regressor_hoi_quy() -> None:
    from soft_voice import soft_prompt_rules_block

    load_soft_voice_pack.cache_clear()
    block = soft_prompt_rules_block("tien_hiep")
    assert "hồi quy" not in block.lower()
    assert "hồi phục" not in block.lower()
    assert "trọng sinh" not in block.lower()
    # Soft-voice contract marker (v47+ wording); not the old "Giọng mềm" short label
    assert "mềm" in block.lower() and ("Soft-voice" in block or "Giọng" in block)

    # Mirror novel polisher injection path without importing package-relative module.
    note = f"cổ phong trang nghiêm. {block}"
    assert "hồi quy" not in note.lower()
    assert "KHÔNG hồi phục" not in note
    assert "KHÔNG trọng sinh" not in note


def test_korean_prompt_includes_regressor_hoi_quy() -> None:
    from soft_voice import soft_prompt_rules_block

    load_soft_voice_pack.cache_clear()
    block = soft_prompt_rules_block("korean_cultivation")
    assert "hồi quy" in block.lower()
    assert "hồi phục" in block.lower()
