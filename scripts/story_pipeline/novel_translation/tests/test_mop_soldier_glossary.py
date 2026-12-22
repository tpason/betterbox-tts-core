"""Regression tests for Soldier glossary mop (Codex source-gating)."""
from __future__ import annotations

from mop_soldier_glossary import mop_text


def test_does_not_demote_major_when_sergeant_and_major():
    raw = "A sergeant and a major entered the tent."
    pol = "Một trung sĩ và thiếu tá bước vào lều."
    out, corr = mop_text(raw, pol)
    assert out == pol
    assert corr == []


def test_does_not_rewrite_addr_when_major_present():
    raw = "The major spoke first. The lieutenant waited."
    pol = 'C─Thiếu tá, báo cáo.'
    out, _ = mop_text(raw, pol)
    assert "Thiếu tá" in out or "thiếu tá" in out


def test_sgt_and_lt_when_no_major():
    raw = "the sergeant and the lieutenant would have all the reason"
    pol = "trung sĩ và thiếu tá sẽ có đủ lý do"
    out, corr = mop_text(raw, pol)
    assert "thiếu úy" in out
    assert any(c.startswith("sgt_and_lt") for c in corr)


def test_author_edit_requires_en_signal():
    raw = "Edward sharpened his blade carefully."
    pol = "Tôi đã chỉnh sửa thanh kiếm hôm qua.\n\nAnh ấy tiếp tục đi."
    out, corr = mop_text(raw, pol)
    assert "Tôi đã chỉnh sửa" in out
    assert corr == []


def test_author_edit_strips_when_en_matches():
    raw = (
        "I made a small change in the last chapter added a short scene. "
        "Here's the edited paragraph:\nWe all dispersed."
    )
    pol = (
        "Chương 49\n\n"
        "Tôi đã chỉnh sửa một chút ở chương trước, thêm cảnh.\n"
        "Đây là đoạn đã chỉnh sửa:\n\n"
        "Tất cả chúng tôi đều tan ra."
    )
    out, corr = mop_text(raw, pol)
    assert "Tôi đã chỉnh sửa" not in out
    assert "Tất cả chúng tôi" in out
    assert any(c.startswith("author_edit_note") for c in corr)


def test_yes_sir_to_ngai_for_lieutenant():
    raw = '"Yes, sir!" I said to the lieutenant.'
    pol = "Vâng, thưa trung sĩ! Tôi đáp."
    out, corr = mop_text(raw, pol)
    assert "thưa ngài" in out
    assert any(c.startswith("yes_sir_lt") for c in corr)


def test_trung_ta_cicero_to_thieu_uy():
    raw = "When I turned back, Lieutenant Cicero looked mildly amused."
    pol = "Khi tôi quay lại, Trung tá Cicero trông có vẻ hơi hứng thú."
    out, corr = mop_text(raw, pol)
    assert "Thiếu úy Cicero" in out
    assert any(c.startswith("trung_ta_cicero_lt") for c in corr)


def test_captain_stepped_out_context():
    raw = 'Then the Captain stepped out onto the balcony.\n"Men," the Captain said.'
    pol = 'Sau đó, Trung tá bước ra từ ban công.\n"Các anh," Trung tá nói, giọng anh vang vọng.'
    out, corr = mop_text(raw, pol)
    assert "Đại úy bước ra" in out
    assert '"Các anh," Đại úy nói' in out


def test_thuong_si_peter_to_trung_si():
    raw = "Sergeant Peter, you will join them."
    pol = "Thượng sĩ Peter, mày sẽ tham gia cùng họ."
    out, corr = mop_text(raw, pol)
    assert "Trung sĩ Peter" in out
    assert any(c.startswith("thuong_si_peter_sgt") for c in corr)


def test_thuong_si_not_when_master_sergeant():
    raw = "The master sergeant named Peter shouted."
    pol = "Thượng sĩ Peter hét lên."
    out, corr = mop_text(raw, pol)
    assert "Thượng sĩ Peter" in out
    assert not any(c.startswith("thuong_si_peter") for c in corr)


