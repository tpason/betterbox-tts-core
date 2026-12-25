#!/usr/bin/env python3
"""TP P1-Beta.1 — binding-aware register normalization (stable-ID semantic sidecar).

The legacy register mop ``fix_western_register_in_text`` coarsens archaic 2nd-person
``ngươi/mi → mày`` on the FLATTENED whole-chapter string, with no speaker/addressee/register
binding — the TP P1-Alpha root cause (it coarsened narration). The resolver already produces
per-segment binding (speaker, addressee, self/you pronoun, scene_register, matrix_locked) keyed
by the immutable ``Segment.line_id``; this module hands that binding to the register decision so
it acts ONLY where a verified-hostile, speaker-bound dialogue line supports coarse address, and
PRESERVES everywhere else.

Policy (GPT-approved + P3 hardening):
  ALLOW apply    ⇔ kind == "dialogue" AND aligned AND speaker≠"" AND addressee≠"" AND
                   matrix_locked AND scene_register == "hostile" AND contract_state == "verified"
                   AND you_pronoun_vi ≠ "".  On ALLOW the line is rewritten to the binding's
                   EXACT contract address pronoun (``you_pronoun_vi``) — NOT a blind ngươi→mày.
  UNKNOWN preserve⇔ anything else (narration, missing/partial binding, non-hostile register,
                   unaligned/merged/synthetic line, STATED/inferred contract (shadow only),
                   or hostile-bound but no target pronoun).
  REJECT          ⇔ a line that is NOT coarse-eligible yet already contains coarse mày/tao
                   (a verified register violation). Pilot behavior: detect + log + PRESERVE
                   (no speculative repair → zero false repairs). Repair is opt-in and OFF.

P3 hardening (GPT review of P1/P2):
  1. ``matrix_locked`` + non-empty roles is NECESSARY but NOT SUFFICIENT — a mis-resolved speaker
     can still match a verified contract pair. So ALLOW also requires ``contract_state ==
     "verified"``; a STATED/inferred relationship can only shadow (UNKNOWN-preserve), never
     enforce. The residual wrong-speaker risk is measured by the real-data resolver pilot, not
     eliminated deterministically.
  2. A hostile register does NOT imply ``mày``. The coarse target is the binding's exact
     ``you_pronoun_vi``: ``mày`` only when the contract pair's address IS coarse; a hostile pair
     whose contract address is ``ngươi``/``ông``/``ngài`` keeps that form and NEVER yields ``mày``.
  3. Mixed narration/dialogue or multi-speaker lines collapse to one ambiguous ``line_id`` →
     ``aligned = False`` → UNKNOWN, so a locked turn never blanket-rewrites a mixed line.
  4. Self-pronoun (1st person) rewriting is DEFERRED for the pilot: disambiguating ``ta`` from
     ``chúng ta`` ("we") needs the same binding-grade evidence and is a separate safety surface;
     the coarse-address failure mode GPT flagged is fully covered by the you-pronoun mapping.

Default OFF (``POLISH_BINDING_AWARE_REGISTER``). When OFF this module is never invoked and the
legacy path is byte-identical to baseline. Without a contract→binding adapter supplying
``contract_state``/``you_pronoun_vi``, runtime bindings default to ``unknown``/"" → every line is
preserved (safe); the ALLOW path is exercised only once a verified contract is wired in.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Iterable


def binding_aware_register_enabled() -> bool:
    """TP P1-Beta.1 flag. OFF unless POLISH_BINDING_AWARE_REGISTER is truthy."""
    return os.environ.get("POLISH_BINDING_AWARE_REGISTER", "").strip().lower() in {
        "1", "true", "yes", "on",
    }


# Coarse 2nd-person address rough markers (for REJECT / violation detection).
_ROUGH_RE = re.compile(r"(?<!\w)(mày|tao|chúng\s+mày)(?!\w)", re.IGNORECASE)

# Coarse address/self forms: a contract pronoun in this set means the contract itself sanctions
# coarse register for that pair (so ngươi→mày is contract-justified, not blind).
_COARSE_PRONOUNS = {"mày", "tao", "chúng mày", "chúng tao", "bọn mày", "tụi mày"}

# Archaic 2nd-person address forms to normalize to the contract's exact ``you_pronoun_vi``.
_CAC_NGUOI_RE = re.compile(r"(?<!\w)các\s+ngươi(?!\w)", re.IGNORECASE)
_NGUOI_RE = re.compile(r"(?<!\w)ngươi(?!\w)", re.IGNORECASE)
_MI_RE = re.compile(r"(?<!\w)mi(?!\w)", re.IGNORECASE)


def _is_coarse_pronoun(p: str) -> bool:
    return p.strip().lower() in _COARSE_PRONOUNS


def apply_contract_address(text: str, you_pronoun_vi: str) -> str:
    """Rewrite archaic 2nd-person address (các ngươi / ngươi / mi) to the binding's EXACT
    contract address pronoun. Coarse ``mày`` is produced ONLY when the contract pair's address is
    itself coarse; a hostile pair whose contract address is ``ngươi``/``ông``/``ngài`` keeps that
    form (so hostile never silently becomes ``mày``). Self-pronoun is intentionally not touched
    (see module docstring §4)."""
    you = (you_pronoun_vi or "").strip()
    if not you:
        return text
    n = text
    if _is_coarse_pronoun(you):
        # contract sanctions coarse → the legacy coarse map, now contract-justified
        n = _CAC_NGUOI_RE.sub("chúng mày", n)
        n = _NGUOI_RE.sub("mày", n)
        n = _MI_RE.sub("mày", n)
    else:
        # hostile but the contract address is a specific non-coarse form → use it, never mày
        n = _CAC_NGUOI_RE.sub(f"các {you}", n)
        n = _NGUOI_RE.sub(you, n)
        n = _MI_RE.sub(you, n)
    return n


class Decision(str, Enum):
    ALLOW = "allow"        # verified-hostile bound dialogue → coarse address permitted
    UNKNOWN = "unknown"    # insufficient/stale binding → preserve
    REJECT = "reject"      # verified violation → preserve + log (pilot: no auto-repair)


@dataclass
class LineBinding:
    """Runtime binding for one polished line, keyed by the immutable line_id."""
    line_id: str
    kind: str = ""                 # SegmentKind: dialogue / narration / inner_thought / ...
    speaker: str = ""
    addressee: str = ""
    self_pronoun_vi: str = ""
    you_pronoun_vi: str = ""
    scene_register: str = ""       # hostile | neutral | formal | intimate
    matrix_locked: bool = False
    aligned: bool = True           # line_id maps 1:1 to a single source segment
    contract_state: str = "unknown"  # verified | stated | inferred | unknown (backing contract)
    contract_register: str = ""    # register.value from the matched contract relationship

    @property
    def has_speaker_evidence(self) -> bool:
        # GPT condition 1: both roles resolved = runtime speaker-binding evidence,
        # a stronger bar than matrix_locked alone.
        return bool(self.speaker.strip()) and bool(self.addressee.strip())

    @property
    def contract_verified(self) -> bool:
        # P3 hardening: only a VERIFIED backing contract may enforce coarse address;
        # STATED/inferred can shadow (UNKNOWN) but never enforce.
        return self.contract_state.strip().lower() == "verified"


@dataclass
class ReplayStats:
    allow: int = 0
    unknown: int = 0
    reject: int = 0
    coarsened_lines: int = 0       # lines where ALLOW actually changed text
    preserved_lines: int = 0       # lines left unchanged
    violations: list[str] = field(default_factory=list)  # REJECT line_ids
    reasons: dict[str, int] = field(default_factory=dict)

    def _note(self, reason: str) -> None:
        self.reasons[reason] = self.reasons.get(reason, 0) + 1


def build_line_binding_map(chunks: Iterable[Any]) -> dict[str, LineBinding]:
    """Build line_id → LineBinding from chunk.segments (the resolver's per-segment output).

    Alignment (GPT condition 2 — stable ID ≠ semantic alignment): a line_id seen on more than
    one segment is ambiguous (merge) → marked not-aligned so it can never ALLOW a global
    coarsening. Synthetic voice-rewrite ids (``*_voice``) never appear here, so a polished line
    whose id is absent from this map is treated as unaligned by the consumer.
    """
    seen: dict[str, LineBinding] = {}
    dup: set[str] = set()
    for chunk in chunks:
        for seg in getattr(chunk, "segments", []) or []:
            lid = getattr(seg, "line_id", "") or ""
            if not lid:
                continue
            if lid in seen:
                dup.add(lid)
                continue
            seen[lid] = LineBinding(
                line_id=lid,
                kind=getattr(seg, "kind", "") or "",
                speaker=getattr(seg, "speaker", "") or "",
                addressee=getattr(seg, "addressee", "") or "",
                self_pronoun_vi=getattr(seg, "self_pronoun_vi", "") or "",
                you_pronoun_vi=getattr(seg, "you_pronoun_vi", "") or "",
                scene_register=getattr(seg, "scene_register", "") or "",
                matrix_locked=bool(getattr(seg, "matrix_locked", False)),
                aligned=True,
                contract_state=getattr(seg, "contract_state", "") or "unknown",
            )
    for lid in dup:
        seen[lid].aligned = False  # ambiguous → never ALLOW
    return seen


def classify_line_register(binding: LineBinding | None, text: str) -> tuple[Decision, str]:
    """Decide ALLOW / UNKNOWN / REJECT for one line given its binding and text."""
    # No binding at all (synthetic id, low-risk chunk, merged line) → preserve.
    if binding is None:
        return (Decision.REJECT, "unbound_has_coarse") if _ROUGH_RE.search(text) else (
            Decision.UNKNOWN, "no_binding")
    if not binding.aligned:
        return (Decision.UNKNOWN, "unaligned")

    # Runtime-binding + register gate (necessary, not yet sufficient — see contract gate below).
    register_eligible = (
        binding.kind == "dialogue"
        and binding.has_speaker_evidence          # GPT cond 1: both roles resolved
        and binding.matrix_locked                 # runtime matrix locked
        and binding.scene_register == "hostile"   # register permits coarse address
    )
    if register_eligible:
        # P3 hardening: matrix_locked + roles is NOT sufficient. Enforce only on a VERIFIED
        # contract with a concrete target address pronoun; otherwise shadow (preserve).
        if not binding.contract_verified:
            return Decision.UNKNOWN, "stated_shadow"       # STATED/inferred → shadow only
        # Runtime register says hostile but the matched contract pair is NOT hostile → the
        # resolver likely bound the wrong speaker/addressee (GPT: conflict → do not enforce).
        if binding.contract_register and binding.contract_register != "hostile":
            return Decision.UNKNOWN, "register_conflict"
        if not binding.you_pronoun_vi.strip():
            return Decision.UNKNOWN, "no_target_pronoun"   # no address to apply → preserve
        return Decision.ALLOW, "verified_hostile_bound_dialogue"

    # Not register-eligible. If the line already carries coarse address, that is a violation.
    if _ROUGH_RE.search(text):
        reason = (
            "coarse_in_narration" if binding.kind != "dialogue" else "coarse_non_hostile"
        )
        return Decision.REJECT, reason
    return Decision.UNKNOWN, _unknown_reason(binding)


def _unknown_reason(b: LineBinding) -> str:
    if b.kind != "dialogue":
        return "narration_preserved"
    if not b.has_speaker_evidence:
        return "no_speaker_evidence"
    if not b.matrix_locked:
        return "not_matrix_locked"
    if b.scene_register != "hostile":
        return "non_hostile_register"
    if not b.contract_verified:
        return "stated_shadow"
    if not b.you_pronoun_vi.strip():
        return "no_target_pronoun"
    return "preserved"


def apply_binding_aware_register(
    lines: list[dict[str, Any]],
    binding_map: dict[str, LineBinding],
    *,
    repair_violations: bool = False,
) -> tuple[list[dict[str, Any]], ReplayStats]:
    """Per-line register normalization using the binding sidecar.

    ``lines`` are the polished lines (``[{line_id, text_vi|text}]``). Returns new line dicts
    (originals untouched) plus replay stats. Address normalization is applied ONLY on ALLOW lines,
    using the binding's EXACT contract address pronoun; every other line is preserved verbatim.
    ``repair_violations`` (default OFF) is reserved for a future conservative narration repair; the
    pilot keeps it OFF so false repairs stay at zero.
    """
    stats = ReplayStats()
    out: list[dict[str, Any]] = []
    for ln in lines:
        lid = str(ln.get("line_id") or "")
        text = str(ln.get("text_vi") if ln.get("text_vi") is not None else ln.get("text") or "")
        binding = binding_map.get(lid)
        decision, reason = classify_line_register(binding, text)
        stats._note(reason)
        new_text = text
        if decision is Decision.ALLOW:
            stats.allow += 1
            # Apply the binding's exact contract address pronoun (coarse ⇒ mày only when the
            # contract pair is itself coarse). binding is non-None and you_pronoun is set here.
            new_text = apply_contract_address(text, binding.you_pronoun_vi)  # type: ignore[union-attr]
            if new_text != text:
                stats.coarsened_lines += 1
            else:
                stats.preserved_lines += 1
        elif decision is Decision.REJECT:
            stats.reject += 1
            stats.violations.append(lid)
            # Pilot: preserve (no speculative repair). repair_violations stays OFF.
            stats.preserved_lines += 1
        else:  # UNKNOWN
            stats.unknown += 1
            stats.preserved_lines += 1
        new_ln = dict(ln)
        if "text_vi" in new_ln or new_ln.get("text_vi") is not None:
            new_ln["text_vi"] = new_text
        else:
            new_ln["text"] = new_text
        out.append(new_ln)
    return out, stats


# --------------------------------------------------------------------------------------
# Contract → binding adapter (P3b integration layer)
# --------------------------------------------------------------------------------------
def _canonicalize(name: str, alias_map: dict[str, str]) -> str:
    n = (name or "").strip()
    return alias_map.get(n.lower(), n)


def _names_match(a: str, b: str) -> bool:
    a, b = a.strip().lower(), b.strip().lower()
    if not a or not b:
        return False
    return a == b or a in b or b in a


def apply_contract_to_bindings(
    binding_map: dict[str, LineBinding],
    contract: dict[str, Any],
) -> int:
    """Enrich runtime bindings with contract evidence (the loader/adapter GPT asked to see).

    For each binding with resolved roles, find the matching directional contract relationship
    (speaker→addressee, after alias canonicalization) and copy its STATE, REGISTER and exact
    address pronoun onto the binding. This is the ONLY place runtime bindings gain a
    ``contract_state``/``contract_register``; without it they stay ``unknown`` and nothing is
    enforced. Provenance discipline is preserved: a ``stated`` relationship sets
    ``contract_state="stated"`` (never silently promoted to ``verified``); the contract's own
    address pronoun becomes the enforcement target so hostile never defaults to ``mày``.

    Returns the number of bindings enriched. Mutates the bindings in place.
    """
    rels = contract.get("relationships", []) or []
    alias_map = {
        str(a.get("alias", "")).lower(): str(a.get("canonical", ""))
        for a in contract.get("aliases", []) or []
        if a.get("alias") and a.get("canonical")
    }
    enriched = 0
    for b in binding_map.values():
        if not (b.speaker.strip() and b.addressee.strip()):
            continue
        spk = _canonicalize(b.speaker, alias_map)
        adr = _canonicalize(b.addressee, alias_map)
        match = None
        for r in rels:
            if _names_match(spk, _canonicalize(str(r.get("speaker", "")), alias_map)) and \
               _names_match(adr, _canonicalize(str(r.get("addressee", "")), alias_map)):
                match = r
                break
        if match is None:
            continue
        reg = match.get("register") or {}
        you = match.get("you_pronoun") or {}
        b.contract_state = str(reg.get("state") or "unknown")
        b.contract_register = str(reg.get("value") or "")
        if you.get("value"):
            b.you_pronoun_vi = str(you["value"])   # contract is source of truth for address
        enriched += 1
    return enriched
