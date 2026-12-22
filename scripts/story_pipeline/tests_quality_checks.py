#!/usr/bin/env python3
"""Regression tests cho deterministic quality checks (chạy không cần pytest).

    viterbox/venv/bin/python scripts/story_pipeline/tests_quality_checks.py
"""
from __future__ import annotations

import sys
import tempfile
from argparse import Namespace
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from check_translation_quality import (  # noqa: E402
    _has_repeated_content,
    check_completeness,
    issue_to_repair_hint,
    run_full_quality_check,
    split_blocking_warnings,
)

PASS = 0
FAIL = 0


def check(name: str, condition: bool) -> None:
    global PASS, FAIL
    if condition:
        PASS += 1
        print(f"  ok: {name}")
    else:
        FAIL += 1
        print(f"FAIL: {name}")


VI_PARA = (
    "Anh ta bước đi trên con đường dài dẫn về phía ngôi làng nhỏ nằm ở chân núi, "
    "trong lòng vẫn còn nghĩ về trận chiến vừa rồi và những người đồng đội đã ngã xuống."
)
VI_PARA_NEAR = (
    "Anh ta bước đi trên con đường dài dẫn về phía ngôi làng nhỏ nằm ở chân núi, "
    "trong lòng vẫn còn nghĩ về trận chiến vừa qua và những người đồng đội đã ngã xuống!"
)
VI_OTHER = (
    "Buổi sáng hôm sau, cả đội tập trung ở quảng trường trung tâm để nghe chỉ huy "
    "phổ biến nhiệm vụ mới trước khi lên đường hành quân về phía biên giới phía bắc."
)


def test_repeated_content() -> None:
    print("\n[_has_repeated_content]")
    check("no repeat → False", not _has_repeated_content(f"{VI_PARA}\n\n{VI_OTHER}"))
    check("exact repeat → True", _has_repeated_content(f"{VI_PARA}\n\n{VI_OTHER}\n\n{VI_PARA}"))
    check(
        "exact repeat khác hoa/thường + dấu câu → True",
        _has_repeated_content(f"{VI_PARA}\n\n{VI_OTHER}\n\n{VI_PARA.upper()}"),
    )
    check(
        "near-duplicate (vài từ khác) → True",
        _has_repeated_content(f"{VI_PARA}\n\n{VI_PARA_NEAR}"),
    )
    check(
        "đoạn ngắn đơn (< min_block) không tính",
        not _has_repeated_content("Ngắn.\n\nNgắn."),
    )
    check(
        "hai đoạn khác hẳn nhau → False",
        not _has_repeated_content(f"{VI_PARA}\n\n{VI_OTHER}\n\n{VI_PARA[:80]}{VI_OTHER[80:]}"),
    )
    # Scene stitching: short dialogue run copied later
    scene = '"A đi đâu?"\n\n"Vào trong đi."\n\nTôi giải thích nhanh.\n\n'
    filler = "Họ nhìn nhau một lúc.\n\nKhông khí trở nên nặng nề hơn.\n\n"
    check(
        "scene run short dialogue → True",
        _has_repeated_content(scene + filler + scene + "Phần khác."),
    )


def test_dedupe_polished_scene_runs() -> None:
    from check_translation_quality import dedupe_polished_repeats

    print("\n[dedupe_polished_repeats]")
    scene = '"A đi đâu?"\n\n"Vào trong đi."\n\nTôi giải thích nhanh.'
    filler = "Họ nhìn nhau một lúc."
    text = f"{scene}\n\n{filler}\n\n{scene}\n\nKết thúc."
    out, n = dedupe_polished_repeats(text)
    check("removed > 0", n >= 3)
    check("second scene gone", out.count('"Vào trong đi."') == 1)
    check("gate clear", not _has_repeated_content(out))


def test_completeness() -> None:
    print("\n[check_completeness]")
    src_en = " ".join(["The knight walked down the long road toward the village."] * 40)
    out_full = " ".join(["Hiệp sĩ bước đi trên con đường dài dẫn về ngôi làng."] * 40)
    out_short = " ".join(["Hiệp sĩ bước đi trên con đường dài dẫn về ngôi làng."] * 10)

    check("đủ độ dài → []", check_completeness(out_full, src_en, "en") == [])
    issues = check_completeness(out_short, src_en, "en")
    check("output ~25% source EN → length_ratio_low", any(i.startswith("length_ratio_low") for i in issues))
    check("source < 200 chars → skip", check_completeness("x", "ngắn", "en") == [])

    # Structure drift: 12 đoạn source → 3 đoạn output, total length giữ nguyên
    src_paras = "\n\n".join([f"Paragraph {i}: " + "word " * 30 for i in range(12)])
    out_3paras = "\n\n".join(["Đoạn dịch: " + "chữ " * 120 for _ in range(3)])
    issues = check_completeness(out_3paras, src_paras, "en")
    check(
        "12 đoạn → 3 đoạn → structure_drift:paragraphs",
        any(i.startswith("structure_drift:paragraphs") for i in issues),
    )

    # Dialogue drift: 12 dòng thoại source → 2 output
    src_dlg = "\n".join(['"Line of dialogue here," he said loudly.'] * 12) + "\n" + "word " * 100
    out_dlg = "\n".join(['"Câu thoại còn lại," anh ta nói.'] * 2) + "\n" + "chữ " * 100
    issues = check_completeness(out_dlg, src_dlg, "en")
    check(
        "12 dòng thoại → 2 → structure_drift:dialogue_lines",
        any(i.startswith("structure_drift:dialogue_lines") for i in issues),
    )

    # LitRPG skill/UI tags must not inflate EN dialogue denominator (Omni ch7).
    from scripts.story_pipeline.check_translation_quality import _line_has_dialogue

    check("skill tag [Haste] not dialogue", not _line_has_dialogue("[Haste]"))
    check("skill tag 【Slow】 not dialogue", not _line_has_dialogue("【Slow】"))
    src_litrpg = "\n".join(["[Haste]", "[Slow]", "[Voidstep]"] + ['"Real talk," he said.'] * 12) + "\n" + "word " * 80
    out_litrpg = "\n".join(['"Thật," anh ta nói.'] * 10) + "\n" + "chữ " * 80
    issues = check_completeness(out_litrpg, src_litrpg, "en")
    check(
        "LitRPG tags ignored → no false dialogue_lines drift",
        not any(i.startswith("structure_drift:dialogue_lines") for i in issues),
    )
    nested = "[Proficiency gained. [Mana Sense Lv.13] improved to [Mana Sense Lv.14]]"
    learned = "[Skill [Fatigue Resistance] has been learned.]"
    check("nested system log not dialogue", not _line_has_dialogue(nested))
    check("learned-skill log not dialogue", not _line_has_dialogue(learned))
    check(
        "bracket speech with trailing words still dialogue",
        _line_has_dialogue("[Haste] he shouted across the hall."),
    )


