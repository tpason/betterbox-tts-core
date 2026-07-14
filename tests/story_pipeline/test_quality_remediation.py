"""Tests for quality_remediation router."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "story_pipeline"))

from quality_remediation import route_repair_action  # noqa: E402


def test_term_alignment_routes_retranslate():
    assert route_repair_action(["term_alignment:hand_seal:'thế kí'"]) == "retranslate"


def test_repeated_content_routes_repolish():
    assert route_repair_action(["repeated_content"]) == "repolish"


def test_judge_mistranslation_routes_retranslate():
    assert route_repair_action(["judge:mistranslation"]) == "retranslate"


def test_judge_unnatural_routes_soft_edit():
    assert route_repair_action(["judge:unnatural"]) == "soft_edit"


def test_stiff_calque_routes_soft_edit():
    assert route_repair_action(["stiff_calque:các mày"]) == "soft_edit"


def test_en_title_leak_routes_soft_edit():
    assert route_repair_action(["en_title_leak:Manager"]) == "soft_edit"


def test_soft_plus_repeated_still_repolish():
    assert route_repair_action(["stiff_style:một cách", "repeated_content"]) == "repolish"


def test_soft_plus_retranslate_wins():
    assert route_repair_action(["stiff_calque:x", "golden:forbidden:'hồi phục'"]) == "retranslate"


def test_heavy_wrong_pronoun_routes_retranslate():
    assert route_repair_action(["wrong_pronoun:11"]) == "retranslate"


def test_light_wrong_pronoun_routes_repolish():
    assert route_repair_action(["wrong_pronoun:4"]) == "repolish"


def test_heavy_wrong_pronoun_loses_to_cjk():
    assert route_repair_action(["wrong_pronoun:4", "cjk_not_translated:12"]) == "retranslate"


def test_empty_issues_routes_retranslate():
    assert route_repair_action([]) == "retranslate"


def test_golden_forbidden_routes_retranslate():
    assert route_repair_action(["golden:forbidden:'hồi phục'"]) == "retranslate"


def test_chunk_qa_glossary_routes_retranslate():
    assert route_repair_action(["chunk_qa:glossary_error:wrong term"]) == "retranslate"


def test_dialogue_structure_drift_routes_retranslate():
    assert route_repair_action(["structure_drift:dialogue_lines:20/95"]) == "retranslate"


def test_paragraph_structure_drift_routes_repolish():
    assert route_repair_action(["structure_drift:paragraphs:3/12"]) == "repolish"


def test_request_soft_edit_does_not_enqueue():
    from quality_remediation import request_chapter_repair
    from unittest.mock import patch

    with patch(
        "quality_remediation.enqueue_soft_edit_chapter",
        return_value={
            "ok": True,
            "action": "soft_edit",
            "job_id": "j-soft",
            "overwrite": False,
            "message": "soft_edit_chapter_enqueued",
        },
    ) as mock_enq:
        out = request_chapter_repair("fake-id", ["stiff_calque:x", "en_title_leak:Manager"])
    assert out["action"] == "soft_edit"
    assert out.get("ok") is True
    assert out.get("overwrite") is False
    mock_enq.assert_called_once()
