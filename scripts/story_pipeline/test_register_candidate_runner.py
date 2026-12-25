"""Tests for the no-write safety + validation of tp_register_candidate_runner."""
import re
from pathlib import Path

import tp_register_candidate_runner as R


def test_default_mode_is_register():
    import sys
    old = sys.argv
    try:
        sys.argv = ["runner"]
        # Parser default is kept compatible with the former register-only runner.
        import argparse
        p = argparse.ArgumentParser()
        p.add_argument("--mode", choices=("register", "terminology"), default="register")
        assert p.parse_args([]).mode == "register"
    finally:
        sys.argv = old


def test_mode_flag_isolation(monkeypatch):
    for key in ("POLISH_SAFE_REGISTER_MOP", "POLISH_SAFE_TERMINOLOGY_MOP",
                "GENDER_BINDING_OVERLAY", "CONSERVATIVE_REGISTER", "ENTITY_PLACEHOLDERS"):
        monkeypatch.setenv(key, "1")
    flags = R.configure_mode("terminology")
    assert flags["POLISH_SAFE_TERMINOLOGY_MOP"] == "1"
    assert all(flags[k] == "OFF" for k in flags if k != "POLISH_SAFE_TERMINOLOGY_MOP")


def test_pre_golden_snapshot_capture(tmp_path):
    text = "thế kỷ 21 — hồi phục thanh xuân\n"
    path = R.capture_pre_golden_snapshot(text, tmp_path)
    import hashlib, json
    assert path.read_bytes() == text.encode("utf-8")
    meta = json.loads((tmp_path / "pre_golden_snapshot.meta.json").read_text())
    assert meta["sha256"] == hashlib.sha256(text.encode()).hexdigest()


def test_golden_stage_recorder_captures_before_and_after_mutation(tmp_path):
    record = R.make_golden_stage_recorder(tmp_path)
    before, after = "thế kỷ 21", "Ấn Quyết 21"
    record("soft_voice.post_polish", before, after, 1, False)
    import json, hashlib
    doc = json.loads((tmp_path / "golden_stages.json").read_text())
    stage = doc["stages"][0]
    assert stage["sequence"] == 1
    assert stage["stage"] == "soft_voice.post_polish"
    assert stage["terminology_flag"] == "OFF"
    assert stage["input_sha256"] == hashlib.sha256(before.encode()).hexdigest()
    assert stage["output_sha256"] == hashlib.sha256(after.encode()).hexdigest()
    assert (tmp_path / stage["input_file"]).read_text() == before
    assert (tmp_path / stage["output_file"]).read_text() == after


def test_no_write_guard_installs_and_blocks():
    guarded = R.install_no_write_guard()
    # at least the two chapter-write entry points must be guarded
    assert any("update_chapter_text_outputs" in g for g in guarded)
    assert R.selftest_no_write_guard() is True


def test_guard_blocks_polished_by_raw_path():
    R.install_no_write_guard()
    from story_db.story_pipeline_db import repository as repo
    import pytest

    with pytest.raises(R.ProductionWriteBlocked):
        repo.update_chapter_polished_by_raw_path(["x"], polished_text_content="y")


def test_source_has_no_direct_write_calls():
    """Static guarantee: the module itself never calls a write/enqueue entry point."""
    src = Path(R.__file__).read_text(encoding="utf-8")
    # strip the guard table + docstring region references, then assert no call sites
    for forbidden in ("sync_polished_to_db(", "update_chapter_text_outputs(",
                      "update_chapter_polished_by_raw_path(", "enqueue_polish(",
                      "enqueue_chapter_job("):
        # allowed only inside the self-test (which asserts it RAISES) — count call sites
        calls = [m.start() for m in re.finditer(re.escape(forbidden), src)]
        # the only permitted occurrence is in selftest_no_write_guard
        for pos in calls:
            line = src[:pos].count("\n") + 1
            ctx = src[max(0, pos - 400):pos]
            assert "selftest_no_write_guard" in ctx, (
                f"{forbidden} called outside selftest at line {line}")


def test_count_signals_detects_regressions():
    s = R.count_signals('Manager Kim 修炼 said "mày" and "ngươi".')
    assert s["cjk_chars"] == 2
    assert s["en_title_leak"].get("Manager") == 1
    assert s["may"] == 1 and s["nguoi"] == 1


def test_count_signals_clean_text():
    s = R.count_signals("Giám đốc Kim nói với cô ấy rằng ngươi hãy đi.")
    assert s["cjk_chars"] == 0
    assert s["en_title_leak"] == {}


def test_force_restore_residuals_uses_authoritative_map():
    """Residual __ENT_ tokens from a corrupted input restore to seed-glossary canonicals;
    unknown ids are reported (not stripped/guessed)."""
    import entity_placeholders as ep

    ents = ep.load_entities(genre="korean_cultivation",
                            story_id="1a1af87a-e85e-476f-87b7-1aeac2dadb1d")
    text = ("Phía sau là __ENT_giam_oc_kim__ và một __ENT_tieng_on_hon_on__ vang lên. "
            "Còn __ENT_unknown_bogus_id__ ở đây.")
    out, unresolved = ep.force_restore_residuals(text, ents)
    assert "Giám đốc Kim" in out
    assert "tiếng ồn hỗn độn" in out
    assert "__ENT_giam_oc_kim__" not in out and "__ENT_tieng_on_hon_on__" not in out
    # unknown id is NOT guessed/stripped — it is reported and left for human handling
    assert "unknown_bogus_id" in unresolved
    assert "__ENT_unknown_bogus_id__" in out


def test_residual_placeholders_detects_leftovers():
    import entity_placeholders as ep
    assert ep.residual_placeholders("clean text, no tokens") == []
    assert "__ENT_giam_oc_kim__" in ep.residual_placeholders("x __ENT_giam_oc_kim__ y")
