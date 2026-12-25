#!/usr/bin/env python3
"""TP P1-Alpha — conservative semantic delta guard (feature-gated, OFF by default).

Runs AFTER the final mutating stage. Two layers:

  Layer 1 (detector)  — polish_integrity_metrics.score_polish_delta over aligned segments.
  Layer 2 (context)   — verify each suspicion with what we can check cheaply and safely:
                        narrative person (1st-person narrator self-pronoun), 3rd→1st person
                        family-reference flips, and dialogue-vs-narration shape.

Verdicts: PASS (keep polish), UNKNOWN (keep polish, log for shadow review), FAIL (repair).
A FAIL is acted on only with high confidence, and with the SMALLEST safe aligned unit:
  - narrator self-pronoun roughening → targeted token repair (tao→tôi) in that narration
    line only (polish fluency elsewhere preserved);
  - 3rd→1st person family flip → restore that one line from the translated draft
    (last-known-good aligned segment).
Address roughening (bạn/cậu→mày) is left UNKNOWN here: it needs speaker/relationship
binding that is not reliably available at this stage, so we never hard-block it — it is only
recorded. Misaligned segment counts (split/merge) abort the guard with no change.

Both the prompt fix and this guard are gated; this guard is enabled only when
POLISH_SEMANTIC_DELTA_GUARD is truthy. Never rolls back a whole chapter; never discards
resolver/patcher/term-alignment fixes (it compares against the TRANSLATED baseline only to
detect, and repairs at the smallest aligned unit).
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field

from polish_integrity_metrics import count_word, score_polish_delta

_QUOTE_CHARS = "\"'“”„«»‘’"
_FAMILY_1ST_RE = re.compile(r"(mẹ|ba|cha)\s+tôi", re.IGNORECASE)
_TAO_RE = re.compile(r"(?<![^\W\d_])tao(?![^\W\d_])")
_TAO_CAP_RE = re.compile(r"(?<![^\W\d_])Tao(?![^\W\d_])")


def semantic_delta_guard_enabled() -> bool:
    """TP P1-Alpha flag. OFF unless POLISH_SEMANTIC_DELTA_GUARD is truthy."""
    return os.environ.get("POLISH_SEMANTIC_DELTA_GUARD", "").strip().lower() in {
        "1", "true", "yes", "on",
    }


@dataclass
class GuardReport:
    # outcome: DISABLED | RAN | SKIPPED_ALIGNMENT  (GUARD_ERROR is recorded by the caller
    # when apply_* raises). SKIPPED_ALIGNMENT and GUARD_ERROR are NOT semantic-preservation
    # successes — they mean the guard did not verify the chapter.
    outcome: str = "RAN"
    enabled: bool = True
    aligned: bool = True
    segments: int = 0                 # non-empty polished lines
    changed_by_polish: int = 0        # lines polish actually altered vs translated
    pass_segments: int = 0            # changed, no protected-dimension flag → kept (PASS)
    suspicious_segments: int = 0      # changed AND a protected-dimension flag fired
    repaired_self_pronoun: int = 0    # FAIL_REPAIRED (narrator tao→tôi)
    restored_person_flip: int = 0     # FAIL_REPAIRED (3rd→1st family restore)
    shadow_unknown: int = 0           # UNKNOWN (kept, logged — not a verified pass)
    changed: bool = False
    notes: list[str] = field(default_factory=list)

    @property
    def fail_repaired(self) -> int:
        return self.repaired_self_pronoun + self.restored_person_flip

    @property
    def fallback_rate(self) -> float:
        return round(self.fail_repaired / self.segments, 4) if self.segments else 0.0

    def verdict_counts(self) -> dict:
        return {
            "outcome": self.outcome,
            "PASS": self.pass_segments,
            "UNKNOWN": self.shadow_unknown,
            "FAIL_REPAIRED": self.fail_repaired,
            "SKIPPED_ALIGNMENT": 1 if self.outcome == "SKIPPED_ALIGNMENT" else 0,
            "segments": self.segments,
            "changed_by_polish": self.changed_by_polish,
            "fallback_rate": self.fallback_rate,
        }


def _is_narration(line: str) -> bool:
    return not any(c in line for c in _QUOTE_CHARS)


def _restore_self_pronoun(polished_line: str) -> str:
    out = _TAO_RE.sub("tôi", polished_line)
    out = _TAO_CAP_RE.sub("Tôi", out)
    return out


def apply_semantic_delta_guard(
    translated_text: str, polished_text: str, *, narration_is_first_person: bool | None = None,
) -> tuple[str, GuardReport]:
    """Return (guarded_text, report). No-op (keeps polished_text) when the flag is off,
    inputs are empty, or segment counts don't align.

    narration_is_first_person: optional hint (from char-map/context). When None it is
    inferred from the translated baseline (tôi dominant over tao)."""
    rep = GuardReport()
    if not semantic_delta_guard_enabled():
        rep.enabled = False
        rep.outcome = "DISABLED"
        return polished_text, rep
    if not (translated_text or "").strip() or not (polished_text or "").strip():
        rep.enabled = False
        rep.outcome = "DISABLED"
        return polished_text, rep

    t_lines = translated_text.split("\n")
    p_lines = polished_text.split("\n")
    rep.segments = len([l for l in p_lines if l.strip()])
    if len(t_lines) != len(p_lines):
        rep.aligned = False
        rep.outcome = "SKIPPED_ALIGNMENT"
        rep.notes.append(f"segment counts differ (t={len(t_lines)} p={len(p_lines)}); guard skipped")
        return polished_text, rep

    if narration_is_first_person is None:
        narration_is_first_person = count_word(translated_text, "tôi") > count_word(translated_text, "tao")

    out_lines = list(p_lines)
    for i, (t_line, p_line) in enumerate(zip(t_lines, p_lines)):
        if not p_line.strip() or p_line == t_line:
            continue
        rep.changed_by_polish += 1
        delta = score_polish_delta(t_line, p_line)
        if not delta.flags:
            rep.pass_segments += 1  # polish changed prose but touched no protected dimension
            continue
        rep.suspicious_segments += 1

        # High-confidence: narrator self-pronoun roughening in narration.
        if (
            narration_is_first_person
            and delta.tao_introduced > 0
            and _is_narration(t_line)
            and _is_narration(p_line)
            and count_word(t_line, "tôi") >= count_word(t_line, "tao")
        ):
            fixed = _restore_self_pronoun(p_line)
            if fixed != p_line:
                out_lines[i] = fixed
                rep.repaired_self_pronoun += 1
                rep.changed = True
                continue

        # High-confidence: 3rd→1st person family-reference flip → restore that line.
        if delta.person_flip_3to1 > 0 and _FAMILY_1ST_RE.search(p_line):
            out_lines[i] = t_line
            rep.restored_person_flip += 1
            rep.changed = True
            continue

        # Everything else (address roughening, ambiguous) → UNKNOWN: keep polish, log.
        rep.shadow_unknown += 1
        rep.notes.append(f"seg#{i} UNKNOWN flags={delta.flags}")

    guarded = "\n".join(out_lines) if rep.changed else polished_text
    return guarded, rep
