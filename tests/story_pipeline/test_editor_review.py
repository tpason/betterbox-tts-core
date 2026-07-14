"""Tests for structured editor review verdict escalation."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = ROOT / "scripts" / "story_pipeline"
sys.path.insert(0, str(SCRIPT_DIR))

from editor_review import (
    DimensionScore,
    derive_verdicts,
    dimension_verdict,
    evaluate_scorecard_gate,
    verdict_to_repair_action,
)
from quality_remediation import route_repair_action


def test_dimension_verdict_thresholds():
    assert dimension_verdict(85) == "pass"
    assert dimension_verdict(70) == "warning"
    assert dimension_verdict(50) == "fail"


def test_critical_dimension_fail_escalates_retranslate():
    dims = [
        DimensionScore("faithfulness", 45, "thiếu ý"),
        DimensionScore("terminology", 90, "ok"),
        DimensionScore("pronoun_register", 90, "ok"),
        DimensionScore("naturalness", 90, "ok"),
        DimensionScore("completeness", 90, "ok"),
        DimensionScore("dialogue", 90, "ok"),
        DimensionScore("tts_readiness", 90, "ok"),
    ]
    gate = evaluate_scorecard_gate(dims)
    assert "retranslate" in gate
    final, _ = derive_verdicts("accept", dims, [])
    assert final == "retranslate"


def test_polish_on_warning_dimensions():
    dims = [
        DimensionScore("faithfulness", 85, "ok"),
        DimensionScore("terminology", 90, "ok"),
        DimensionScore("pronoun_register", 90, "ok"),
        DimensionScore("naturalness", 65, "cứng"),
        DimensionScore("completeness", 90, "ok"),
        DimensionScore("dialogue", 90, "ok"),
        DimensionScore("tts_readiness", 90, "ok"),
    ]
    final, reason = derive_verdicts("accept", dims, [])
    assert final == "polish"
    assert reason


def test_verdict_routes_to_repair_action():
    assert verdict_to_repair_action("retranslate") == "retranslate"
    assert verdict_to_repair_action("polish") == "repolish"
    assert route_repair_action(["editor:retranslate"]) == "retranslate"
    assert route_repair_action(["editor:polish"]) == "repolish"
    # Editor retranslate must win over co-occurring repolish-only issues
    assert route_repair_action(["judge:unnatural", "editor:retranslate"]) == "retranslate"


def test_parse_review_json_after_think_block():
    from editor_review import _parse_review_json

    raw = "reasoning here\n" + '{"dimensions": [], "issues": [], "summary": "ok"}'
    data = _parse_review_json(raw)
    assert data.get("summary") == "ok"


def test_missing_dimensions_do_not_silently_pass():
    partial = [
        DimensionScore("faithfulness", 90, "ok"),
        DimensionScore("terminology", 90, "ok"),
        DimensionScore("pronoun_register", 65, "(not scored by model — incomplete scorecard)"),
        DimensionScore("naturalness", 65, "(not scored by model — incomplete scorecard)"),
        DimensionScore("completeness", 90, "ok"),
        DimensionScore("dialogue", 65, "(not scored by model — incomplete scorecard)"),
        DimensionScore("tts_readiness", 65, "(not scored by model — incomplete scorecard)"),
    ]
    final, reason = derive_verdicts("accept", partial, [])
    assert final == "polish"
    assert reason

    critical_missing = [
        DimensionScore("faithfulness", 90, "ok"),
        DimensionScore("terminology", 90, "ok"),
        DimensionScore("pronoun_register", 90, "ok"),
        DimensionScore("naturalness", 90, "ok"),
        DimensionScore("completeness", 55, "(not scored by model — incomplete scorecard)"),
        DimensionScore("dialogue", 90, "ok"),
        DimensionScore("tts_readiness", 90, "ok"),
    ]
    final2, _ = derive_verdicts("accept", critical_missing, [])
    assert final2 == "retranslate"