def test_mixed_captain_lt_no_bare_trung_ta_wipe():
    raw = (
        "The captain ordered a halt. Later the lieutenant disagreed."
    )
    pol = "Đại úy ra lệnh. Thiếu úy phản đối. Một Trung tá khác đứng im ở xa."
    out, corr = mop_text(raw, pol)
    assert "Trung tá khác" in out
    assert not any("bare_trung_ta" in c for c in corr)


def test_named_captain_mops_without_dominance_wipe():
    """Mixed Capt+Lt: named Petrae mops; bare minority Trung tá left (Codex)."""
    raw = (
        "The Captain called me. Captain Petrae nodded. "
        "The Captain spoke again. Later one Lieutenant waited."
    )
    pol = "Trung tá gọi tôi. Trung tá Petrae gật đầu. Trung tá nói tiếp. Thiếu úy chờ."
    out, corr = mop_text(raw, pol)
    assert "Đại úy Petrae" in out
    assert "Trung tá gọi tôi" in out  # bare left — no dominance wipe
    assert any(c.startswith("trung_ta_petrae_cpt") for c in corr)
    assert not any("bare_trung_ta" in c for c in corr)


def test_dominance_does_not_relabel_minority_lieutenant():
    """Codex repro: Capt-majority must not turn Lt order into Đại úy."""
    raw = (
        "The Captain spoke. The Captain waited. Then the Lieutenant ordered a retreat."
    )
    pol = "Đại úy nói. Đại úy đợi. Sau đó Trung tá ra lệnh rút lui."
    out, corr = mop_text(raw, pol)
    assert "Trung tá ra lệnh" in out
    assert not any("bare_trung_ta" in c for c in corr)


def test_gap_and_nhin_require_en_phrase_not_capt_flag_alone():
    """Codex: Capt elsewhere must not rewrite Lt look/meet."""
    raw = (
        "The Captain waited outside. I looked at the Lieutenant. I met the Lieutenant."
    )
    pol = (
        "Đại úy chờ ngoài. tôi nhìn về phía Trung tá. tao vẫn còn phải gặp Trung tá."
    )
    out, corr = mop_text(raw, pol)
    assert "nhìn về phía Trung tá" in out
    assert "gặp Trung tá" in out
    assert not any(c.startswith("gap_trung_ta") or c.startswith("nhin_ve") for c in corr)


def test_quan_vuong_requires_royal_army_en():
    raw = "The king entered the hall."
    pol = "Quân vương bước vào đại sảnh."
    out, corr = mop_text(raw, pol)
    assert "Quân vương" in out
    assert corr == []


def test_quan_vuong_mops_when_royal_army_en():
    raw = "The Royal Army advanced."
    pol = "Quân vương tiến lên."
    out, corr = mop_text(raw, pol)
    assert "quân đội hoàng gia" in out.lower()
    assert any(c.startswith("quan_vuong") for c in corr)


def test_quan_vuong_skips_when_king_also_present():
    raw = "The Royal Army waited outside. The king entered the hall."
    pol = "Quân đội hoàng gia chờ bên ngoài. Quân vương bước vào đại sảnh."
    out, corr = mop_text(raw, pol)
    assert "Quân vương bước vào" in out
    assert not any(c.startswith("quan_vuong") for c in corr)


def test_gap_skips_when_meet_lieutenant_also_present():
    raw = (
        "I met the Captain. Later I met the Lieutenant. "
        "I looked at the Captain, then looked at the Lieutenant."
    )
    pol = (
        "Tôi gặp Đại úy. Sau đó tôi gặp Trung tá. "
        "Tôi nhìn về phía Đại úy, rồi nhìn về phía Trung tá."
    )
    out, corr = mop_text(raw, pol)
    assert "gặp Trung tá" in out
    assert "nhìn về phía Trung tá" in out
    assert not any(
        c.startswith("gap_trung_ta") or c.startswith("nhin_ve_phia") for c in corr
    )


def test_thieu_nien_anh_hung_not_unconditional_safe():
    raw = "The youth stood firm."
    pol = "Thiếu niên anh hùng đứng vững."
    out, _ = mop_text(raw, pol)
    assert "Thiếu niên anh hùng" in out