def test_blocking_split_and_hints() -> None:
    print("\n[split_blocking_warnings + repair hints]")
    blocking, warnings = split_blocking_warnings(
        [
            "not_vietnamese",
            "output_too_short",
            "length_ratio_low:0.45<0.75",
            "structure_drift:paragraphs:3/12",
            "wrong_pronoun:5",
        ],
        source_language="en",
    )
    check(
        "not_vietnamese + output_too_short + wrong_pronoun + length_ratio blocking",
        blocking == [
            "not_vietnamese",
            "output_too_short",
            "wrong_pronoun:5",
            "length_ratio_low:0.45<0.75",
        ],
    )
    check(
        "structure_drift:paragraphs warning on EN source",
        warnings == ["structure_drift:paragraphs:3/12"],
    )
    short_blocking, short_warnings = run_full_quality_check("ngắn", genre="western_fantasy")
    check("output_too_short block chapter gate", short_blocking == ["output_too_short"])
    check("output_too_short không còn warning-only", short_warnings == [])
    check(
        "hint output_too_short nhắc output quá ngắn",
        "quá ngắn" in issue_to_repair_hint("output_too_short"),
    )
    check(
        "hint length_ratio_low nhắc dịch đầy đủ",
        "không tóm tắt" in issue_to_repair_hint("length_ratio_low:0.45<0.75"),
    )
    check(
        "hint structure_drift nhắc giữ cấu trúc",
        "cấu trúc" in issue_to_repair_hint("structure_drift:paragraphs:3/12"),
    )


def test_llm_judge_offline() -> None:
    print("\n[llm_quality_judge — offline]")
    from llm_quality_judge import (
        JudgeResult,
        _parse_judge_json,
        _rotating_offsets,
        build_judge_prompt,
    )

    # JSON parsing robustness
    plain = '{"verdicts": [{"issue": "word_for_word", "severity": "major", "evidence": "x", "window": 1}]}'
    check("plain JSON parse", _parse_judge_json(plain)[0]["issue"] == "word_for_word")
    fenced = f"```json\n{plain}\n```"
    check("markdown fence parse", _parse_judge_json(fenced)[0]["issue"] == "word_for_word")
    noisy = f"Đây là kết quả:\n{plain}\nHết."
    check("text thừa quanh JSON parse", _parse_judge_json(noisy)[0]["issue"] == "word_for_word")
    try:
        _parse_judge_json("không có json")
        check("no JSON → raise", False)
    except ValueError:
        check("no JSON → raise", True)

    # JudgeResult mapping: chỉ major thành issues; minor + error thành warnings
    r = JudgeResult(verdicts=[
        {"issue": "word_for_word", "severity": "major"},
        {"issue": "unnatural", "severity": "minor"},
        {"issue": "không_hợp_lệ", "severity": "major"},
    ])
    check("major → judge:word_for_word", r.issues == ["judge:word_for_word"])
    check("minor → judge_minor:unnatural", r.warnings == ["judge_minor:unnatural"])
    check("issue lạ bị bỏ qua", all("không_hợp_lệ" not in i for i in r.issues + r.warnings))
    check("error → judge_error warning", "judge_error:Timeout" in JudgeResult(error="Timeout").warnings)

    # Rotating windows: deterministic theo seed+attempt, đổi khi attempt đổi
    o1 = _rotating_offsets(3, "ch1", 0)
    o2 = _rotating_offsets(3, "ch1", 0)
    o3 = _rotating_offsets(3, "ch1", 1)
    check("offsets deterministic", o1 == o2)
    check("offsets rotate theo attempt", o1 != o3)
    check("offsets trong [0,1)", all(0 <= o < 1 for o in o1))

    src = "The knight walked. " * 200
    out = "Hiệp sĩ bước đi. " * 200
    prompt = build_judge_prompt(src, out, seed="ch1", n_windows=3, window_chars=300)
    check("prompt có 3 cặp window", prompt.count("=== CẶP") == 3)
    check("prompt có /no_think", prompt.startswith("/no_think"))
    check("prompt yêu cầu JSON verdicts", '"verdicts"' in prompt)


