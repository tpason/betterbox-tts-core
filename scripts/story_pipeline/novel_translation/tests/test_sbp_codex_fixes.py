"""Focused tests for Codex SBP majors (story_id mop, story-bound glossary, AB completeness, EN firewall)."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[4]
SCRIPT = ROOT / "scripts" / "story_pipeline"
for p in (str(ROOT), str(SCRIPT)):
    if p not in sys.path:
        sys.path.insert(0, p)

SOLDIER = "0f3e3695-cb82-4e51-bc60-9d766c206f4e"
OTHER = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"


def test_story_bound_glossary_loads_without_runtime_memory(monkeypatch, tmp_path):
    from story_memory import (
        StoryMemory,
        load_story_bound_glossary,
        load_story_memory,
        merge_story_bound_glossary,
    )
    import story_memory as sm

    items = load_story_bound_glossary(SOLDIER)
    assert items, "tracked story_bound seed must exist"
    surfaces = " ".join(
        " ".join(str(x) for x in (i.get("source_terms") or [])) + " " + str(i.get("canonical_vi") or "")
        for i in items
    )
    assert "Class" in surfaces
    assert "Sergeant" in surfaces or "Trung sĩ" in surfaces

    # Force clean environment: no default memory root discovery
    monkeypatch.setattr(sm, "DEFAULT_MEMORY_ROOT", tmp_path / "empty_memory_root")
    (tmp_path / "empty_memory_root").mkdir()
    mem = load_story_memory(story_id=SOLDIER)
    assert mem.glossary, "empty runtime root must still merge story_bound"
    wrongs = {
        w.lower()
        for i in mem.glossary
        for w in (i.get("wrong_translations") or [])
        if isinstance(w, str)
    }
    assert "lớp học" in wrongs

    empty = StoryMemory(story_id=OTHER)
    empty, n = merge_story_bound_glossary(empty, OTHER)
    assert n == 0 and not empty.glossary


def test_soft_mop_requires_matching_story_id():
    from soft_voice import apply_post_polish_deterministic_fixes

    text = "Cô bé nói: Không có lớp học hôm nay."
    kept, corr_other = apply_post_polish_deterministic_fixes(
        text, genre="xuyen_khong", story_id=OTHER
    )
    assert "Không có lớp học" in kept
    assert "Không có Class" not in kept

    mopped, corr_soldier = apply_post_polish_deterministic_fixes(
        text, genre="xuyen_khong", story_id=SOLDIER
    )
    assert "Không có Class" in mopped
    assert corr_soldier


def test_en_dialogue_firewall_name_and_semicolon():
    from check_translation_quality import check_polished_quality, find_en_dialogue_residue

    # Codex bypass: Vietnamese proper name + semicolon / newline separators
    body = (
        "According to kingdom law, unawakened individuals cannot be deployed; "
        "Đức said you are not sixteen either and that creates a problem for us. "
        "However there is a special training track for younger recruits who still "
        "want to serve the crown without waiting for a full awakening ceremony."
    )
    assert len(body) > 200
    text = f'Anh ta nói: "{body}" Rồi im lặng.'
    hits = find_en_dialogue_residue(text)
    assert hits, "EN quote with one VI name must still block"

    # Semicolon / newline large block fallback
    block = (
        "According to the regulations of the city guard barracks every recruit "
        "must report before dawn;\n"
        "failure to do so will result in disciplinary action and possible "
        "reassignment to kitchen duty for the remainder of the training cycle "
        "under the watchful eye of the duty officer on site today."
    )
    issues = check_polished_quality(
        f"Mở đầu. {block} Kết.",
        source_language="en",
        genre="xuyen_khong",
    )
    assert any(i.startswith("large_en_block") for i in issues)


def test_ab_report_insufficient_on_empty(tmp_path: Path):
    from run_sbp_ab_deepread import cmd_report

    run_dir = tmp_path / "ab"
    run_dir.mkdir()
    (run_dir / "meta.json").write_text(
        json.dumps({
            "stories": [SOLDIER],
            "from_chapter": 1,
            "to_chapter": 3,
        }),
        encoding="utf-8",
    )
    (run_dir / "results.json").write_text("[]", encoding="utf-8")
    (run_dir / "deepread.json").write_text(
        json.dumps({"judgements": [], "n": 0, "complete": False}),
        encoding="utf-8",
    )

    class Args:
        pass

    args = Args()
    args.run_dir = str(run_dir)
    rc = cmd_report(args)
    assert rc == 1
    report = json.loads((run_dir / "AB_REPORT.json").read_text(encoding="utf-8"))
    assert report["verdict"] == "insufficient_data"
    assert report["completeness"]["complete"] is False


def _write_complete_ab_fixture(
    run_dir: Path,
    *,
    success: bool = True,
    blocking: int = 0,
    exit_code: int = 0,
    winner: str = "sbp",
) -> None:
    stories = [SOLDIER, OTHER]
    (run_dir / "meta.json").write_text(
        json.dumps({
            "stories": stories,
            "from_chapter": 1,
            "to_chapter": 2,
        }),
        encoding="utf-8",
    )
    (run_dir / "results.json").write_text(
        json.dumps([
            {"story_id": SOLDIER, "exit_code": exit_code},
            {"story_id": OTHER, "exit_code": exit_code},
        ]),
        encoding="utf-8",
    )
    judgements = []
    for sid in stories:
        story_dir = run_dir / sid
        story_dir.mkdir(parents=True, exist_ok=True)
        scores = []
        for ch in (1, 2):
            for prof in ("spine", "sbp"):
                scores.append({
                    "chapter_number": ch,
                    "profile": prof,
                    "success": success,
                    "blocking_count": blocking,
                    "relation_rough_hits": 0,
                    "soft_voice_hits": 0,
                    "elapsed_s": 1.0,
                    "polished_len": 100,
                })
            judgements.append({
                "story_id": sid,
                "chapter": ch,
                "judge": {
                    "winner": winner,
                    "spine": {"naturalness": 5, "fidelity": 6, "register": 6},
                    "sbp": {"naturalness": 8, "fidelity": 8, "register": 8},
                },
            })
        (story_dir / "summary.json").write_text(
            json.dumps({"story_id": sid, "scores": scores}),
            encoding="utf-8",
        )
    (run_dir / "deepread.json").write_text(
        json.dumps({
            "judgements": judgements,
            "n": len(judgements),
            "complete": True,
        }),
        encoding="utf-8",
    )


def test_ab_report_complete_matrix_with_exit_code_zero(tmp_path: Path):
    from run_sbp_ab_deepread import cmd_report

    run_dir = tmp_path / "ab_ok"
    run_dir.mkdir()
    _write_complete_ab_fixture(run_dir, success=True, blocking=0, exit_code=0, winner="sbp")

    class Args:
        pass

    args = Args()
    args.run_dir = str(run_dir)
    rc = cmd_report(args)
    report = json.loads((run_dir / "AB_REPORT.json").read_text(encoding="utf-8"))
    assert report["completeness"]["stories_ok"] is True
    assert report["completeness"]["complete"] is True
    assert report["verdict"] == "sbp_better"
    assert rc == 0


def test_ab_report_rejects_failed_or_blocking_profiles(tmp_path: Path):
    from run_sbp_ab_deepread import cmd_report

    class Args:
        pass

    # failed success=false
    run_fail = tmp_path / "ab_fail"
    run_fail.mkdir()
    _write_complete_ab_fixture(run_fail, success=False, blocking=0, exit_code=0)
    args = Args()
    args.run_dir = str(run_fail)
    assert cmd_report(args) == 1
    rep = json.loads((run_fail / "AB_REPORT.json").read_text(encoding="utf-8"))
    assert rep["verdict"] == "insufficient_data"
    assert rep["completeness"]["offline_clean"] is False

    # blockers present
    run_block = tmp_path / "ab_block"
    run_block.mkdir()
    _write_complete_ab_fixture(run_block, success=True, blocking=3, exit_code=0)
    args.run_dir = str(run_block)
    assert cmd_report(args) == 1
    rep2 = json.loads((run_block / "AB_REPORT.json").read_text(encoding="utf-8"))
    assert rep2["verdict"] == "insufficient_data"


def test_profile_env_isolates_novel_skip_tar(monkeypatch):
    from benchmark_translate_profiles import PROFILES, _profile_env, _scoped_profile_env

    monkeypatch.setenv("NOVEL_SKIP_TAR", "1")
    monkeypatch.setenv("VOICE_REWRITE_MAX_EDIT_RATIO", "0.21")
    with _scoped_profile_env(PROFILES["sbp"]):
        assert os.environ.get("NOVEL_SKIP_TAR") == "0"
        assert os.environ.get("VOICE_REWRITE_MAX_EDIT_RATIO") == "0.60"
        assert os.environ.get("NOVEL_VOICE_REWRITE_MODE") == "stiff_only"
        assert _profile_env(PROFILES["sbp"])["NOVEL_SKIP_TAR"] == "0"
    with _scoped_profile_env(PROFILES["spine"]):
        assert os.environ.get("NOVEL_SKIP_TAR") == "0"
        assert os.environ.get("VOICE_REWRITE_MAX_EDIT_RATIO") == "0.42"
        assert os.environ.get("NOVEL_VOICE_REWRITE_MODE") == "stiff_only"
    with _scoped_profile_env(PROFILES["fast"]):
        # Keep det TAR; do not SKIP_TAR (would drop constraint scan/fix).
        assert os.environ.get("NOVEL_SKIP_TAR") == "0"
        assert os.environ.get("NOVEL_TAR_MAX_ITER") == "1"
        assert os.environ.get("NOVEL_VOICE_REWRITE_MODE") == "stiff_only"
        assert os.environ.get("NOVEL_SKIP_POLISH") == "1"
        assert os.environ.get("NOVEL_FAST_PROFILE") == "1"
        assert os.environ.get("NOVEL_RESOLVER_RISKS") == "medium,high"
    # restored to caller
    assert os.environ.get("NOVEL_SKIP_TAR") == "1"
    assert os.environ.get("VOICE_REWRITE_MAX_EDIT_RATIO") == "0.21"


def test_apply_fast_profile_env(monkeypatch):
    from novel_translation.spine_profile import apply_fast_profile_env

    for k in (
        "NOVEL_FAST_PROFILE",
        "NOVEL_SKIP_TAR",
        "NOVEL_VOICE_REWRITE_MODE",
        "NOVEL_SKIP_POLISH",
    ):
        monkeypatch.delenv(k, raising=False)
    apply_fast_profile_env()
    assert os.environ.get("NOVEL_FAST_PROFILE") == "1"
    assert os.environ.get("NOVEL_SKIP_TAR") == "0"
    assert os.environ.get("NOVEL_TAR_MAX_ITER") == "1"
    assert os.environ.get("NOVEL_VOICE_REWRITE_MODE") == "stiff_only"
    assert os.environ.get("NOVEL_SKIP_POLISH") == "1"


def test_full_profile_keeps_rewrite_always():
    from benchmark_translate_profiles import PROFILES, _profile_env

    env = _profile_env(PROFILES["full"])
    assert env["NOVEL_VOICE_REWRITE_MODE"] == "always"
    assert env.get("NOVEL_SPINE_PROFILE") == "0"
    assert env.get("NOVEL_SKIP_POLISH") == "0"


def test_bulk_fast_master_switch_script():
    """Assert real apply_novel_fast_env.sh on/off including on→off restore (Codex)."""
    import subprocess
    from pathlib import Path

    root = Path(__file__).resolve().parents[4]
    helper = root / "scripts" / "story_pipeline" / "apply_novel_fast_env.sh"
    assert helper.is_file()
    # Separate clean shells
    off = subprocess.check_output(
        [
            "bash", "-c",
            f'export APPLY_NOVEL_FAST_PRINT=1; export NOVEL_FAST_PROFILE=0; source "{helper}"',
        ],
        text=True,
    )
    assert "NOVEL_FAST_PROFILE=0" in off
    on = subprocess.check_output(
        [
            "bash", "-c",
            f'export APPLY_NOVEL_FAST_PRINT=1; export NOVEL_FAST_PROFILE=1; source "{helper}"',
        ],
        text=True,
    )
    assert "NOVEL_VOICE_REWRITE_MODE=stiff_only" in on
    assert "NOVEL_RESOLVER_RISKS=medium,high" in on
    assert "NUM_CTX=16384" in on
    # Same-shell on → off must restore caller values
    transition = subprocess.check_output(
        [
            "bash",
            "-c",
            f"""
