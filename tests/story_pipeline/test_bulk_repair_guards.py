"""Guards: bulk mode must not wipe polished chapters via auto-retranslate."""
from __future__ import annotations

import importlib.util
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[2]
VERIFY = ROOT / "scripts/story_pipeline/regressor_auto_verify.py"
REMED = ROOT / "scripts/story_pipeline/quality_remediation.py"


def _load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def test_verify_bulk_blocks_auto_repair(monkeypatch):
    mod = _load(VERIFY, "regressor_auto_verify")
    monkeypatch.setenv("BULK_MODE", "1")
    monkeypatch.delenv("VERIFY_FORCE_REPAIR", raising=False)
    assert mod._bulk_mode_blocks_auto_repair() is True


def test_verify_force_allows_repair(monkeypatch):
    mod = _load(VERIFY, "regressor_auto_verify")
    monkeypatch.setenv("BULK_MODE", "1")
    monkeypatch.setenv("VERIFY_FORCE_REPAIR", "1")
    assert mod._bulk_mode_blocks_auto_repair() is False


def test_request_chapter_repair_blocked_in_bulk(monkeypatch):
    mod = _load(REMED, "quality_remediation")
    monkeypatch.setenv("BULK_MODE", "1")
    monkeypatch.delenv("FORCE_QUALITY_REPAIR", raising=False)
    monkeypatch.setattr(mod, "repo", MagicMock())
    out = mod.request_chapter_repair("fake-id", ["judge:mistranslation"])
    assert out.get("ok") is False
    assert out.get("error") == "bulk_mode_blocks_retranslate_wipe"
    mod.repo.request_quality_repair.assert_not_called()


def test_request_chapter_repair_allowed_with_force(monkeypatch):
    mod = _load(REMED, "quality_remediation")
    monkeypatch.setenv("BULK_MODE", "1")
    monkeypatch.setenv("FORCE_QUALITY_REPAIR", "1")
    mock_repo = MagicMock()
    mock_repo.request_quality_repair.return_value = {"ok": True, "action": "retranslate"}
    monkeypatch.setattr(mod, "repo", mock_repo)
    monkeypatch.setattr(mod, "_chapter_has_translation", lambda _cid: True)
    out = mod.request_chapter_repair("fake-id", ["judge:mistranslation"])
    assert out.get("ok") is True
    mock_repo.request_quality_repair.assert_called_once()


def test_bulk_guard_uses_target_story_metadata(monkeypatch):
    mod = _load(REMED, "quality_remediation")
    monkeypatch.delenv("BULK_MODE", raising=False)
    monkeypatch.delenv("FORCE_QUALITY_REPAIR", raising=False)
    mock_repo = MagicMock()
    mock_repo.get_story_by_id.return_value = {"metadata": {"quality_pilot_status": "bulk"}}
    monkeypatch.setattr(mod, "repo", mock_repo)
    assert mod._bulk_mode_blocks_repair(story_id="other-story-uuid") is True
    mock_repo.get_story_by_id.assert_called_once_with("other-story-uuid")


def test_bulk_guard_allows_non_bulk_story(monkeypatch):
    mod = _load(REMED, "quality_remediation")
    monkeypatch.delenv("BULK_MODE", raising=False)
    monkeypatch.delenv("FORCE_QUALITY_REPAIR", raising=False)
    mock_repo = MagicMock()
    mock_repo.get_story_by_id.return_value = {"metadata": {"quality_pilot_status": "pilot"}}
    monkeypatch.setattr(mod, "repo", mock_repo)
    assert mod._bulk_mode_blocks_repair(story_id="pilot-story") is False