def test_recaps() -> None:
    print("\n[story_memory recaps]")
    import json
    import tempfile
    from concurrent.futures import ThreadPoolExecutor

    from story_memory import (
        StoryMemory,
        build_recap_context,
        build_story_memory_prompt,
        save_chapter_recap,
    )

    with tempfile.TemporaryDirectory() as tmp:
        check("save recap ch1", save_chapter_recap(tmp, 1, "Enkrid gặp Shinar, xưng hô anh/cô."))
        check("save recap ch2", save_chapter_recap(tmp, 2, "Cả đội hành quân về biên giới."))
        check("recap rỗng → False", not save_chapter_recap(tmp, 3, "   "))
        check("chapter <= 0 → False", not save_chapter_recap(tmp, 0, "x"))

        data = json.loads((__import__("pathlib").Path(tmp) / "recaps.json").read_text())
        check("recaps.json có 2 entries", set(data.keys()) == {"1", "2"})
        check("entry có updated_at", bool(data["1"].get("updated_at")))

        # Concurrent writes không mất entry (per-story lock + atomic replace)
        with ThreadPoolExecutor(max_workers=8) as ex:
            list(ex.map(lambda n: save_chapter_recap(tmp, n, f"Recap chương {n}."), range(3, 23)))
        data = json.loads((__import__("pathlib").Path(tmp) / "recaps.json").read_text())
        check("concurrent: đủ 22 entries", len(data) == 22)

        # Prune: max_entries giữ chương mới nhất
        save_chapter_recap(tmp, 99, "Chương cuối.", max_entries=5)
        data = json.loads((__import__("pathlib").Path(tmp) / "recaps.json").read_text())
        check("prune giữ 5 chương mới nhất", set(data.keys()) == {"99", "22", "21", "20", "19"})

        # build_recap_context: chỉ chương < current, theo thứ tự, giới hạn 3
        mem = StoryMemory(recaps={
            "5": {"recap": "Sự kiện năm."}, "6": {"recap": "Sự kiện sáu."},
            "7": {"recap": "Sự kiện bảy."}, "9": {"recap": "Sự kiện chín (tương lai)."},
        })
        ctx = build_recap_context(mem, 8)
        check("recap context có ch5-7", all(f"Chương {n}" in ctx for n in (5, 6, 7)))
        check("không có chương >= current", "chín" not in ctx)
        check("thứ tự thời gian (5 trước 7)", ctx.index("Chương 5") < ctx.index("Chương 7"))
        check("current_chapter=0 → empty", build_recap_context(mem, 0) == "")

        prompt = build_story_memory_prompt(mem, "văn bản", current_chapter=8)
        check("prompt có block TÓM TẮT", "TÓM TẮT CÁC CHƯƠNG TRƯỚC" in prompt)
        prompt0 = build_story_memory_prompt(mem, "văn bản")
        check("không truyền current_chapter → không có recap", "TÓM TẮT" not in prompt0)


def test_validate_char_map() -> None:
    print("\n[validate_char_map]")
    from genre_prompts import validate_char_map

    good_map = """## Thể loại: Tu tiên Hàn Quốc (korean cultivation)

[ALIASES]
Eun-hyun = Seo Eun-Hyun

### Seo Eun-Hyun
- Tên khác: Deputy Manager Seo
- Ngôi thứ ba: anh ta
- Tự xưng: tôi
"""
    check("map sạch → []", validate_char_map(good_map) == [])
    check("empty map → []", validate_char_map("") == [])

    bad_map = """## Thể loại: Tu tiên Hàn Quốc (korean cultivation)

[ALIASES]
Eun-hyun = Seo Eun-Hyun
Ai Đó = Người Không Tồn Tại
Kim Yeon = Kim Young-hoon

### Seo Eun-Hyun
- Ngôi thứ ba: hắn
- Tự xưng: ta

### Kim Yeon
- Ngôi thứ ba: cô ta

### Nhân Vật Thiếu Pronoun
- Tự xưng: tôi

### Kim Young-hoon
- Ngôi thứ ba: anh ta
"""
    issues = validate_char_map(bad_map)
    check("alias target lạ → alias_target_unknown",
          any(i.startswith("alias_target_unknown:ai đó") for i in issues))
    check("alias LHS trùng entry → alias_shadows_entry",
          any(i.startswith("alias_shadows_entry:kim yeon") for i in issues))
    check("entry thiếu pronoun → entry_missing_pronoun",
          any(i == "entry_missing_pronoun:Nhân Vật Thiếu Pronoun" for i in issues))
    check("genre korean_cultivation + 'hắn' → conflict",
          any(i.startswith("entry_pronoun_genre_conflict:Seo Eun-Hyun:hắn") for i in issues))
    check("'cô ta' không bị flag", all("Kim Yeon:" not in i for i in issues if "conflict" in i))

    # Genre tiên hiệp: hắn hợp lệ
    tienhiep_map = """## Thể loại: tiên hiệp

### Lý Mộ Trần
- Ngôi thứ ba: hắn
"""
    check("tiên hiệp + 'hắn' → OK", validate_char_map(tienhiep_map) == [])


