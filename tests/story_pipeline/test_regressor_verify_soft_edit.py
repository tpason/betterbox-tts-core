"""regressor_auto_verify soft_edit must not claim ok=True without work."""
from __future__ import annotations

import importlib.util
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
VERIFY = ROOT / "scripts/story_pipeline/regressor_auto_verify.py"


def _load():
    spec = importlib.util.spec_from_file_location("regressor_auto_verify", VERIFY)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def test_verify_soft_edit_records_not_ok():
    mod = _load()
    fake_result = SimpleNamespace(
        passed=False,
        blocking=["stiff_calque:các mày"],
        warnings=[],
    )
    row = {
        "chapter_number": 1,
        "chapter_id": "ch-uuid",
        "polished_text_content": "các mày hãy im lặng " * 20,
    }
    with (
        patch.object(mod, "audit_chapter_row", return_value=fake_result),
        patch.object(mod, "persist_audit_result"),
        patch.object(mod, "apply_chapter_quality_learning"),
        patch.object(mod, "route_repair_action", return_value="soft_edit"),
        patch.object(
            mod,
            "request_chapter_repair",
            return_value={
                "ok": True,
                "action": "soft_edit",
                "job_id": "soft-job-1",
                "overwrite": False,
                "message": "soft_edit_chapter_enqueued",
            },
        ) as mock_repair,
    ):
        record = mod.verify_chapter(
            row,
            genre="korean_cultivation",
            char_map_path="",
            slug="regressor",
            ollama_url="http://127.0.0.1:11434",
            judge_sample=0,
            auto_repair=True,
            pilot_mode=True,
        )
    assert record["action"] == "soft_edit:enqueued"
    assert record["repair"]["ok"] is True
    assert record["repair"]["action"] == "soft_edit"
    assert record["repair"].get("overwrite") is False
    mock_repair.assert_called_once()
