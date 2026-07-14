"""Tests for quality_catchup learning loop."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = ROOT / "scripts" / "story_pipeline"
for p in (str(ROOT), str(SCRIPT_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from quality_catchup import (  # noqa: E402
    CatchupStore,
    build_catchup_prompt_block,
    is_contradictory_replacement,
    load_catchup,
    parse_term_drift,
    persist_quality_learnings,
    prune_contradictory_replacements,
    record_quality_issues,
    save_catchup,
)
from story_memory import StoryMemory, load_story_memory  # noqa: E402


def test_parse_term_drift() -> None:
    issue = "term/name drift: `Phép Thuật` (nên là Ma Thuật)"
    assert parse_term_drift(issue) == ("Phép Thuật", "Ma Thuật")


def test_blocks_regressor_inverted_learn() -> None:
    store = CatchupStore(story_id="x")
    store.add_replacement("Hồi Quy", "Trọng Sinh")
    assert "Hồi Quy" not in store.replacements
    store.replacements["Trọng Sinh"] = "Hồi Quy"
    assert prune_contradictory_replacements(store) == 0
    assert is_contradictory_replacement("Hồi Quy", "Trọng Sinh", store.replacements)


def test_record_register_drift_adds_replacements() -> None:
    store = CatchupStore(story_id="test-id")
    n = record_quality_issues(
        store,
        ["register drift western_fantasy: `ngươi` có vẻ cổ phong/tiên hiệp"],
        genre="western_fantasy",
        chapter_number=210,
    )
    assert n > 0
    assert store.replacements.get("ngươi") == "mày"
    assert any("ngươi" in r.get("rule", "") or "mày" in r.get("rule", "") for r in store.prompt_rules)


def test_persist_and_load_roundtrip(tmp_path: Path, monkeypatch) -> None:
    import story_memory as sm

    monkeypatch.setattr(sm, "DEFAULT_MEMORY_ROOT", tmp_path)
    monkeypatch.setattr(
        sm,
        "find_story_memory_dir",
        lambda **_: "",
    )

    sid = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
    n = persist_quality_learnings(
        story_id=sid,
        genre="western_fantasy",
        chapter_number=1,
        issues=["dialogue register: lời thoại có `bạn`, dễ là dấu máy dịch trong western fantasy"],
        corrections={"Phép Thuật": "Ma Thuật"},
    )
    assert n > 0
    store = load_catchup(story_id=sid)
    assert store.replacements.get("Phép Thuật") == "Ma Thuật"
    assert store.prompt_rules

    block = build_catchup_prompt_block(story_id=sid, genre="western_fantasy")
    assert "KHÔNG LẶP LẠI" in block
    assert "bạn" in block.lower() or "cậu" in block.lower()


def test_apply_catchup_merges_into_memory(tmp_path: Path, monkeypatch) -> None:
    import story_memory as sm

    monkeypatch.setattr(sm, "DEFAULT_MEMORY_ROOT", tmp_path)
    mem_dir = tmp_path / "story-1"
    mem_dir.mkdir()
    (mem_dir / "glossary.json").write_text("[]", encoding="utf-8")

    catchup_path = mem_dir / "quality_catchup.json"
    catchup_path.write_text(
        json.dumps({"replacements": {"ngươi": "mày"}, "prompt_rules": []}),
        encoding="utf-8",
    )

    memory = load_story_memory(story_memory_dir=str(mem_dir), story_id="story-1")
    assert memory.replacements.get("ngươi") == "mày"


def test_promote_hand_seal_to_glossary(tmp_path: Path, monkeypatch) -> None:
    import story_memory as sm

    monkeypatch.setattr(sm, "DEFAULT_MEMORY_ROOT", tmp_path)
    mem_dir = tmp_path / "story-1"
    mem_dir.mkdir()
    (mem_dir / "glossary.json").write_text(
        json.dumps([
            {"canonical_vi": "Ấn Quyết", "priority": True, "wrong_translations": []},
        ]),
        encoding="utf-8",
    )

    from quality_catchup import promote_learnings_to_glossary

    n = promote_learnings_to_glossary(
        story_id="story-1",
        story_memory_dir=str(mem_dir),
        genre="korean_cultivation",
        issues=["term_alignment:hand_seal:'thế kỷ'"],
    )
    assert n == 1
    saved = json.loads((mem_dir / "glossary.json").read_text(encoding="utf-8"))
    wrong = saved[0].get("wrong_translations") or []
    assert "thế kỷ" in wrong


def test_extract_golden_forbidden_pair() -> None:
    from quality_catchup import extract_glossary_pairs_from_issues

    pairs = extract_glossary_pairs_from_issues(["golden:forbidden:'Trọng Sinh'"])
    assert pairs.get("Trọng Sinh") == "Hồi Quy"


def test_save_catchup_atomic(tmp_path: Path) -> None:
    path = tmp_path / "quality_catchup.json"
    store = CatchupStore(story_id="x", path=path, replacements={"a": "b"})
    assert save_catchup(store) is True
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["replacements"]["a"] == "b"