def test_seed_glossary_and_terms() -> None:
    print("\n[seed glossary + term mining]")
    from extract_term_glossary import mine_candidate_terms
    from story_memory import (
        StoryMemory,
        _relevant_seed_glossary,
        apply_seed_glossary_replacements,
        load_seed_glossary,
    )

    mem = StoryMemory(replacements={"Luyện Khí Tầng 1": "Luyện Khí Kỳ Một"})
    apply_seed_glossary_replacements(mem, "tien_hiep")
    check("story replacement thắng seed", mem.replacements["Luyện Khí Tầng 1"] == "Luyện Khí Kỳ Một")
    check("seed replacement được thêm", "Tai Họa Từ Trời" in mem.replacements)

    seed = load_seed_glossary("tien_hiep")
    story_glossary = [{"source_terms": ["Qi Refining"], "canonical_vi": "Luyện Khí Kỳ"}]
    relevant = _relevant_seed_glossary(seed, story_glossary, "Qi Refining tầng một", max_items=20)
    check("story source term loại seed conflict", all("Qi Refining" not in (item.get("source_terms") or []) for item in relevant))

    candidates = mine_candidate_terms([
        "He activated 《Nine Yang True Fire Seal》 once and the cave shook."
    ], min_count=3)
    check("bracket term một lần vẫn được mine", any(c["term"] == "Nine Yang True Fire Seal" for c in candidates))
    check("bracket term được đánh dấu", any(c.get("is_bracketed") for c in candidates))

    import translate_chapter_texts_ollama as trans

    captured: dict[str, str] = {}
    original_call = trans.call_ollama
    original_sync = trans._sync_translated_to_db

    def fake_call_ollama(**kwargs):
        from ollama_context import OllamaContextMetrics

        captured["source"] = kwargs["text"]
        # Use VI wrong surface (Phép Thuật) — ASCII EN "Magic" is overbroad-filtered
        # and no longer auto-replaced by seed_glossary_replacements.
        text = (
            "Đây là đoạn văn tiếng Việt đủ dài để kiểm tra rằng thuật ngữ Phép Thuật "
            "được chuẩn hóa sau khi dịch, không phải trước khi gửi source vào model. "
            "Nhân vật bước vào hầm ngục và tiếp tục cuộc hành trình."
        )
        # Production call_ollama returns (text, metrics).
        metrics = OllamaContextMetrics(
            prompt_eval_count=100,
            num_ctx=int(kwargs.get("num_ctx") or 8192),
            estimated_chars=len(kwargs.get("text") or ""),
        )
        return text, metrics

    try:
        trans.call_ollama = fake_call_ollama
        trans._sync_translated_to_db = lambda *_args, **_kwargs: None
        with tempfile.TemporaryDirectory() as tmp:
            input_path = Path(tmp) / "chapter0001.txt"
            output_path = Path(tmp) / "out.txt"
            input_path.write_text(
                "The Magic Warrior entered the Dungeon and raised his sword. " * 5,
                encoding="utf-8",
            )
            trans.translate_file(
                input_path,
                output_path,
                Namespace(
                    char_map_file="",
                    genre="western_fantasy",
                    story_id="",
                    story_slug="seed-order-test",
                    story_memory_dir="",
                    max_chars_per_chunk=2000,
                    max_quality_retries=0,
                    chapter_repair_hints="",
                    current_chapter=1,
                    ollama_url="http://127.0.0.1:11434",
                    model="mock",
                    temperature=0,
                    num_ctx=1024,
                    timeout=1,
                    retries=1,
                    keep_alive="0",
                    fail_on_story_memory_issues=False,
                ),
            )
            output_text = output_path.read_text(encoding="utf-8")
        check("seed không sửa raw source trước translate", "Magic Warrior" in captured.get("source", ""))
        check("seed vẫn normalize output sau translate", "Ma Thuật" in output_text)
    finally:
        trans.call_ollama = original_call
        trans._sync_translated_to_db = original_sync


def test_untranslated_slang_warning() -> None:
    print("\n[untranslated slang]")
    from check_translation_quality import detect_unlocalised_slang, run_full_quality_check

    text = "Đây là một đoạn tiếng Việt đủ dài để kiểm tra chất lượng. Nhân vật này quá OP và cần buff ngay lập tức. " * 2
    found = detect_unlocalised_slang(text, genre="western_fantasy")
    check("detect OP/buff", {"OP", "buff"}.issubset(set(found)))
    blocking, warnings = run_full_quality_check(text, genre="western_fantasy")
    check("slang không blocking", not any(i.startswith("untranslated_slang") for i in blocking))
    check("slang là warning", any(i.startswith("untranslated_slang") for i in warnings))

    system_text = "Đây là đoạn tiếng Việt có bảng trạng thái với HP, MP và EXP hợp lệ trong truyện hệ thống. " * 2
    check("he_thong cho phép HP/MP/EXP", detect_unlocalised_slang(system_text, genre="he_thong") == [])
    kept = "Trong dungeon cấp bạc còn 40 MP và một Boss."
    check("western_fantasy giữ MP/Dungeon/Boss", detect_unlocalised_slang(kept, genre="western_fantasy") == [])


def test_en_title_and_stiff_calque() -> None:
    print("\n[en_title_leak + stiff_calque]")
    from check_translation_quality import (
        detect_en_office_titles,
        detect_stiff_calques,
        run_full_quality_check,
    )

    text = (
        "Deputy Manager Seo nhìn Manager Kim rồi cau mày. "
        "Các mày im đi giữa hỗn loạn âm thanh. "
        "Đây là đoạn tiếng Việt đủ dài để vượt ngưỡng kiểm tra chất lượng cơ bản. "
    ) * 2
    check("detect Manager/Deputy Manager", "Manager" in detect_en_office_titles(text))
    check("detect các mày / hỗn loạn", {"các mày", "hỗn loạn âm thanh"}.issubset(set(detect_stiff_calques(text))))
    blocking, warnings = run_full_quality_check(text, genre="korean_cultivation")
    check("en_title_leak blocking", any(i.startswith("en_title_leak") for i in blocking))
    check("stiff_calque blocking", any(i.startswith("stiff_calque") for i in blocking))
    check("stiff_calque không chỉ warning", not any(i.startswith("stiff_calque") for i in warnings))
    blocking_wf, _ = run_full_quality_check(text, genre="mat_the")
    check("mat_the không block en title", not any(i.startswith("en_title_leak") for i in blocking_wf))