def test_yes_sir_cpt_does_not_override_correct_lt_address():
    raw = 'The Captain waited. "Yes, sir!" I told the lieutenant.'
    pol = '"Vâng, thưa thiếu úy!" Tôi đáp.'
    out, corr = mop_text(raw, pol)
    assert "thưa thiếu úy" in out.lower()
    assert not any("yes_sir_cpt" in c for c in corr)


def test_trung_ta_tellus_named_with_lt_present():
    raw = "When Captain Tellus walked in, the lieutenant waited."
    pol = "Khi Trung tá Tellus bước vào, thiếu úy chờ."
    out, corr = mop_text(raw, pol)
    assert "Đại úy Tellus" in out
    assert any(c.startswith("trung_ta_tellus_cpt") for c in corr)


def test_trung_uy_to_thieu_uy_when_lieutenant():
    raw = "The lieutenant asked me a question."
    pol = 'Nghe trung úy hỏi, tôi đáp. "Vâng, thưa trung úy."'
    out, corr = mop_text(raw, pol)
    assert "trung úy" not in out.lower()
    assert "thiếu úy" in out.lower()
    assert any("trung_uy_to_thieu_uy" in c for c in corr)


def test_yes_sir_captain_not_thieu_uy():
    raw = '"Yes, sir!" I saluted the Captain.'
    pol = '"Vâng, thưa thiếu úy! " Tôi cúi đầu.'
    out, corr = mop_text(raw, pol)
    assert "thưa đại úy" in out.lower()
    assert any("yes_sir_cpt" in c for c in corr)


def test_mop_strips_platform_notice_line():
    raw = "I walked onward."
    pol = (
        "Tôi bước tiếp.\n\n"
        "Truyện đã bị lấy trộm trái phép; nếu bạn tìm thấy nó trên Amazon, vui lòng báo cáo vi phạm.\n\n"
        "Cổng thành mở."
    )
    out, corr = mop_text(raw, pol)
    assert "Amazon" not in out
    assert "Tôi bước tiếp" in out and "Cổng thành" in out
    assert any("platform_notice" in c for c in corr)


def test_trung_ta_torquatus_to_thieu_uy():
    raw = "Senior Lieutenant Torquatus looked at us."
    pol = "Trung tá Torquatus nhìn chúng tôi."
    out, corr = mop_text(raw, pol)
    assert "Thiếu úy Torquatus" in out
    assert any("trung_ta_torquatus_lt" in c for c in corr)


def test_major_attack_does_not_block_named_captain_mop():
    raw = (
        "It was followed by a major attack. Then the Captain called me. "
        "Captain Petrae nodded. The Captain spoke. One lieutenant waited."
    )
    pol = "Trung tá gọi tôi. Trung tá Petrae gật. Trung tá nói."
    out, corr = mop_text(raw, pol)
    assert "Đại úy Petrae" in out or "đại úy Petrae" in out.lower()
    assert any(c.startswith("trung_ta_petrae") for c in corr)


def test_major_events_does_not_block_captain_mop():
    raw = "The next few days passed without any major events. Then the Captain announced the tide."
    pol = "là khi Trung tá thông báo về đại thủy triều"
    out, corr = mop_text(raw, pol)
    assert "Đại úy thông báo" in out
    assert any(c.startswith("cpt_announced_tide") for c in corr)


def test_major_concerns_does_not_block_named_captain_mop():
    """ch189 FP: 'major concerns' must not set flags.major via re.I + [A-Z]."""
    raw = (
        "The Captain kept going. But we have several major concerns. "
        "Captain Tellus entered. The Captain spoke. One lieutenant waited."
    )
    pol = "Trung tá Tellus bước vào. Trung tá nói. Thiếu úy chờ."
    out, corr = mop_text(raw, pol)
    assert "Đại úy Tellus" in out
    assert "Trung tá nói" in out  # bare left in mixed Capt+Lt
    assert any(c.startswith("trung_ta_tellus_cpt") for c in corr)


def test_trung_ta_fenward_to_trung_si():
    raw = "I respect Sergeant Fenward, but I will not yield."
    pol = "Tao tôn trọng trung tá Fenward, nhưng tao sẽ không để."
    out, corr = mop_text(raw, pol)
    assert "trung sĩ Fenward" in out.lower() or "Trung sĩ Fenward" in out


