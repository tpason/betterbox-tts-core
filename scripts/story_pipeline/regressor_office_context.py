#!/usr/bin/env python3
"""Seed Regressor ch1 office-scene context — pronoun + term drift blockers from pilot logs."""
from __future__ import annotations

from pathlib import Path
from typing import Any

STORY_ID = "1a1af87a-e85e-476f-87b7-1aeac2dadb1d"

# High-priority prompt rules (office pronoun matrix from repeated chunk_qa failures).
OFFICE_PROMPT_RULES: list[str] = [
    "Cảnh văn phòng Hàn (pre-transmigration): Giám đốc Kim / Trưởng lão Kim — tự xưng tôi.",
    "Trưởng phòng Jeon Myeong-hoon gọi Phó giám đốc Seo Eun-hyun: tôi/anh hoặc anh ấy (ngôi thứ ba); KHÔNG bạn, KHÔNG Tiểu thư/cô cho nam.",
    "Chủ tịch Oh Huyền Sắc (Oh Hyun-seok) gọi Jeon: tôi/anh hoặc ngài/anh — phải có anh khi PRONOUN_RESOLUTION yêu cầu.",
    "Phó giám đốc Seo Eun-hyun nói với nhiều sếp nam: tôi/các anh.",
    "Đồng nghiệp nói chung (unnamed colleagues): tự xưng chúng tôi khi đại diện nhóm.",
    "Xin lỗi / nói chuyện bình thường ở công sở: tôi — KHÔNG tao. mày chỉ khi hét chửi thô tục thật sự.",
    "Post-transmigration: Kim Young-hoon (Hyung-nim) ↔ Seo: cậu/anh/em/tôi/ta — KHÔNG mặc định mày/tao.",
    "Tuân thủ PRONOUN_RESOLUTION JSON: you_pronoun_vi/self_pronoun_vi trong bản dịch phải khớp resolver.",
]

# Term drift seen in FINAL_QUALITY warnings (ch1 pilot).
TERM_REPLACEMENTS: dict[str, str] = {
    "Thế Giới Võ Thuật": "Võ Lâm",
    "thảo dược tinh thần": "Linh Thảo",
    "Thảo Dược Tinh Thần": "Linh Thảo",
    "Hạ Cánh": "Triệu Hồi",
    "Trọng Sinh": "Hồi Quy",
    "trọng sinh": "hồi quy",
    "hồi phục": "hồi quy",
    "Hồi Phục": "Hồi Quy",
    "khôi phục": "hồi quy",
    "Khôi Phục": "Hồi Quy",
    "Phục Hồi": "Hồi Quy",
    "phục hồi": "hồi quy",
    "quay lại": "hồi quy",
    "Quay lại": "Hồi Quy",
    "Quay Lại": "Hồi Quy",
    "Đời Trước": "Kiếp Trước",
    "Phương Pháp Tu Luyện": "Công Pháp",
    "Gốc Rễ Tinh Thần": "Linh Căn",
    "Con Đường Thăng Tiên": "Đăng Tiên Chi Lộ",
    "Thế Kỷ": "Ấn Quyết",
    # Oh Hyun-seok = Giám đốc/Chủ tịch — không đẩy về EN "Manager Oh"
    "Manager Oh": "Giám đốc Oh",
    "Quản lý Oh": "Giám đốc Oh",
    # EN name/title order drift (gap scan)
    "Manager Kim Yeon": "Quản lý Kim Yeon",
    "Kim Yeon Manager": "Quản lý Kim Yeon",
    "Khi Kim Yeon Manager": "Khi Quản lý Kim Yeon",
    "Manager Kim": "Quản lý Kim Yeon",
    "Shengzhi Country": "Quốc Shengzhi",
    "Wuduk Duk Duk": "Vũ Độc Độc Độc",
    "Long Seo Hweol": "Vua Rồng Biển Seo Hweol",
    "Sea Dragon King Seo Hweol": "Vua Rồng Biển Seo Hweol",
}


def seed_regressor_office_learnings(
    *,
    story_id: str = STORY_ID,
    slug: str = "",
    story_memory_dir: str | Path = "",
    chapter_number: int = 1,
) -> dict[str, Any]:
    """Bump catchup rules + replacements so novel prompts get office/term fixes."""
    from quality_catchup import load_catchup, save_catchup

    store = load_catchup(
        story_id=story_id,
        slug=slug,
        story_memory_dir=str(story_memory_dir) if story_memory_dir else "",
    )
    if store.path is None:
        return {"ok": False, "error": "no_catchup_path"}

    rules_added = 0
    for rule in OFFICE_PROMPT_RULES:
        before = len(store.prompt_rules)
        store.bump_rule(rule, "regressor_office_seed", chapter_number)
        if len(store.prompt_rules) > before or any(
            r.get("rule") == rule and int(r.get("hits") or 0) > 1 for r in store.prompt_rules
        ):
            rules_added += 1

    repl_added = 0
    for wrong, correct in TERM_REPLACEMENTS.items():
        if store.replacements.get(wrong) != correct:
            store.add_replacement(wrong, correct)
            repl_added += 1

    saved = save_catchup(store)
    return {
        "ok": saved,
        "path": str(store.path),
        "rules_touched": rules_added,
        "replacements_touched": repl_added,
        "prompt_rules": len(store.prompt_rules),
        "replacements": len(store.replacements),
    }


def office_rules_in_learning_block(ctx: Any) -> bool:
    """True if office seed rules appear in StoryContext learning block."""
    text = ""
    if hasattr(ctx, "learning_prompt_block"):
        text = ctx.learning_prompt_block()
    else:
        text = str(getattr(ctx, "catchup_prompt_block", "") or "")
    return "Jeon Myeong-hoon" in text or "các anh" in text
