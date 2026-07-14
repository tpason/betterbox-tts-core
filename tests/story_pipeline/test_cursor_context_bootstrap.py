"""Tests for cursor_context_bootstrap import merge."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = ROOT / "scripts" / "story_pipeline"
for p in (str(ROOT), str(SCRIPT_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from cursor_context_bootstrap import bootstrap_schema, import_bootstrap_payload  # noqa: E402


def test_bootstrap_schema_has_required_keys():
    schema = bootstrap_schema()
    assert "char_map_content" in schema
    assert "glossary_additions" in schema
    assert "catchup" in schema


def test_merge_char_map_append_supplement():
    from cursor_context_bootstrap import _merge_char_map_content

    existing = "### Hero\n- Giới tính: nam\n" + ("- line\n" * 50)
    incoming = "## Short pronoun matrix\n- use anh/cậu"
    merged, mode = _merge_char_map_content(existing, incoming)
    assert mode == "append_supplement"
    assert "### Hero" in merged
    assert "Bootstrap supplement" in merged
    assert incoming in merged


def test_import_bootstrap_payload_dry_run():
    payload = {
        "char_map_content": "## Thể loại: Tu tiên Hàn\n\n- Enkrid: nam, anh ta",
        "glossary_additions": [
            {
                "canonical_vi": "Hồi Quy",
                "source_terms": ["Regression"],
                "wrong_translations": ["Trọng Sinh"],
                "priority": True,
            }
        ],
        "catchup": {
            "prompt_rules": ["Không dùng Trọng Sinh cho regressor."],
            "replacements": {"Trọng Sinh": "Hồi Quy"},
        },
        "story_bible": "# Arc 1\nOffice scene.",
    }
    fake_story = {
        "id": "1a1af87a-e85e-476f-87b7-1aeac2dadb1d",
        "title": "Test",
        "metadata": {"slug": "regressor-test", "genre": "korean_cultivation"},
    }
    with patch("cursor_context_bootstrap._story", return_value=fake_story), patch(
        "cursor_context_bootstrap.repo.update_story_metadata"
    ) as mock_meta, patch("cursor_context_bootstrap.save_catchup", return_value=True), patch(
        "cursor_context_bootstrap.persist_story_glossary", return_value=True
    ), patch(
        "cursor_context_bootstrap._ensure_memory_dir", return_value="/tmp/fake-memory"
    ), patch(
        "cursor_context_bootstrap.load_story_memory"
    ) as mock_load:
        from story_memory import StoryMemory

        mem = StoryMemory(directory=Path("/tmp/fake-memory"), story_id=fake_story["id"], slug="regressor-test")
        mock_load.return_value = mem
        result = import_bootstrap_payload(
            story_id=fake_story["id"],
            payload=payload,
            dry_run=True,
        )
    assert result["ok"] is True
    assert result["char_map_updated"] is True
    assert result["glossary_added"] == 1
    assert result["catchup_replacements"] >= 1
    mock_meta.assert_not_called()


def test_schema_json_serializable():
    json.dumps(bootstrap_schema(), ensure_ascii=False)


def test_audit_reports_char_map_rich():
    from cursor_context_bootstrap import audit_context_override_risks

    fake = {
        "title": "T",
        "metadata": {"char_map_content": "### A\n" + "- x\n" * 400, "slug": "s"},
    }
    from unittest.mock import patch

    with patch("cursor_context_bootstrap._story", return_value=fake):
        report = audit_context_override_risks("uuid")
    assert report["char_map_rich"] is True
    assert any(f["area"] == "extract_char_map" for f in report["findings"])
