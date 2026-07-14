"""Tests for Regressor office context seeding."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "story_pipeline"))

from novel_translation.context import load_story_context  # noqa: E402
from regressor_office_context import (  # noqa: E402
    OFFICE_PROMPT_RULES,
    TERM_REPLACEMENTS,
    office_rules_in_learning_block,
    seed_regressor_office_learnings,
)


def test_seed_office_learnings(tmp_path: Path) -> None:
    mem = tmp_path / "mem"
    mem.mkdir()
    (mem / "quality_catchup.json").write_text(
        json.dumps({"version": 1, "replacements": {}, "prompt_rules": []}),
        encoding="utf-8",
    )
    out = seed_regressor_office_learnings(
        story_id="1a1af87a-e85e-476f-87b7-1aeac2dadb1d",
        slug="test",
        story_memory_dir=mem,
    )
    assert out["ok"] is True
    data = json.loads((mem / "quality_catchup.json").read_text(encoding="utf-8"))
    rules = [r["rule"] for r in data["prompt_rules"]]
    assert any("Jeon Myeong-hoon" in r for r in rules)
    assert data["replacements"].get("Thế Giới Võ Thuật") == "Võ Lâm"


def test_office_rules_in_context(tmp_path: Path) -> None:
    mem = tmp_path / "mem2"
    mem.mkdir()
    (mem / "characters.json").write_text("[]", encoding="utf-8")
    seed_regressor_office_learnings(
        story_id="sid",
        slug="slug",
        story_memory_dir=mem,
    )
    ctx = load_story_context("sid", "slug", "korean_cultivation", memory_dir=mem)
    assert office_rules_in_learning_block(ctx)
    assert any(
        e.target_vi == TERM_REPLACEMENTS["Hạ Cánh"]
        for e in ctx.glossary
        if e.source == "Hạ Cánh"
    )


def test_drop_violations_fixed_in_lines() -> None:
    from novel_translation.qa import QAReport, Violation, drop_violations_fixed_in_lines

    report = QAReport(chunk_id="c1")
    report.violations.append(
        Violation(
            type="pronoun_error",
            line_id="l1",
            current="cô ta",
            expected="anh ta",
            reason="fixed",
            confidence=0.8,
            patch_risk="low",
        )
    )
    lines = [{"line_id": "l1", "text_vi": "Anh ta đi vào phòng."}]
    drop_violations_fixed_in_lines(report, lines)
    assert len(report.violations) == 0
