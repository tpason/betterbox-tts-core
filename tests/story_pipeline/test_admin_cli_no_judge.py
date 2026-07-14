"""Admin CLI --no-judge must disable Tier 3 editor and arc review by default."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from scripts.story_pipeline import admin_pipeline_cli as cli  # noqa: E402


def _audit_args(**overrides) -> argparse.Namespace:
    base = {
        "story_id": "story-test",
        "from_chapter": 0,
        "to_chapter": 0,
        "only_needing_audit": False,
        "limit": 0,
        "judge_sample": 5,
        "no_judge": False,
        "repair": False,
        "backfill_priority": False,
        "dry_run": True,
        "ollama_url": "http://127.0.0.1:11434",
        "judge_model": "qwen3:14b",
        "editor_review": "",
        "editor_model": "",
        "arc_review": "",
        "arc_window": 0,
        "json": False,
    }
    base.update(overrides)
    return argparse.Namespace(**base)


def test_admin_audit_no_judge_disables_editor_and_arc():
    with patch("scripts.story_pipeline.quality_audit.audit_story_range") as mock:
        mock.return_value = {"audited": 0, "passed": 0, "failed": 0, "repaired": 0}
        cli.cmd_audit(_audit_args(no_judge=True))
        kwargs = mock.call_args.kwargs
        assert kwargs["judge_sample"] == 0
        assert kwargs["editor_review_mode"] == "off"
        assert kwargs["arc_review_mode"] == "off"


def test_admin_repair_no_judge_disables_editor_and_arc():
    with patch("scripts.story_pipeline.quality_audit.audit_story_range") as mock:
        mock.return_value = {"audited": 0, "passed": 0, "failed": 0, "repaired": 0}
        cli.cmd_repair(_audit_args(no_judge=True))
        kwargs = mock.call_args.kwargs
        assert kwargs["judge_sample"] == 0
        assert kwargs["editor_review_mode"] == "off"
        assert kwargs["arc_review_mode"] == "off"


def test_admin_audit_explicit_editor_override_with_no_judge():
    with patch("scripts.story_pipeline.quality_audit.audit_story_range") as mock:
        mock.return_value = {"audited": 0, "passed": 0, "failed": 0, "repaired": 0}
        cli.cmd_audit(_audit_args(no_judge=True, editor_review="always"))
        kwargs = mock.call_args.kwargs
        assert kwargs["editor_review_mode"] == "always"


def test_admin_backfill_priority_no_judge_skips_llm_tiers():
    with patch("scripts.story_pipeline.quality_audit.audit_story_range") as mock:
        mock.return_value = {"audited": 0, "passed": 0, "failed": 0, "repaired": 0}
        cli.cmd_audit(_audit_args(backfill_priority=True, no_judge=True))
        kwargs = mock.call_args.kwargs
        assert kwargs["tiers"] == (0, 1)
        assert kwargs["judge_sample"] == 0
        assert kwargs["editor_review_mode"] == "off"
        assert kwargs["arc_review_mode"] == "off"
