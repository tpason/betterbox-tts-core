"""Story-scoped soft_voice mop must not rewrite other stories (Codex)."""
from __future__ import annotations

from soft_voice import apply_soft_surface_fixes, load_soft_voice_pack

SOLDIER = "0f3e3695-cb82-4e51-bc60-9d766c206f4e"


def setup_function() -> None:
    load_soft_voice_pack.cache_clear()


def test_soldier_mop_skips_other_story_school_context():
    text = "Cô bé nói: Không có lớp học. Ngày mai mới khai giảng."
    out, corr = apply_soft_surface_fixes(text, genre="xuyen_khong", story_id="aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee")
    assert "Không có lớp học" in out
    assert "Không có Class" not in out
    assert "Không có lớp học" not in corr


def test_soldier_mop_applies_for_soldier_story_id():
    text = "Không có lớp học. Thiếu tá Cole nhíu mày. lim dim đi khỏi đống rác."
    out, corr = apply_soft_surface_fixes(text, genre="xuyen_khong", story_id=SOLDIER)
    assert "Không có Class" in out
    assert "Trung sĩ Cole" in out
    assert "khập khiễng đi" in out
    assert corr


def test_soldier_mop_skipped_without_story_id():
    text = "Không có lớp học."
    out, corr = apply_soft_surface_fixes(text, genre="xuyen_khong", story_id="")
    assert out == text
    assert not corr