def test_rough_pronoun_overuse() -> None:
    print("\n[mày/tao overuse]")
    from soft_voice import (
        apply_rough_pronoun_artifact_fixes,
        count_rough_pronouns,
        detect_stiff_style,
    )

    eye = "Tôi nhíu mày rồi cau mày nhìn quanh. "
    rough = ('"Mày cút đi!" ' * 8) + ('"Tao không tha!" ' * 6)
    may_n, tao_n = count_rough_pronouns(eye + rough)
    check("nhíu/cau mày không tính pronoun", may_n == 8 and tao_n == 6)
    labels = detect_stiff_style(eye + rough, genre="korean_cultivation")
    check("overuse warn", any(x.startswith("mày/tao overuse:") for x in labels))
    fixed, corr = apply_rough_pronoun_artifact_fixes("Tao tao xin lỗi. Mày mày nghe chưa?")
    check("artifact mop", fixed == "Tao xin lỗi. Mày nghe chưa?" and bool(corr))


def test_regressor_calque_regression() -> None:
    """Known Regressor word-by-word calques must mop clean and not re-block."""
    print("\n[regressor calque regression]")
    from soft_voice import (
        apply_post_polish_deterministic_fixes,
        load_soft_voice_pack,
        soft_voice_quality_issues,
    )

    load_soft_voice_pack.cache_clear()
    genre = "korean_cultivation"
    samples = [
        "Phương Pháp Dao Mạch, Động 9, Núi Rồng.",
        "Gang linh khí trong thế giới Ngũ Năng",
        "tu sĩ luyện khôi hình và chất thần",
        "thoát khỏi mệnh số trời định",
        "Ký ức tu tiên và hết sức võ công",
        "quái vật cực hạn và gia tộc thiên sứ",
        "lấy dụng cụ anh ta tế",
        "vươn lên đến thế giới tiếp theo",
        "thoát khỏi vị trí hàng đầu",
        "môn võ thân thể và Bước Mạo Núi",
        "Thuật Đoạn Sơn. Động 20. Chín Núi Tám Biển",
        "tu sĩ Khí Xưởng và Cốt Hành",
        "Chúng ta vừa mới đang trên đường đi workshop. Tôi không khỏi sốc. Luyện Khí Tầng 7.",
    ]
    leftovers = (
        "Dao Mạch",
        "Núi Rồng",
        "Gang linh",
        "thế giới Ngũ",
        "khôi hình",
        "chất thần",
        "mệnh số trời",
        "hết sức võ",
        "quái vật cực hạn",
        "thiên sứ",
        "dụng cụ anh ta tế",
        "thế giới tiếp theo",
        "vị trí hàng đầu",
        "võ thân thể",
        "Bước Mạo",
        "Chín Núi Tám",
        "Khí Xưởng",
        "Cốt Hành",
        "vừa mới đang",
        "không khỏi sốc",
        "Luyện Khí Tầng",
    )
    for raw in samples:
        out, _corr = apply_post_polish_deterministic_fixes(raw, genre=genre)
        bad = [x for x in leftovers if x.casefold() in out.casefold()]
        check(f"mop clean: {raw[:40]}…", not bad)
        if bad:
            print(f"    leftover {bad} in {out!r}")
        issues = soft_voice_quality_issues(out, genre=genre)
        stiff = [i for i in issues if i.startswith("stiff_calque:")]
        check(f"no stiff after mop: {raw[:28]}…", not stiff)
        if stiff:
            print(f"    stiff {stiff} in {out!r}")

    # Gate still catches unmopped remnant
    blocking_raw = soft_voice_quality_issues(
        "Anh ta phóng Gang linh khí trong thế giới Ngũ Năng.",
        genre=genre,
    )
    check(
        "blocking catches unrepaired Gang/thế giới",
        any("Gang" in i or "thế giới" in i or "Ngũ" in i for i in blocking_raw),
    )


