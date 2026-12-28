#!/usr/bin/env python3
"""TP Q1 Track A — deterministic POV identity normalization (CPU-only, OFF by default).

The holdout showed the resolver names the first-person POV speaker by ROLE ("protagonist"/"narrator")
rather than the canonical character (e.g. Seo). GPT: this is an identity-REPRESENTATION mismatch, not a
speaker-binding error — normalize it at the identity layer, with strict guards:

  - map a role token -> canonical character ID ONLY when chapter-valid POV evidence supports it;
  - never assume protagonist == narrator unconditionally;
  - never apply in multi-POV or ambiguous chapters (verified_pov is None -> leave UNKNOWN/original);
  - never create addressee=SELF for inner thought here;
  - keep the ORIGINAL resolver role + provenance (record, don't overwrite silently);
  - UNKNOWN stays UNKNOWN when evidence is insufficient.

Flag: POLISH_POV_NORMALIZE (OFF -> normalize_pov_identity returns input unchanged). Not wired into the
runtime resolver; used for offline diagnostic replay and as a candidate identity-layer step.
"""
from __future__ import annotations

import os
import re

_TRUTHY = {"1", "true", "yes", "on"}
# role tokens the resolver uses for an unnamed first-person POV speaker
_ROLE_TOKENS = {"protagonist", "the protagonist", "narrator", "the narrator", "mc",
                "main character", "main-character", "lead", "the lead", "nhân vật chính"}


def pov_normalize_enabled() -> bool:
    return os.environ.get("POLISH_POV_NORMALIZE", "").strip().lower() in _TRUTHY


def _is_role_token(name: str) -> bool:
    n = re.sub(r"[^a-z0-9àáâãèéêìíòóôõùúăđĩũơưạảấầẩẫậắằẳẵặẹẻẽếềểễệỉịọỏốồổỗộớờởỡợụủứừửữựỳýỵỷỹ ]+",
               "", (name or "").strip().lower()).strip()
    return n in _ROLE_TOKENS


def normalize_pov_identity(segments: list[dict], verified_pov: str | None, *,
                           single_pov: bool = True, enabled: bool | None = None) -> dict:
    """Return {"segments": [...], "changes": [...]}. When disabled, or when the chapter has no verified
    single POV, segments are returned unchanged. Pure (does not mutate input)."""
    if enabled is None:
        enabled = pov_normalize_enabled()
    out = [dict(s) for s in segments]
    changes: list[dict] = []
    # guard: no mapping unless a verified, single, non-ambiguous POV is given for this chapter
    if not enabled or not verified_pov or not single_pov:
        return {"segments": out, "changes": changes}
    for s in out:
        spk = (s.get("speaker") or "").strip()
        if spk and _is_role_token(spk):
            s["speaker_role_original"] = spk          # keep provenance, do not discard the role
            s["pov_normalized"] = True
            s["speaker"] = verified_pov
            changes.append({"line_id": s.get("line_id"), "from_role": spk, "to": verified_pov})
    return {"segments": out, "changes": changes}
