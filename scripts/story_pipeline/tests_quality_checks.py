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
            "length_ratio_low:0.45<0.75",
            "wrong_pronoun:5",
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
        captured["source"] = kwargs["text"]
        return (
            "Đây là đoạn văn tiếng Việt đủ dài để kiểm tra rằng thuật ngữ Magic "
            "được chuẩn hóa sau khi dịch, không phải trước khi gửi source vào model. "
            "Nhân vật bước vào hầm ngục và tiếp tục cuộc hành trình."
        )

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
    test_en_title_and_stiff_calque()
    print(f"\n{PASS} passed, {FAIL} failed")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