def test_docln_style_reference_merge() -> None:
    print("\n[docln style reference]")
    from soft_voice import (
        apply_monologue_quote_fixes,
        apply_post_polish_deterministic_fixes,
        detect_monologue_misquotes,
        load_docln_style_reference,
        load_soft_voice_pack,
        soft_prompt_rules_block,
        soft_voice_quality_issues,
    )

    load_soft_voice_pack.cache_clear()
    load_docln_style_reference.cache_clear()
    ref = load_docln_style_reference()
    check("docln reference loads", bool(ref.get("arcs")) and bool(ref.get("cultivation_realms_immortal")))
    pack = load_soft_voice_pack()
    check("soft_voice pack >= v40", int(pack.get("version") or 0) >= 40)
    rules = soft_prompt_rules_block("korean_cultivation")
    check(
        "reading-voice rules in soft prompt",
        "Giọng văn khi đọc" in rules or "giọng đọc" in rules.lower() or "hệ Tinh" in rules or "First-pass" in rules,
    )

    # Negative: DocLN opener / ART technique mop must NOT fire outside cultivation genres.
    plain = (
        "Chúng ta vừa mới đang trên đường về nhà. Tôi không khỏi sốc. "
        "Luyện Khí Tầng 7. Truyện có địa danh Núi Rồng và Chín Núi Tám Biển."
    )
    out_wf, corr_wf = apply_post_polish_deterministic_fixes(plain, genre="western_fantasy")
    check(
        "DocLN/ART surfaces genre-gated (western_fantasy untouched)",
        "vừa mới đang" in out_wf
        and "Luyện Khí Tầng 7" in out_wf
        and "Núi Rồng" in out_wf
        and "Chín Núi Tám Biển" in out_wf
        and not corr_wf.get("Luyện Khí Tầng 7")
        and not corr_wf.get("Núi Rồng"),
    )
    # Detector runs on western_fantasy; mop must too or the chapter remakes.
    wf_hollow = "Việc sử dụng sức mạnh của Hollow không phải là điều dễ dàng."
    out_h, corr_h = apply_post_polish_deterministic_fixes(wf_hollow, genre="western_fantasy")
    check(
        "western_fantasy mops không phải là điều",
        "không phải là điều" not in out_h
        and "không phải điều dễ dàng" in out_h
        and "không phải là điều/việc" in corr_h,
    )
    wf_dung = "Ngay cả khi họ không thể tu luyện đúng cách, kinh mạch vẫn đủ."
    out_d, corr_d = apply_post_polish_deterministic_fixes(wf_dung, genre="western_fantasy")
    check(
        "western_fantasy mops không thể … đúng cách",
        "đúng cách" not in out_d
        and "tu luyện cho đúng" in out_d
        and "không thể … đúng cách" in corr_d,
    )
    out_kc, corr_kc = apply_post_polish_deterministic_fixes(plain, genre="korean_cultivation")
    check(
        "DocLN/ART surfaces apply on korean_cultivation",
        "vừa mới đang" not in out_kc
        and "Luyện Khí Thất Tinh" in out_kc
        and "Núi Rồng" not in out_kc
        and bool(corr_kc),
    )

    # Reading-voice calque mop (detect↔fix alignment — pilot ch1 blockers)
    calque_src = (
        "Chúng ta vừa mới đang trên đường đi workshop. "
        "Đúng vậy. Anh nói đúng vậy. Đúng vậy. Đúng vậy. "
        "Điều đó không phải là điều dễ. Cậu đồ khốn, lái xe đúng cách đi! "
        "Nhờ quan hệ nội bộ mà leo ghế. Việc đó không phải là vấn đề."
    )
    calque_out, calque_corr = apply_post_polish_deterministic_fixes(
        calque_src, genre="korean_cultivation"
    )
    calque_issues = soft_voice_quality_issues(calque_out, genre="korean_cultivation")
    blocking_calque = [
        i
        for i in calque_issues
        if i.startswith(("stiff_prose:", "stiff_calque:"))
        and "mày/tao" not in i
    ]
    check(
        "calque mop clears pilot blockers",
        "vừa mới đang" not in calque_out
        and "workshop" not in calque_out.lower()
        and "lái xe đúng cách" not in calque_out
        and "quan hệ nội bộ" not in calque_out
        and calque_out.count("Đúng vậy") < 3
        and not any(
            x in " ".join(blocking_calque)
            for x in ("workshop", "vua_moi", "dung_vay_overuse", "lai_xe", "quan_he")
        ),
    )
    if blocking_calque:
        print(f"    leftover issues {blocking_calque} corr={calque_corr}")
    # Natural "không phải là" alone must NOT block
    natural = soft_voice_quality_issues(
        "Điều đó không phải là vấn đề lớn đối với tôi.",
        genre="korean_cultivation",
    )
    check(
        "natural không phải là is not stiff_prose:khong_phai_la",
        not any("khong_phai_la" in i for i in natural),
    )

    # stiff_openers merge: quay nhìn quanh…
    opener = "Giám đốc Kim quay nhìn quanh rồi đứng dậy."
    out_op, corr_op = apply_post_polish_deterministic_fixes(opener, genre="korean_cultivation")
    check(
        "DocLN stiff_opener quay nhìn quanh mopped",
        "ngơ ngác nhìn quanh rồi đứng dậy" in out_op
        and bool(corr_op.get("quay nhìn quanh rồi đứng dậy")),
    )

    mono_src = (
        'Narration trước.\n\n'
        '"Bây giờ khi đã hồi quy, tôi nên sống như thế nào?"\n\n'
        '"Ê, Phó quản lý Seo."\n\n'
        "Narration sau."
    )
    check("detect monologue misquote", len(detect_monologue_misquotes(mono_src)) >= 1)
    mono_fixed, mono_corr = apply_monologue_quote_fixes(mono_src, genre="korean_cultivation")
    check(
        "monologue mop converts thought quotes",
        "'Bây giờ khi đã hồi quy, tôi nên sống như thế nào?'" in mono_fixed
        and '"Ê, Phó quản lý Seo."' in mono_fixed
        and bool(mono_corr.get("monologue_quotes")),
    )
    issues = soft_voice_quality_issues(mono_src, genre="korean_cultivation")
    check("monologue_misquote issue code", any(i.startswith("monologue_misquote:") for i in issues))


