#!/usr/bin/env python3
"""Deterministic metrics for Polish-integrity (TP P1-Alpha).

Measures what the polish stage CHANGED between the translated draft and the polished
output, focused on the corruption patterns found in TP Phase 0:
  - self-pronoun roughening in 1st-person narration (tôi → tao)
  - address roughening (bạn/cậu → mày), with the eyebrow idiom "nhíu mày" excluded
  - 3rd→1st person family-reference flip (mẹ anh → mẹ tôi)

Pure / side-effect free. Used by the 4-profile benchmark to compute a "polish delta" and
by regression tests anchored to the measured cases (Regressor ch2, Soldier ch1/ch6).

These are HEURISTIC signals, not a grader of correctness: a positive delta means polish
moved a protected dimension and is worth flagging/guarding, not that every case is a bug.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

# "mày" as a noun, not the 2nd-person pronoun:
#   - eyebrow: nhíu/cau/chau/nhướn/nhướng/rướn + mày, or "lông mày"
#   - countenance: "mặt mày" (face/expression, e.g. "mặt mày u ám") — a fixed compound,
#     matched by whole word ("mặt" + space + "mày"), never a bare substring.
# These are excluded word-anchored (preceding word + whitespace), not by raw substring, so a
# legitimate pronoun "mày" adjacent to unrelated text is still counted.
_EYEBROW_MAY = re.compile(r"(?:nhíu|cau|chau|nhướn|nhướng|rướn|lông|mặt)\s+mày", re.IGNORECASE)

_FAMILY_3RD = [
    r"mẹ\s+anh(?:\s+ta)?", r"ba\s+anh(?:\s+ta)?", r"cha\s+anh(?:\s+ta)?",
    r"mẹ\s+cô(?:\s+ta)?", r"ba\s+cô(?:\s+ta)?", r"cha\s+cô(?:\s+ta)?",
    r"mẹ\s+cậu", r"ba\s+cậu", r"cha\s+cậu",
]
_FAMILY_1ST = [
    r"mẹ\s+tôi", r"ba\s+tôi", r"cha\s+tôi", r"mẹ\s+mình", r"ba\s+mình", r"cha\s+mình",
]
_FAMILY_3RD_RE = [re.compile(p, re.IGNORECASE) for p in _FAMILY_3RD]
_FAMILY_1ST_RE = [re.compile(p, re.IGNORECASE) for p in _FAMILY_1ST]


def count_word(text: str, word: str) -> int:
    """Whole-word, case-insensitive count (Unicode-aware boundaries)."""
    return len(re.findall(rf"(?<![^\W\d_]){re.escape(word)}(?![^\W\d_])", text or "", re.IGNORECASE))


def count_may_pronoun(text: str) -> int:
    """Count the 2nd-person pronoun 'mày', excluding the eyebrow idiom."""
    total = count_word(text, "mày")
    eyebrow = len(_EYEBROW_MAY.findall(text or ""))
    return max(0, total - eyebrow)


def _count_any(text: str, patterns) -> int:
    return sum(len(p.findall(text or "")) for p in patterns)


@dataclass
class PolishDelta:
    """Heuristic signals of what polish changed. Every `flag` is a SUSPICION requiring
    contextual verification (segment/source/speaker/char-map) before it may hard-block —
    it is NOT a confirmed error. Chapter-level counts alone must never gate a rejection."""

    tao_introduced: int = 0        # polished - translated (self-pronoun roughening)
    toi_reduced: int = 0           # translated - polished
    ban_erased: int = 0            # translated - polished ("bạn" removed)
    cau_erased: int = 0            # translated - polished ("cậu" removed)
    may_introduced: int = 0        # polished - translated (eyebrow-excluded)
    person_flip_3to1: int = 0      # family refs flipped 3rd→1st (SUSPICION only)
    flags: list[str] = field(default_factory=list)            # v1 detector (frozen benchmark criterion)
    suspicious_signals: list[str] = field(default_factory=list)  # v2 detector (independent coverage)

    @property
    def has_suspicious_delta(self) -> bool:
        """True when polish moved a protected dimension. A suspicion to VERIFY, not a
        confirmed corruption — named so callers don't treat a flag as a proven error."""
        return bool(self.flags)

    @property
    def has_v2_signal(self) -> bool:
        """True when the v2 independent detector raised a suspicion. Kept separate from
        `flags` so adding coverage never silently changes the v1 benchmark criterion."""
        return bool(self.suspicious_signals)


