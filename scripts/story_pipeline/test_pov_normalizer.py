#!/usr/bin/env python3
"""TP Q1 Track A — CPU tests for deterministic POV identity normalization (OFF-default)."""
from tp_p3_pov_normalizer import normalize_pov_identity, pov_normalize_enabled


def _run(segs, pov="Seo", single=True, enabled=True):
    return normalize_pov_identity(segs, pov, single_pov=single, enabled=enabled)


def test_off_by_default_returns_unchanged():
    segs = [{"line_id": "d1", "speaker": "protagonist", "addressee": "fox"}]
    r = normalize_pov_identity(segs, "Seo", enabled=False)
    assert r["segments"] == segs and r["changes"] == []


def test_flag_reader_off_by_default(monkeypatch):
    monkeypatch.delenv("POLISH_POV_NORMALIZE", raising=False)
    assert pov_normalize_enabled() is False
    monkeypatch.setenv("POLISH_POV_NORMALIZE", "1")
    assert pov_normalize_enabled() is True


def test_role_token_maps_to_verified_pov():
    segs = [{"line_id": "d1", "speaker": "protagonist", "addressee": "fox"}]
    s = _run(segs)["segments"][0]
    assert s["speaker"] == "Seo" and s["speaker_role_original"] == "protagonist" and s["pov_normalized"] is True
    assert s["addressee"] == "fox"          # addressee untouched


def test_variants_normalized():
    for role in ("the protagonist", "narrator", "MC", "main character", "Nhân vật chính"):
        s = _run([{"line_id": "d", "speaker": role}])["segments"][0]
        assert s["speaker"] == "Seo", role


def test_named_speaker_not_touched():
    segs = [{"line_id": "d1", "speaker": "Jeon", "addressee": "Seo"}]
    s = _run(segs)["segments"][0]
    assert s["speaker"] == "Jeon" and "pov_normalized" not in s


def test_no_mapping_without_verified_pov():
    # multi-POV / unknown POV → verified_pov None → leave role as-is (UNKNOWN stays)
    segs = [{"line_id": "d1", "speaker": "protagonist"}]
    r = normalize_pov_identity(segs, None, enabled=True)
    assert r["segments"][0]["speaker"] == "protagonist" and r["changes"] == []


def test_no_mapping_in_multi_pov():
    segs = [{"line_id": "d1", "speaker": "protagonist"}]
    r = _run(segs, single=False)
    assert r["segments"][0]["speaker"] == "protagonist" and r["changes"] == []


def test_does_not_create_addressee_self():
    segs = [{"line_id": "d1", "kind": "inner_thought", "speaker": "narrator", "addressee": ""}]
    s = _run(segs)["segments"][0]
    assert s["speaker"] == "Seo" and s["addressee"] == ""   # no SELF invented here