def test_escalate_force_chapter() -> None:
    """Without debt, escalate no-ops unless force_chapter runs chapter soft-edit."""
    from unittest.mock import patch

    from soft_edit_pass import escalate_soft_edit_text

    clean = (
        "Tôi mở mắt trong căn phòng quen thuộc. Giám đốc Kim ngồi đối diện, vẻ mặt bình thản.\n\n"
        "Không trách tôi hơi chững lại. Lần này, ta sẽ sống khác đi."
    )
    common = dict(
        genre="korean_cultivation",
        voice_brief="brief",
        model="mock",
        ollama_url="http://127.0.0.1:11434",
        max_edit_ratio=0.2,
        num_ctx=2048,
        timeout=30,
        temperature=0.2,
        keep_alive="0",
    )

    with (
        patch("soft_edit_pass.soft_edit_stiff_paragraphs_only") as stiff,
        patch("soft_edit_pass.soft_edit_chapter_text") as chapter,
    ):
        stiff.return_value = {"status": "skip", "text": clean, "edit_ratio": 0.0}
        chapter.return_value = {
            "status": "ok",
            "text": clean.replace("hơi chững lại", "khựng người một nhịp"),
            "edit_ratio": 0.04,
            "length_ratio": 1.0,
        }
        skipped = escalate_soft_edit_text(clean, force_chapter=False, **common)
        check("escalate without force skips chapter call", chapter.call_count == 0)
        check("escalate without force early ok", skipped.get("status") == "ok")
        check("escalate without force no chapter step", not any(
            str(s).startswith("chapter_ollama:") for s in (skipped.get("escalate_steps") or [])
        ))

        forced = escalate_soft_edit_text(clean, force_chapter=True, **common)
        check("escalate force calls chapter", chapter.call_count == 1)
        check("escalate force status ok", forced.get("status") == "ok")
        check(
            "escalate force rewrote",
            "khựng người một nhịp" in str(forced.get("text") or ""),
        )
        check(
            "escalate force records step",
            "force_chapter:1" in (forced.get("escalate_steps") or []),
        )


def test_parse_chapter_spec() -> None:
    from soft_edit_pass import parse_chapter_spec

    check(
        "chapter spec ranges",
        parse_chapter_spec("2,3,5,7-9,15-16") == [2, 3, 5, 7, 8, 9, 15, 16],
    )


def test_reading_voice_qa() -> None:
    print("\n[reading voice QA]")
    from quality_remediation import route_repair_action as route
    from soft_voice import (
        detect_dry_rhythm,
        detect_stiff_prose,
        load_soft_voice_pack,
        soft_voice_quality_issues,
    )
    from story_text_markup import reader_prose_to_tts_input

    load_soft_voice_pack.cache_clear()
    stiff = (
        "Việc hấp thụ và lĩnh hội thông tin từ mọi không gian tôi đi qua không phải là điều dễ dàng. "
        "Tôi tự hỏi liệu mình có thể tham gia các trận đấu. Đặc biệt khi kết hợp với việc duy trì kiếm khí."
    )
    labels = detect_stiff_prose(stiff, genre="korean_cultivation")
    check("stiff_prose detects EN-shaped VI", bool(labels))
    issues = soft_voice_quality_issues(stiff, genre="korean_cultivation")
    check("soft_voice emits stiff_prose", any(i.startswith("stiff_prose:") for i in issues))
    check("stiff_prose routes to soft_edit", route(issues) == "soft_edit")

    soft = "Tôi khựng lại một nhịp.\n\n'Đành chịu thôi.'\n\nNgày hôm sau, tôi đối mặt với con cáo."
    check(
        "soft sample no stiff_prose",
        not detect_stiff_prose(soft, genre="korean_cultivation"),
    )

    # dry rhythm: long wall, few breaks
    wall = ("Đây là một đoạn tường thuật dài. " * 40 + "\n") * 3
    dry = detect_dry_rhythm(wall, genre="korean_cultivation")
    check("dry_rhythm flags low breaks", bool(dry))

    # reader prose keeps ellipsis; TTS path flattens
    prose = "Nhóc... bao nhiêu tuổi?\n\n'Tôi nên đi thôi.'"
    tts = reader_prose_to_tts_input(prose)
    check("reader keeps ellipsis source", "..." in prose or "…" in prose)
    check("TTS normalize runs", isinstance(tts, str) and len(tts) > 0)
    # clean_for_audiobook turns ... into , or .
    check("TTS flattens hesitation ellipsis", "..." not in tts)

    from check_translation_quality import split_blocking_warnings

    dry_issue = ["dry_rhythm:low_breaks:8.0/1k"]
    blocking, warnings = split_blocking_warnings(dry_issue)
    check("dry_rhythm blocks by default", "dry_rhythm:low_breaks:8.0/1k" in blocking)
    check("dry_rhythm not only warning", "dry_rhythm:low_breaks:8.0/1k" not in warnings)

    from soft_voice import detect_dung_vay_overuse

    calque = "Đúng vậy. " * 5 + "Anh ta gật đầu."
    dvy = detect_dung_vay_overuse(calque, genre="korean_cultivation")
    check("dung_vay overuse detected", bool(dvy))
    dvy_issues = soft_voice_quality_issues(calque, genre="korean_cultivation")
    check("dung_vay in stiff_prose issues", any("dung_vay" in i for i in dvy_issues))

    from compare_docln_regressor_style import _is_prose_chapter_entry

    check("glossary TOC skipped", not _is_prose_chapter_entry("Chương 2", "https://docln.net/x/chuong-2"))
    check(
        "prose TOC kept",
        _is_prose_chapter_entry(
            "Chương 1 - Ngày đầu tiên",
            "https://docln.net/x/chuong-01-tan-menh",
        ),
    )

    # Fingerprint stale guard: atomic helper returns None when expected text mismatches
    from story_pipeline_db.repository import update_chapter_polished_if_unchanged
    import inspect

    src = inspect.getsource(update_chapter_polished_if_unchanged)
    check(
        "atomic polished update uses WHERE coalesce match",
        "coalesce(polished_text_content" in src and "expected_polished_text" in src,
    )
    check(
        "atomic polished update returns None on miss",
        "return dict(row) if row is not None else None" in src,
    )

    from soft_voice import (
        apply_reading_rhythm_breaks,
        apply_post_polish_deterministic_fixes,
        reading_voice_metrics,
    )

    wall = ("Đây là một đoạn tường thuật dài và khô. " * 35 + "\n") * 4
    m0 = reading_voice_metrics(wall)
    check("metrics reports low breaks on wall", float(m0["nl_per_1k"]) < 12.0)
    fixed, corr = apply_reading_rhythm_breaks(wall, genre="korean_cultivation")
    check("rhythm breaks applied on dry wall", bool(corr.get("reading_rhythm_breaks")))
    m1 = reading_voice_metrics(fixed)
    check("rhythm breaks raise nl/1k", float(m1["nl_per_1k"]) > float(m0["nl_per_1k"]))
    check(
        "postfix applies rhythm for dry text",
        "reading_rhythm_breaks" in apply_post_polish_deterministic_fixes(wall, genre="korean_cultivation")[1],
    )
    mopped, mop_corr = apply_post_polish_deterministic_fixes(
        "Những đòn kiếm đã được thực hiện hàng ngàn lần tuôn ra.",
        genre="korean_cultivation",
    )
    check(
        "được thực hiện mopped in postfix",
        "đã luyện hàng ngàn lần" in mopped and bool(mop_corr),
    )
    from soft_voice import detect_stiff_prose

    tech = "Những đòn kiếm đã được thực hiện hàng ngàn lần tuôn ra."
    check(
        "technique được thực hiện is flagged before mop",
        "duoc_thuc_hien" in detect_stiff_prose(tech, genre="korean_cultivation"),
    )
    check(
        "technique mop clears duoc_thuc_hien detector",
        "duoc_thuc_hien" not in detect_stiff_prose(mopped, genre="korean_cultivation"),
    )
    dung = "Anh ta không thể truyền đạt đúng cách ý nghĩ của mình."
    check(
        "truyền đạt đúng cách flagged as dung_cach",
        "dung_cach" in detect_stiff_prose(dung, genre="korean_cultivation"),
    )
    dung_fixed, _ = apply_post_polish_deterministic_fixes(dung, genre="korean_cultivation")
    check(
        "dung_cach mop clears detector",
        "dung_cach" not in detect_stiff_prose(dung_fixed, genre="korean_cultivation"),
    )
    # Soldier STOP ch35: Đúng vậy overuse must mop for xuyen_khong (not cultivation-only).
    dung_vay = "Đúng vậy. " * 7 + "Tôi gật đầu."
    xv_mopped, xv_corr = apply_post_polish_deterministic_fixes(
        dung_vay, genre="xuyen_khong"
    )
    check(
        "dung_vay mopped for xuyen_khong",
        xv_mopped.count("Đúng vậy") < 3 and "Đúng vậy overuse" in xv_corr,
    )
    check(
        "dung_vay soft-clean after mop xuyen",
        not any(
            "dung_vay" in i
            for i in soft_voice_quality_issues(xv_mopped, genre="xuyen_khong")
        ),
    )
    for safe in (
        "Cuộc kiểm tra đã được thực hiện trong im lặng.",
        "Nghi lễ đã được thực hiện trước bình minh.",
        "Biện pháp đã được thực hiện theo quy định.",
    ):
        kept, _ = apply_post_polish_deterministic_fixes(safe, genre="korean_cultivation")
        check(f"non-technique giữ nguyên: {safe[:24]}…", "đã được thực hiện" in kept)
        check(
            f"non-technique not flagged: {safe[:24]}…",
            "duoc_thuc_hien" not in detect_stiff_prose(safe, genre="korean_cultivation"),
        )


