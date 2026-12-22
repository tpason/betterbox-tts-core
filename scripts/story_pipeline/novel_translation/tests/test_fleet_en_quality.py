"""Fleet EN quality gate tests (Codex-required before matrix)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[4]
SCRIPT = ROOT / "scripts" / "story_pipeline"
for p in (str(ROOT), str(SCRIPT)):
    if p not in sys.path:
        sys.path.insert(0, p)

from fleet_en_quality import (  # noqa: E402
    DEFAULT_FLOORS,
    SCORE_KEYS_V2,
    assert_no_live_fallback,
    blind_label_mapping,
    canary_allow_commit,
    canary_phase1_passed,
    classify_cell_strata,
    context_bundle_sha256,
    counterbalance_generate_order,
    dual_presentation_orders,
    evaluate_dual_order_cell,
    floors_pass_minima,
    load_context_snapshot,
    matrix_cells_complete,
    score_minima,
    strata_preflight,
    unblind_judge,
    unblind_winner,
    validate_judge_payload_v2,
    write_context_snapshot,
)


def _scores(**kwargs: float) -> dict:
    base = {
        "naturalness": 8.0,
        "fidelity": 8.5,
        "register": 8.0,
        "author_voice": 7.5,
        "anti_literal": 7.5,
    }
    base.update(kwargs)
    return base


def test_blind_mapping_and_unblind_swap():
    m = blind_label_mapping("fast", "spine", swap=False)
    assert m == {"A": "fast", "B": "spine"}
    assert unblind_winner("A", m) == "fast"
    assert unblind_winner("B", m) == "spine"
    assert unblind_winner("tie", m) == "tie"

    m2 = blind_label_mapping("fast", "spine", swap=True)
    assert m2 == {"A": "spine", "B": "fast"}
    blind = {
        "winner": "A",
        "A": _scores(naturalness=9),
        "B": _scores(naturalness=6),
    }
    ub = unblind_judge(blind, m2)
    assert ub["winner"] == "spine"
    assert ub["spine"]["naturalness"] == 9
    assert ub["fast"]["naturalness"] == 6


def test_validate_judge_payload_v2_requires_new_dims():
    good = {
        "winner": "fast",
        "fast": _scores(),
        "spine": _scores(),
    }
    assert validate_judge_payload_v2(good)[0] is True
    bad = {
        "winner": "fast",
        "fast": {"naturalness": 8, "fidelity": 8, "register": 8},
        "spine": _scores(),
    }
    assert validate_judge_payload_v2(bad)[0] is False


def test_dual_order_minima_and_floor_fail():
    m0, _ = dual_presentation_orders()[0]
    m1, _ = dual_presentation_orders()[1]
    # Already profile-keyed orders (simulate post-unblind)
    j1 = {"winner": "fast", "fast": _scores(register=7.4), "spine": _scores()}
    j2 = {"winner": "fast", "fast": _scores(register=7.8), "spine": _scores()}
    # Blind form for order feeds
    b1 = {
        "winner": "A",
        "A": _scores(register=7.4),
        "B": _scores(),
    }
    b2 = {
        "winner": "A",  # swap mapping: A=spine
        "A": _scores(),
        "B": _scores(register=7.8),
    }
    # Use profile-keyed path
    cell = evaluate_dual_order_cell([j1, j2], [m0, m0])
    assert cell.minima["fast"]["register"] == 7.4
    assert not cell.pass_floors
    assert any("floor_fast_register" in f for f in cell.fails)

    # Both above floor → pass (and winners agree)
    j1b = {"winner": "tie", "fast": _scores(), "spine": _scores()}
    j2b = {"winner": "tie", "fast": _scores(), "spine": _scores()}
    cell2 = evaluate_dual_order_cell([j1b, j2b], [m0, m0])
    assert cell2.pass_floors


def test_dual_order_winner_flip_fails():
    m0 = blind_label_mapping("fast", "spine")
    j1 = {"winner": "fast", "fast": _scores(), "spine": _scores(naturalness=6)}
    j2 = {"winner": "spine", "fast": _scores(naturalness=6), "spine": _scores()}
    cell = evaluate_dual_order_cell([j1, j2], [m0, m0])
    assert not cell.pass_floors
    assert "material_disagreement" in cell.fails


def test_dual_order_dim_disagreement_fails():
    m0 = blind_label_mapping("fast", "spine")
    j1 = {"winner": "tie", "fast": _scores(naturalness=9), "spine": _scores()}
    j2 = {"winner": "tie", "fast": _scores(naturalness=7.5), "spine": _scores()}
    # delta 1.5 >= 1.0
    cell = evaluate_dual_order_cell([j1, j2], [m0, m0])
    assert not cell.pass_floors
    assert "material_disagreement" in cell.fails


def test_invalid_order_fails_closed():
    m0 = blind_label_mapping("fast", "spine")
    cell = evaluate_dual_order_cell([{"winner": "tie"}], [m0, m0])
    assert not cell.pass_floors
    assert "need_exactly_two_orders" in cell.fails

    cell2 = evaluate_dual_order_cell(
        [{"winner": "nope", "A": _scores(), "B": _scores()}, {"winner": "A", "A": _scores(), "B": _scores()}],
        [m0, m0],
    )
    assert not cell2.pass_floors


def test_snapshot_hash_tamper_and_no_live_fallback(tmp_path: Path):
    bundle = {
        "story_id": "s1",
        "contract": {"pairs": [{"speaker": "A", "addressee": "B", "self": "anh", "you": "em"}]},
        "char_map": "FULL MAP TEXT",
        "author_voice": "dry wit",
        "memory": {"glossary": []},
    }
    write_context_snapshot(
        tmp_path, story_id="s1", chapter=1, raw_text="Hello world", context_bundle=bundle
    )
    raw, loaded, hashes = load_context_snapshot(tmp_path, story_id="s1", chapter=1)
    assert raw == "Hello world"
    assert loaded["char_map"] == "FULL MAP TEXT"
    assert hashes["context_bundle_sha256"] == context_bundle_sha256(bundle)

    # Missing hashes.json fails closed
    hashes_path = tmp_path / "snapshot" / "s1" / "ch0001" / "hashes.json"
    hashes_bak = hashes_path.read_text(encoding="utf-8")
    hashes_path.unlink()
    with pytest.raises(FileNotFoundError, match="hashes_missing"):
        load_context_snapshot(tmp_path, story_id="s1", chapter=1)
    hashes_path.write_text(hashes_bak, encoding="utf-8")

    # Tamper raw
    paths_raw = tmp_path / "snapshot" / "s1" / "ch0001" / "raw_en.txt"
    paths_raw.write_text("tampered", encoding="utf-8")
    with pytest.raises(ValueError, match="raw_hash_mismatch"):
        load_context_snapshot(tmp_path, story_id="s1", chapter=1)

    assert_no_live_fallback(snapshot_mode=True, used_live=False)
    with pytest.raises(RuntimeError, match="live_fallback"):
        assert_no_live_fallback(snapshot_mode=True, used_live=True)
    with pytest.raises(ValueError, match="forbids_live_fallback"):
        load_context_snapshot(tmp_path, story_id="s1", chapter=1, allow_live_fallback=True)


def test_resolve_vi_rejects_en_and_empty(tmp_path: Path):
    from fleet_en_quality import resolve_vi_artifact_path

    cell = tmp_path / "fast"
    cell.mkdir()
    en = cell / "ch0001.en.txt"
    en.write_text("English source", encoding="utf-8")
    with pytest.raises(FileNotFoundError):
        resolve_vi_artifact_path(tmp_path, "fast", 1)
    vi = cell / "ch0001.vi.txt"
    vi.write_text("", encoding="utf-8")
    with pytest.raises(ValueError, match="vi_empty"):
        resolve_vi_artifact_path(tmp_path, "fast", 1)
    vi.write_text("Xin chào", encoding="utf-8")
    assert resolve_vi_artifact_path(tmp_path, "fast", 1) == vi


def test_canary_gate_cli_never_authorizes(tmp_path: Path):
    from run_fleet_en_verify import cmd_canary_gate

    class Args:
        det_blockers = 0
        deepread_pass = 1
        completeness = 1
        source_sha_expected = "a"
        source_sha_now = "a"
        context_sha_expected = "b"
        context_sha_now = "b"
        already_wrote = False

    assert cmd_canary_gate(Args()) == 1


def test_matrix_completeness_and_counterbalance():
    stories = ["s1", "s2"]
    chapters = {"s1": [1, 7], "s2": [3]}
    present = [
        ("s1", 1, "fast"),
        ("s1", 1, "spine"),
        ("s1", 7, "fast"),
        ("s1", 7, "spine"),
        ("s2", 3, "fast"),
        ("s2", 3, "spine"),
    ]
    assert matrix_cells_complete(present, stories=stories, chapters_by_story=chapters)
    assert not matrix_cells_complete(present[:-1], stories=stories, chapters_by_story=chapters)

    assert counterbalance_generate_order(0) == ["fast", "spine"]
    assert counterbalance_generate_order(1) == ["spine", "fast"]


def test_strata_preflight_requires_all():
    tags = [
        {"dialogue_known_pairs", "contract_rich", "length_long"},
        {"dialogue_unknown_pairs", "contract_sparse", "length_short"},
        {"narration_heavy", "action", "idiom_literal_risk"},
    ]
    ok = strata_preflight(tags)
    assert ok["ok"] is True

    bad = strata_preflight([{"narration_heavy"}])
    assert bad["ok"] is False
    assert "dialogue_known_pairs" in bad["missing"]


def test_classify_cell_strata_signals():
    raw = (
        'He said: "Piece of cake," then charged with the blade. '
        + ("Narration continues. " * 200)
    )
    tags = classify_cell_strata(
        raw_text=raw, known_pair_count=2, contract_pair_count=2, long_chars=100
    )
    assert "dialogue_known_pairs" in tags
    assert "action" in tags
    assert "idiom_literal_risk" in tags
    assert "contract_rich" in tags
    assert "length_long" in tags


def test_canary_no_write_until_gates_pass():
    assert canary_phase1_passed(det_blockers=1, deepread_cell_pass=True, completeness=True) is False
    assert canary_phase1_passed(det_blockers=0, deepread_cell_pass=True, completeness=True) is True

    gate = canary_allow_commit(
        phase1_ok=False,
        source_sha_expected="a",
        source_sha_now="a",
        context_sha_expected="b",
        context_sha_now="b",
    )
    assert gate.allowed is False
    assert gate.reason == "phase1_not_passed"

    gate2 = canary_allow_commit(
        phase1_ok=True,
        source_sha_expected="a",
        source_sha_now="a",
        context_sha_expected="b",
        context_sha_now="c",
    )
    assert gate2.allowed is False
    assert gate2.reason == "context_bundle_hash_mismatch"

    gate3 = canary_allow_commit(
        phase1_ok=True,
        source_sha_expected="a",
        source_sha_now="a",
        context_sha_expected="b",
        context_sha_now="b",
    )
    assert gate3.allowed is True

    gate4 = canary_allow_commit(
        phase1_ok=True,
        source_sha_expected="a",
        source_sha_now="a",
        context_sha_expected="b",
        context_sha_now="b",
        already_wrote=True,
    )
    assert gate4.allowed is False


def test_floors_pass_minima_helper():
    minima = {
        "fast": {k: 9.0 for k in SCORE_KEYS_V2},
        "spine": {k: 9.0 for k in SCORE_KEYS_V2},
    }
    assert floors_pass_minima(minima, profiles=("fast", "spine")) == []
    minima["fast"]["fidelity"] = 7.0
    fails = floors_pass_minima(minima, profiles=("fast", "spine"), floors=DEFAULT_FLOORS)
    assert any("fidelity" in f for f in fails)


def test_score_minima_across_orders():
    j1 = {"fast": _scores(naturalness=8), "spine": _scores(naturalness=9)}
    j2 = {"fast": _scores(naturalness=7.5), "spine": _scores(naturalness=8.5)}
    m = score_minima([j1, j2], profiles=("fast", "spine"))
    assert m["fast"]["naturalness"] == 7.5
    assert m["spine"]["naturalness"] == 8.5