def test_cpt_stepped_out_not_when_lieutenant_competes():
    raw = (
        "The Captain stayed behind. Then the Lieutenant stepped out onto the balcony."
    )
    pol = "Đại úy ở lại. Sau đó, Trung tá bước ra ban công."
    out, corr = mop_text(raw, pol)
    assert "Trung tá bước ra" in out
    assert not any(c.startswith("cpt_stepped_out") for c in corr)


def test_ch146_thieu_ta_ceciro_to_thieu_uy_when_lieutenant_en():
    """FINAL_QA fail loop: Lieutenant Ceciro mistranslated as Thiếu tá."""
    raw = (
        "I did not talk to Lieutenant Ceciro about whether it is possible. "
        "A few sergeants contacted me, but no lieutenant. The captain stayed away."
    )
    pol = (
        "Tôi không nói chuyện với Thiếu tá Ceciro về việc đưa anh vào đội. "
        "Không thiếu tá nào cả."
    )
    out, corr = mop_text(raw, pol)
    assert "thiếu tá" not in out.lower()
    assert "thiếu úy" in out.lower()
    assert any(c.startswith("bare_lt") for c in corr)


def test_gap_trung_ta_captain_only():
    """gặp Trung tá mop only when no Lieutenant in EN (Codex referent-safe)."""
    raw = "we still have to see the Captain. Edward, I'll be watching you."
    pol = "tao vẫn còn phải gặp Trung tá. Nghe chưa, Edward?"
    out, corr = mop_text(raw, pol)
    assert "gặp Đại úy" in out
    assert any(c.startswith("gap_trung_ta_cpt") for c in corr)


def test_gap_skipped_when_lieutenant_present():
    raw = "I met the Captain. Later I met Lieutenant Crispus."
    pol = "Tôi gặp Đại úy. Sau đó tôi gặp Trung tá Crispus."
    out, corr = mop_text(raw, pol)
    assert "Trung tá Crispus" in out
    assert not any(c.startswith("gap_trung_ta") for c in corr)


def test_mixed_capt_lt_leaves_bare_trung_ta():
    """Capt+Lt mixed: no bare wipe (Codex); phrase/named rules still apply elsewhere."""
    raw = (
        "approval from the captain and lieutenant. Did the captain suspect something? "
        "One lieutenant watched."
    )
    pol = (
        "phê duyệt từ trung tá và thiếu úy. Trung tá nghi ngờ điều gì?"
    )
    out, corr = mop_text(raw, pol)
    assert "trung tá" in out.lower()
    assert not any("bare_trung_ta" in c for c in corr)


def test_exclusive_captain_wipes_bare_trung_ta():
    raw = "The captain suspected something. The captain nodded."
    pol = "Trung tá nghi ngờ điều gì? trung tá đã gật đầu."
    out, corr = mop_text(raw, pol)
    assert "trung tá" not in out.lower()
    assert "đại úy" in out.lower()
    assert any("bare_trung_ta_cpt" in c for c in corr)


def test_exclusive_lieutenant_wipes_bare_trung_ta():
    raw = "veteran lieutenants who took part. every lieutenant treating him."
    pol = "một vài trung tá già. mỗi trung tá đều coi anh như hiệp sĩ."
    out, corr = mop_text(raw, pol)
    assert "trung tá" not in out.lower()
    assert "thiếu úy" in out.lower()
    assert any("bare_trung_ta_lt" in c for c in corr)


def test_trung_ta_cung_thieu_uy_to_dai_uy():
    raw = "explaining the process to the Captain and Lieutenant Crispus."
    pol = "giải thích cho Trung tá cùng Thiếu úy Crispus."
    out, corr = mop_text(raw, pol)
    assert "Đại úy cùng Thiếu úy Crispus" in out
    assert any(c.startswith("trung_ta_cung_thieu_uy_cpt") for c in corr)


def test_nhin_ve_phia_trung_ta_to_dai_uy():
    raw = "I looked at the Captain and continued. Several soldiers waited."
    pol = 'tôi nhìn về phía Trung tá và tiếp tục: "Tôi hy vọng"'
    out, corr = mop_text(raw, pol)
    assert "nhìn về phía Đại úy" in out
    assert any(c.startswith("nhin_ve_phia_trung_ta_cpt") for c in corr)