def test_blessed_warning_mops() -> None:
    print("\n[blessed warning mops]")
    from soft_voice import apply_post_polish_deterministic_fixes
    from story_memory import StoryMemory, find_story_memory_quality_issues

    mem = StoryMemory()
    friend = '"Tôi coi bà ấy là một người bạn quý giá." "Anh ấy càng ít bạn bè hơn."'
    check(
        "friend-noun bạn is not pronoun warning",
        not any("dialogue register" in i for i in find_story_memory_quality_issues(friend, mem, genre="western_fantasy")),
    )
    pronoun = '"Bạn nghĩ sao về chuyện này?"'
    check(
        "pronoun bạn still warns",
        any("dialogue register" in i for i in find_story_memory_quality_issues(pronoun, mem, genre="western_fantasy")),
    )
    src = (
        "Heimler vẫy tay một cách vô thức.\n"
        "Yuki thở dài một cách sâu sắc.\n"
        "bốn mươi MP trong một dungeon cấp bạc.\n"
        "mẹ vẫn sẽ chọn làm mẹ của con mỗi lần.\n"
        '" Giọng cô yếu dần.\n'
    )
    out, corr = apply_post_polish_deterministic_fixes(src, genre="western_fantasy")
    check("một cách vô thức dropped", "một cách vô thức" not in out and "vẫy tay vô thức" in out)
    check("một cách sâu sắc dropped", "thở dài sâu sắc" in out)
    check("slang tokens kept", "MP" in out and "dungeon" in out)
    check("wrapped quote joined", '" Giọng' not in out and 'mỗi lần."' in out and "Giọng cô yếu dần" in out)
    check("mops recorded", bool(corr.get("split_quotes")) and "một cách + tính từ" in corr)


def main() -> int:
    test_repeated_content()
    test_dedupe_polished_scene_runs()
    test_completeness()
    test_blocking_split_and_hints()
    test_llm_judge_offline()
    test_recaps()
    test_validate_char_map()
    test_seed_glossary_and_terms()
    test_untranslated_slang_warning()
    test_blessed_warning_mops()
    test_en_title_and_stiff_calque()
    test_rough_pronoun_overuse()
    test_regressor_calque_regression()
    test_docln_style_reference_merge()
    test_escalate_force_chapter()
    test_parse_chapter_spec()
    test_reading_voice_qa()
    print(f"\n{PASS} passed, {FAIL} failed")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