set -euo pipefail
export NOVEL_VOICE_REWRITE=0
export NOVEL_TRANSLATE_MODE=
unset NOVEL_SKIP_POLISH NOVEL_SKIP_TAR NOVEL_VOICE_REWRITE_MODE NUM_CTX || true
export NOVEL_FAST_PROFILE=1
source "{helper}"
test "$NOVEL_SKIP_POLISH" = "1"
test "$NOVEL_VOICE_REWRITE_MODE" = "stiff_only"
export NOVEL_FAST_PROFILE=0
source "{helper}"
echo "REWRITE=$NOVEL_VOICE_REWRITE"
echo "MODE=${{NOVEL_VOICE_REWRITE_MODE-__UNSET__}}"
echo "MODE_EMPTY=${{NOVEL_TRANSLATE_MODE-__UNSET__}}"
echo "SKIP_POLISH=${{NOVEL_SKIP_POLISH-__UNSET__}}"
echo "SKIP_TAR=${{NOVEL_SKIP_TAR-__UNSET__}}"
echo "NUM_CTX=${{NUM_CTX-__UNSET__}}"
""",
        ],
        text=True,
    )
    assert "REWRITE=0" in transition
    assert "MODE=__UNSET__" in transition
    assert "SKIP_POLISH=__UNSET__" in transition
    assert "SKIP_TAR=__UNSET__" in transition
    assert "NUM_CTX=__UNSET__" in transition


def test_ab_report_rejects_missing_story_result(tmp_path: Path):
    from run_sbp_ab_deepread import cmd_report

    run_dir = tmp_path / "ab_missing_story"
    run_dir.mkdir()
    _write_complete_ab_fixture(run_dir, success=True, blocking=0, exit_code=0)
    # Drop second story from results — Codex false-approval case
    (run_dir / "results.json").write_text(
        json.dumps([{"story_id": SOLDIER, "exit_code": 0}]),
        encoding="utf-8",
    )

    class Args:
        pass

    args = Args()
    args.run_dir = str(run_dir)
    assert cmd_report(args) == 1
    rep = json.loads((run_dir / "AB_REPORT.json").read_text(encoding="utf-8"))
    assert rep["verdict"] == "insufficient_data"
    assert rep["completeness"]["stories_ok"] is False


def test_ab_report_rejects_duplicate_deepread_cells(tmp_path: Path):
    from run_sbp_ab_deepread import cmd_report

    run_dir = tmp_path / "ab_dup_deep"
    run_dir.mkdir()
    _write_complete_ab_fixture(run_dir, success=True, blocking=0, exit_code=0, winner="sbp")
    # Four copies of one cell instead of four unique (story, chapter)
    dups = [
        {
            "story_id": SOLDIER,
            "chapter": 1,
            "judge": {
                "winner": "sbp",
                "spine": {"naturalness": 5, "fidelity": 6, "register": 6},
                "sbp": {"naturalness": 8, "fidelity": 8, "register": 8},
            },
        }
        for _ in range(4)
    ]
    (run_dir / "deepread.json").write_text(
        json.dumps({"judgements": dups, "n": 4, "complete": True}),
        encoding="utf-8",
    )

    class Args:
        pass

    args = Args()
    args.run_dir = str(run_dir)
    assert cmd_report(args) == 1
    rep = json.loads((run_dir / "AB_REPORT.json").read_text(encoding="utf-8"))
    assert rep["verdict"] == "insufficient_data"
    assert rep["completeness"]["deepread_ok"] is False


def test_compare_rejects_missing_source_hash_and_analyzer(tmp_path: Path):
    from benchmark_sbp_quality import cmd_compare

    before = {
        "schema_version": "sbp_offline_v2",
        "story_id": SOLDIER,
        "from_chapter": 1,
        "to_chapter": 1,
        "is_simulation": False,
        "chapters": [{"chapter": 1, "blocking_n": 0, "en_dialogue_n": 0, "ok": True}],
        "chapter_ok_n": 1,
        "chapter_n": 1,
        "expected_chapter_n": 1,
        "fleet_safety_pass": False,
    }
    after = dict(before)
    bp = tmp_path / "before.json"
    ap = tmp_path / "after.json"
    bp.write_text(json.dumps(before), encoding="utf-8")
    ap.write_text(json.dumps(after), encoding="utf-8")

    class Args:
        pass

    args = Args()
    args.before = str(bp)
    args.after = str(ap)
    args.report = ""
    assert cmd_compare(args) == 1


def test_compare_accepts_same_source_different_output(tmp_path: Path):
    from benchmark_sbp_quality import cmd_compare

    analyzer = {
        "module": "benchmark_sbp_quality",
        "schema_version": "sbp_offline_v2",
        "soft_voice_pack_version": 47,
    }
    before = {
        "schema_version": "sbp_offline_v2",
        "story_id": SOLDIER,
        "from_chapter": 1,
        "to_chapter": 1,
        "source_corpus_hash": "srcAAA",
        "output_hash": "out111",
        "is_simulation": False,
        "analyzer": analyzer,
        "chapters": [{"chapter": 1, "blocking_n": 1, "en_dialogue_n": 0, "ok": False}],
        "chapter_ok_n": 0,
        "chapter_n": 1,
        "expected_chapter_n": 1,
        "fleet_safety_pass": False,
        "fleet_safety_legacy_pass": False,
        "label": "before",
    }
    after = dict(before)
    after["output_hash"] = "out222"  # polished changed — OK
    after["chapters"] = [{"chapter": 1, "blocking_n": 0, "en_dialogue_n": 0, "ok": True}]
    after["chapter_ok_n"] = 1
    after["fleet_safety_pass"] = True
    after["label"] = "after"
    bp = tmp_path / "before.json"
    ap = tmp_path / "after.json"
    bp.write_text(json.dumps(before), encoding="utf-8")
    ap.write_text(json.dumps(after), encoding="utf-8")

    class Args:
        pass

    args = Args()
    args.before = str(bp)
    args.after = str(ap)
    args.report = str(tmp_path / "report.json")
    assert cmd_compare(args) == 0


def test_compare_rejects_source_hash_mismatch(tmp_path: Path):
    from benchmark_sbp_quality import cmd_compare

    analyzer = {
        "module": "benchmark_sbp_quality",
        "schema_version": "sbp_offline_v2",
        "soft_voice_pack_version": 47,
    }
    before = {
        "schema_version": "sbp_offline_v2",
        "story_id": SOLDIER,
        "from_chapter": 1,
        "to_chapter": 1,
        "source_corpus_hash": "srcAAA",
        "output_hash": "out111",
        "is_simulation": True,
        "analyzer": analyzer,
        "chapters": [{"chapter": 1, "blocking_n": 0, "en_dialogue_n": 0, "ok": True}],
        "chapter_ok_n": 1,
        "chapter_n": 1,
        "expected_chapter_n": 1,
        "fleet_safety_pass": False,
    }
    after = dict(before)
    after["source_corpus_hash"] = "srcBBB"
    after["is_simulation"] = False
    bp = tmp_path / "before.json"
    ap = tmp_path / "after.json"
    bp.write_text(json.dumps(before), encoding="utf-8")
    ap.write_text(json.dumps(after), encoding="utf-8")

    class Args:
        pass

    args = Args()
    args.before = str(bp)
    args.after = str(ap)
    args.report = ""
    assert cmd_compare(args) == 1


def test_ab_report_rejects_winner_only_judge(tmp_path: Path):
    from run_sbp_ab_deepread import cmd_report

    run_dir = tmp_path / "ab_winner_only"
    run_dir.mkdir()
    _write_complete_ab_fixture(run_dir, success=True, blocking=0, exit_code=0, winner="sbp")
    data = json.loads((run_dir / "deepread.json").read_text(encoding="utf-8"))
    for row in data["judgements"]:
        row["judge"] = {"winner": "sbp"}  # missing scores — Codex false promotion
    (run_dir / "deepread.json").write_text(json.dumps(data), encoding="utf-8")

    class Args:
        pass

    args = Args()
    args.run_dir = str(run_dir)
    assert cmd_report(args) == 1
    rep = json.loads((run_dir / "AB_REPORT.json").read_text(encoding="utf-8"))
    assert rep["verdict"] == "insufficient_data"
    assert rep["completeness"]["judge_parse_errors"] > 0


def test_validate_judge_payload_rejects_bad_scores():
    from run_sbp_ab_deepread import validate_judge_payload

    good = {
        "winner": "sbp",
        "spine": {"naturalness": 5, "fidelity": 6, "register": 7},
        "sbp": {"naturalness": 8, "fidelity": 8, "register": 8},
    }
    assert validate_judge_payload(good)[0] is True
    assert validate_judge_payload({"winner": "sbp"})[0] is False
    assert validate_judge_payload({**good, "winner": "maybe"})[0] is False
    bad = {
        "winner": "tie",
        "spine": {"naturalness": True, "fidelity": 5, "register": 5},
        "sbp": {"naturalness": 5, "fidelity": 5, "register": 5},
    }
    assert validate_judge_payload(bad)[0] is False
    oom = {
        "winner": "tie",
        "spine": {"naturalness": 0, "fidelity": 5, "register": 5},
        "sbp": {"naturalness": 5, "fidelity": 5, "register": 5},
    }
    assert validate_judge_payload(oom)[0] is False


def test_compare_rejects_soft_voice_pack_mismatch(tmp_path: Path):
    from benchmark_sbp_quality import cmd_compare

    before = {
        "schema_version": "sbp_offline_v2",
        "story_id": SOLDIER,
        "from_chapter": 1,
        "to_chapter": 1,
        "source_corpus_hash": "srcAAA",
        "output_hash": "out111",
        "is_simulation": False,
        "analyzer": {
            "module": "benchmark_sbp_quality",
            "schema_version": "sbp_offline_v2",
            "soft_voice_pack_version": 47,
        },
        "chapters": [{"chapter": 1, "blocking_n": 0, "en_dialogue_n": 0, "ok": True}],
        "chapter_ok_n": 1,
        "chapter_n": 1,
        "expected_chapter_n": 1,
        "fleet_safety_pass": True,
    }
    after = dict(before)
    after["analyzer"] = {
        "module": "benchmark_sbp_quality",
        "schema_version": "sbp_offline_v2",
        "soft_voice_pack_version": 48,
    }
    bp = tmp_path / "before.json"
    ap = tmp_path / "after.json"
    bp.write_text(json.dumps(before), encoding="utf-8")
    ap.write_text(json.dumps(after), encoding="utf-8")

    class Args:
        pass

    args = Args()
    args.before = str(bp)
    args.after = str(ap)
    args.report = ""
    assert cmd_compare(args) == 1


def test_soft_edit_utilities_pass_story_id():
    """Source-level guard: DB-writing soft-edit helpers include story_id kwarg."""
    batch = (SCRIPT / "soft_edit_batch_pilot.py").read_text(encoding="utf-8")
    improve = (SCRIPT / "soft_edit_improve_loop.py").read_text(encoding="utf-8")
    assert "story_id=args.story_id" in batch
    assert "story_id=story_id" in improve
    assert "apply_post_polish_deterministic_fixes(polished, genre=args.genre)" not in batch
    assert "apply_post_polish_deterministic_fixes(text, genre=genre)" not in improve


def test_chapter_stem_parser_handles_ch0001_vi():
    from run_sbp_ab_deepread import _collect_artifacts

    # smoke: function importable; detailed path covered when artifacts exist
    assert callable(_collect_artifacts)