def score_polish_delta(translated: str, polished: str) -> PolishDelta:
    translated = translated or ""
    polished = polished or ""

    tao_introduced = count_word(polished, "tao") - count_word(translated, "tao")
    toi_reduced = count_word(translated, "tôi") - count_word(polished, "tôi")
    ban_erased = count_word(translated, "bạn") - count_word(polished, "bạn")
    cau_erased = count_word(translated, "cậu") - count_word(polished, "cậu")
    may_introduced = count_may_pronoun(polished) - count_may_pronoun(translated)

    fam3_t, fam3_p = _count_any(translated, _FAMILY_3RD_RE), _count_any(polished, _FAMILY_3RD_RE)
    fam1_t, fam1_p = _count_any(translated, _FAMILY_1ST_RE), _count_any(polished, _FAMILY_1ST_RE)
    person_flip = 0
    if fam1_p - fam1_t > 0 and fam3_p - fam3_t < 0:
        person_flip = min(fam1_p - fam1_t, fam3_t - fam3_p)

    d = PolishDelta(
        tao_introduced=max(0, tao_introduced),
        toi_reduced=max(0, toi_reduced),
        ban_erased=max(0, ban_erased),
        cau_erased=max(0, cau_erased),
        may_introduced=max(0, may_introduced),
        person_flip_3to1=person_flip,
    )
    # Flagging heuristics (direction of corruption observed in Phase 0). Each flag is a
    # SUSPICION for contextual verification, never a confirmed error on its own.
    if tao_introduced > 0 and count_word(translated, "tôi") > count_word(translated, "tao"):
        d.flags.append(f"self_pronoun_roughened:+{tao_introduced}tao")
    polite_erased = d.ban_erased + d.cau_erased
    if polite_erased > 0 and may_introduced > 0:
        d.flags.append(
            f"address_roughened:-{d.ban_erased}bạn/-{d.cau_erased}cậu/+{may_introduced}mày"
        )
    if person_flip > 0:
        d.flags.append(f"person_flip_3rd_to_1st:{person_flip}")

    # ---- v2 detector: independent coverage (does NOT touch v1 `flags`) --------------
    # Blind spot found on Regressor ch2/B: the v1 `address_roughened` flag only fires when
    # polite pronouns (bạn/cậu) were ALSO erased. A polish that introduces "mày" from anh /
    # người / a name / a dropped pronoun leaves polite counts unchanged, so +35 "mày" passed
    # with flags=[]. The v2 signal fires on any newly-introduced coarse address/self pronoun,
    # independent of polite erasure. It is a SUSPICION requiring per-occurrence context
    # verification (see audit_may_occurrences) before any repair — never an auto-block.
    if d.may_introduced > 0:
        d.suspicious_signals.append(f"address_pronoun_introduced:+{d.may_introduced}mày")
    if d.tao_introduced > 0:
        d.suspicious_signals.append(f"self_pronoun_introduced:+{d.tao_introduced}tao")
    return d


# "mày" as a 2nd-person pronoun token (eyebrow idiom handled separately by the caller).
_MAY_TOKEN = re.compile(r"(?<![^\W\d_])mày(?![^\W\d_])", re.IGNORECASE)
# Dialogue cue: Vietnamese guillemets, curly/ascii quotes, or an em/en-dash speech lead-in.
_DIALOGUE_CUE = re.compile(r"[«»“”\"]|^\s*[—–-]\s", re.MULTILINE)


def audit_may_occurrences(text: str) -> list[dict]:
    """Per-occurrence audit of "mày" for the v2 suspicious signal.

    Classifies each non-eyebrow "mày" by surrounding context so the quality report can
    separate real address-pronoun regressions from false positives. Does NOT resolve the
    speaker/addressee: binding is always returned UNKNOWN (no auto-repair without it).

    Returns one dict per occurrence: line excerpt, context (dialogue|narration|ambiguous),
    is_pronoun (False only for the eyebrow idiom), binding ("UNKNOWN").
    """
    out: list[dict] = []
    for line in (text or "").splitlines():
        if not _MAY_TOKEN.search(line):
            continue
        for m in _MAY_TOKEN.finditer(line):
            start = m.start()
            # Eyebrow idiom? then it is not the pronoun.
            window = line[max(0, start - 8):start + 4]
            is_pronoun = not _EYEBROW_MAY.search(window)
            if _DIALOGUE_CUE.search(line):
                context = "dialogue"
            elif is_pronoun:
                context = "narration"  # pronoun "mày" outside quotes = suspicious register
            else:
                context = "ambiguous"
            excerpt = line.strip()
            out.append({
                "excerpt": excerpt[:160],
                "context": context,
                "is_pronoun": is_pronoun,
                "binding": "UNKNOWN",
            })
    return out
