"""Smoke tests for regressor auto-supervisor helpers."""
from __future__ import annotations

import importlib.util
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[2]
MODULE = ROOT / "scripts/story_pipeline/regressor_auto_supervisor.py"
PILOT_MODULE = ROOT / "scripts/story_pipeline/regressor_quality_pilot.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("regressor_auto_supervisor", MODULE)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def _load_pilot():
    spec = importlib.util.spec_from_file_location("regressor_quality_pilot", PILOT_MODULE)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def test_log_dir_and_state_path(monkeypatch, tmp_path):
    mod = _load_module()
    monkeypatch.setenv("LOG_DIR", str(tmp_path))
    assert mod._log_dir() == tmp_path
    assert mod._state_path() == tmp_path / "auto_supervisor_state.json"


def test_is_bulk_mode_from_env(monkeypatch):
    mod = _load_module()
    monkeypatch.delenv("BULK_MODE", raising=False)
    monkeypatch.setattr(mod, "repo", MagicMock(get_story_by_id=lambda _id: {"metadata": {}}))
    monkeypatch.setattr(mod, "_stage_bounds", lambda: (11, 12))
    assert mod._is_bulk_mode() is False
    monkeypatch.setenv("BULK_MODE", "1")
    assert mod._is_bulk_mode() is True


def test_is_bulk_mode_from_metadata(monkeypatch):
    mod = _load_module()
    monkeypatch.delenv("BULK_MODE", raising=False)
    monkeypatch.setattr(
        mod,
        "repo",
        MagicMock(get_story_by_id=lambda _id: {"metadata": {"quality_pilot_status": "bulk"}}),
    )
    assert mod._is_bulk_mode() is True


def test_maybe_auto_repair_skips_when_bulk_and_worker_running(monkeypatch):
    mod = _load_module()
    monkeypatch.setattr(mod, "_is_bulk_mode", lambda *a, **k: True)
    monkeypatch.setattr(mod, "_process_running", lambda: True)
    monkeypatch.setattr(mod, "_run_learn_improve", lambda *a, **k: (_ for _ in ()).throw(AssertionError("learn")))
    monkeypatch.setattr(mod, "_run_verify_apply", lambda *a, **k: (_ for _ in ()).throw(AssertionError("verify")))
    assert mod._maybe_auto_repair(11, 835, "http://x", {"pending": 5, "running": 0}, {}, enabled=True) is False


def test_pilot_is_bulk_mode_span(monkeypatch):
    pilot = _load_pilot()
    monkeypatch.delenv("BULK_MODE", raising=False)
    monkeypatch.setattr(pilot, "_story", lambda: {"metadata": {"quality_pilot_from": 11, "quality_pilot_to": 835}})
    assert pilot._is_bulk_mode(11, 835) is True
    assert pilot._is_bulk_mode(11, 12) is False

