"""Tests for seed glossary merge into story memory."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = ROOT / "scripts" / "story_pipeline"
sys.path.insert(0, str(SCRIPT_DIR))

from story_memory import load_story_memory, merge_priority_seed_glossary, persist_story_glossary


def test_merge_adds_hand_seal_from_seed(tmp_path: Path) -> None:
    mem_dir = tmp_path / "story-memory"
    mem_dir.mkdir()
    (mem_dir / "glossary.json").write_text(
        json.dumps([
            {"canonical_vi": "Hồi Quy", "priority": True, "wrong_translations": ["Trọng Sinh"]},
        ]),
        encoding="utf-8",
    )
    memory = load_story_memory(story_memory_dir=str(mem_dir))
    memory, added = merge_priority_seed_glossary(memory, "korean_cultivation")
    assert added >= 1
    canonicals = {str(i.get("canonical_vi")) for i in memory.glossary}
    assert "Ấn Quyết" in canonicals
    assert persist_story_glossary(memory)
    saved = json.loads((mem_dir / "glossary.json").read_text(encoding="utf-8"))
    assert any(i.get("canonical_vi") == "Ấn Quyết" for i in saved)
