#!/usr/bin/env python3
"""TP P1-Beta.3 Track B — POV/continuity-aware binding validator (CPU-only, OFF by default).

GPT P3: identity-only context is necessary-but-not-sufficient; the residual errors are
identity-NORMALIZATION failures, not register ones. This is a small, source-supported, deterministic
validation layer that reuses the existing binding dicts (no new framework). It applies three
evidence-gated corrections, and NOTHING when its flag is off:

  1. POV inner-thought  — an inner-thought segment (single-quote wrapped) belongs to the story's
     VERIFIED first-person POV character; speaker = POV, addressee = SELF (inner thought has no
     addressee). Fires only when the segment has no confident speaker.
  2. Vocative addressee — a bare-vocative dialogue line ("Deputy Manager Seo.") names the ADDRESSEE,
     not the speaker; so the addressed name is the addressee and may NOT be the speaker.
  3. Continuity (evidence-gated) — carry the previous dialogue speaker ONLY across an adjacent,
     narration-free run with no turn-boundary / vocative / different-attribution / scene break. This
     is support, never an unconditional rule (GPT: a monologue continues; a back-and-forth does not).

Flag: POLISH_BINDING_VALIDATOR (OFF → validate_segments returns input unchanged). The validator is
NOT wired into the runtime resolver; it is an offline analysis layer over FROZEN C0/C1 outputs.
"""
from __future__ import annotations

import os
import re
from typing import Any

_TRUTHY = {"1", "true", "yes", "on"}


def binding_validator_enabled() -> bool:
    return os.environ.get("POLISH_BINDING_VALIDATOR", "").strip().lower() in _TRUTHY


def _is_inner_thought(seg: dict) -> bool:
    if (seg.get("kind") or "") == "inner_thought":
        return True
    t = (seg.get("text") or "").strip()
    # single-quote wrapped (oracle convention for the regressor MC inner thought); exclude double "
    return len(t) >= 2 and t[0] in "'‘" and t[-1] in "'’" and '"' not in t and "“" not in t


# explicit self-address evidence (GPT P1-Beta.3 B): only then is an inner thought addressed to SELF;
# an ordinary inner thought has NO addressee (NOT_APPLICABLE), it is not speech directed at oneself.
_SELF_ADDRESS_RE = re.compile(
    r"\b(to|told|asked|reminded|warned|said to)\s+(him|her|my)self\b"
    r"|\bwith\s+(him|her|my)self\b|\btự\s+(nhủ|nói|hỏi|dặn|trách)\b|\bv[ớo]i\s+chính\s+m[ìi]nh\b",
    re.IGNORECASE)


def _explicit_self_address(seg: dict) -> bool:
    return bool(_SELF_ADDRESS_RE.search(seg.get("text") or ""))


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


def _bare_vocative_target(seg: dict, candidates: dict[str, str]) -> str:
    """If a dialogue line is essentially a bare vocative to a known character, return that canonical
    name, else ''. candidates maps a lowercased surface → canonical name."""
    if (seg.get("kind") or "dialogue") != "dialogue":
        return ""
    raw = (seg.get("text") or "").strip().strip('"“”\'‘’').strip()
    # strip a leading greeting ("Hey, X." / "Oh, X,")
    raw = re.sub(r"^(hey|oh|yo|well|hi|hello|look|listen)[,!.\s]+", "", raw, flags=re.IGNORECASE)
    core = _norm(raw.rstrip(".!?,"))
    if not core or len(core) > 40:
        return ""
    # exact surface match of the whole short line to a candidate name
    best = candidates.get(core, "")
    return best


def validate_segments(segments: list[dict], pov_names: set[str], canonical_pov: str,
                      candidates: dict[str, str], *, enabled: bool | None = None) -> dict:
    """Return {"segments": [...], "changes": [...]}. When disabled, segments are returned unchanged
    and changes is empty. Pure: does not mutate the input list."""
    if enabled is None:
        enabled = binding_validator_enabled()
    out = [dict(s) for s in segments]
    changes: list[dict] = []
    if not enabled:
        return {"segments": out, "changes": changes}

    prev_dialogue_speaker = ""
    for i, s in enumerate(out):
        before = (s.get("speaker"), s.get("addressee"))
        # 1. POV inner-thought — ordinary inner thought has NO addressee (GPT P1-Beta.3 B);
        #    SELF only with explicit self-address evidence in the text.
        if _is_inner_thought(s) and not (s.get("speaker") or "").strip():
            s["speaker"] = canonical_pov
            s["addressee"] = "SELF" if _explicit_self_address(s) else "NOT_APPLICABLE"
            changes.append({"line_id": s.get("line_id"), "rule": "pov_inner_thought",
                            "before": before, "after": (s["speaker"], s["addressee"])})
            prev_dialogue_speaker = ""  # inner thought breaks dialogue continuity
            continue
        voc = _bare_vocative_target(s, candidates)
        if voc:
            # 2. vocative: addressed name is the addressee, and cannot be the speaker
            s["addressee"] = voc
            if _norm(s.get("speaker") or "") == _norm(voc):
                s["speaker"] = ""      # abstain — the addressed name is not the speaker
            if before != (s.get("speaker"), s.get("addressee")):
                changes.append({"line_id": s.get("line_id"), "rule": "vocative_addressee",
                                "before": before, "after": (s["speaker"], s["addressee"])})
            # a vocative is a fresh turn → do not carry continuity into it
            prev_dialogue_speaker = s.get("speaker") or ""
            continue
        # 3. evidence-gated continuity (monologue run only)
        if (s.get("kind") or "dialogue") == "dialogue":
            if not (s.get("speaker") or "").strip() and prev_dialogue_speaker:
                # only carry if the immediately preceding non-narration segment was dialogue (no
                # intervening narration = same speaking turn / monologue continuation)
                prev = out[i - 1] if i > 0 else {}
                adjacent_dialogue = (prev.get("kind") or "") == "dialogue"
                if adjacent_dialogue:
                    s["speaker"] = prev_dialogue_speaker
                    changes.append({"line_id": s.get("line_id"), "rule": "continuity_monologue",
                                    "before": before, "after": (s["speaker"], s["addressee"])})
            if (s.get("speaker") or "").strip():
                prev_dialogue_speaker = s["speaker"]
        else:
            prev_dialogue_speaker = ""  # narration breaks continuity
    return {"segments": out, "changes": changes}
