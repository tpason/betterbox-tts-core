#!/usr/bin/env python3
"""TP P1-Beta.3 Track B — CPU tests for the POV/continuity binding validator (OFF-default)."""
from tp_p3_binding_validator import validate_segments, binding_validator_enabled

POV = "Seo"
POV_NAMES = {"seo", "deputy manager seo"}
CAND = {"deputy manager seo": "Seo", "seo": "Seo", "section chief jeon": "Jeon", "jeon": "Jeon"}


def _run(segs, enabled=True):
    return validate_segments(segs, POV_NAMES, POV, CAND, enabled=enabled)


def test_off_by_default_returns_unchanged():
    segs = [{"line_id": "d1", "kind": "inner_thought", "text": "'I should run.'", "speaker": "", "addressee": ""}]
    r = validate_segments(segs, POV_NAMES, POV, CAND, enabled=False)
    assert r["segments"] == segs and r["changes"] == []


def test_flag_reader_off_by_default(monkeypatch):
    monkeypatch.delenv("POLISH_BINDING_VALIDATOR", raising=False)
    assert binding_validator_enabled() is False
    monkeypatch.setenv("POLISH_BINDING_VALIDATOR", "1")
    assert binding_validator_enabled() is True


def test_pov_inner_thought_binds_to_pov_without_addressee():
    # ordinary inner thought: speaker=POV, addressee=NOT_APPLICABLE (not SELF) — GPT P1-Beta.3 B
    segs = [{"line_id": "d1", "kind": "inner_thought", "text": "'I remember him.'", "speaker": "", "addressee": ""}]
    s = _run(segs)["segments"][0]
    assert s["speaker"] == "Seo" and s["addressee"] == "NOT_APPLICABLE"


def test_pov_inner_thought_self_only_with_explicit_evidence():
    # explicit self-address cue in the text → SELF
    segs = [{"line_id": "d1", "kind": "inner_thought",
             "text": "'Calm down,' he told himself.", "speaker": "", "addressee": ""}]
    s = _run(segs)["segments"][0]
    assert s["speaker"] == "Seo" and s["addressee"] == "SELF"


def test_pov_rule_does_not_override_confident_speaker():
    segs = [{"line_id": "d1", "kind": "inner_thought", "text": "'...'", "speaker": "Jeon", "addressee": ""}]
    s = _run(segs)["segments"][0]
    assert s["speaker"] == "Jeon"          # conservative: never clobber a non-empty prediction


def test_vocative_sets_addressee_and_clears_self_speaker():
    segs = [{"line_id": "d1", "kind": "dialogue", "text": '"Deputy Manager Seo."', "speaker": "Seo", "addressee": ""}]
    s = _run(segs)["segments"][0]
    assert s["addressee"] == "Seo" and s["speaker"] == ""   # addressed name cannot be the speaker


def test_continuity_fires_only_on_adjacent_dialogue():
    segs = [
        {"line_id": "d1", "kind": "dialogue", "text": '"Line one."', "speaker": "Jeon", "addressee": ""},
        {"line_id": "d2", "kind": "dialogue", "text": '"Line two continues."', "speaker": "", "addressee": ""},
    ]
    out = _run(segs)["segments"]
    assert out[1]["speaker"] == "Jeon"      # monologue run carried


def test_continuity_broken_by_narration():
    segs = [
        {"line_id": "d1", "kind": "dialogue", "text": '"Line one."', "speaker": "Jeon", "addressee": ""},
        {"line_id": "n1", "kind": "narration", "text": "He paused.", "speaker": "", "addressee": ""},
        {"line_id": "d2", "kind": "dialogue", "text": '"Line two."', "speaker": "", "addressee": ""},
    ]
    out = _run(segs)["segments"]
    assert out[2]["speaker"] == ""          # narration breaks continuity → abstain, not carry


def test_continuity_broken_by_vocative_turn():
    segs = [
        {"line_id": "d1", "kind": "dialogue", "text": '"Hello there."', "speaker": "Jeon", "addressee": ""},
        {"line_id": "d2", "kind": "dialogue", "text": '"Section Chief Jeon."', "speaker": "", "addressee": ""},
        {"line_id": "d3", "kind": "dialogue", "text": '"Yes continue."', "speaker": "", "addressee": ""},
    ]
    out = _run(segs)["segments"]
    # d2 is a vocative to Jeon → addressee=Jeon, speaker stays abstained (not carried as Jeon speaking)
    assert out[1]["addressee"] == "Jeon"
