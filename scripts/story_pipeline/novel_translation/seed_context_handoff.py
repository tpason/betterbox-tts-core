"""TP P1-Beta.2 Task B — Contract-aware resolver context hand-off (feature-gated).

GPT real-data pilot finding (Bottleneck 3): the Soldier story has a human-authored seed
bible + contract at ``story_data/seed_glossaries/story_bound/{story_id}.*`` carrying 17
``core_characters`` and 3 directional addressing ``pairs`` — but ``load_story_context`` in
DB-only mode (``memory_dir is None``) never loads them, so ``ctx.characters`` is empty and the
resolver runs on raw text with "(no character data)". The data exists; the consumer never
receives it.

This module is the SMALLEST fix: when the flag ``POLISH_SEED_CONTEXT_HANDOFF`` is on and
``ctx.characters`` is still empty, enrich the context from the seed-bound files, reusing the
existing ``CharacterProfile`` / ``Relationship`` dataclasses and the ``STORY_BOUND`` path.

Scope / safety (per GPT Task B):
  * Feeds the resolver's PREDICTIVE context only (identity + addressing hints). It does NOT
    enforce register. Enforcement stays gated behind the separate verified-contract adapter
    (``binding_aware_register.apply_contract_to_bindings``), so nothing here is promoted to a
    "verified instruction".
  * Only fills when ``ctx.characters`` is empty — never clobbers memory_dir-loaded data.
  * Loads identity + the seed's own directional pairs; does NOT inject future-chapter info.
  * Alias collisions (one surface → >1 character) are dropped from both characters' unique
    surfaces so the resolver keeps them UNKNOWN instead of binding wrongly.
  * OFF (default) → not imported, not called → byte-identical behavior.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # avoid import cycle at runtime; context.py imports this lazily
    from .context import CharacterProfile, Relationship, StoryContext

_ROOT = Path(__file__).resolve().parents[3]
STORY_BOUND = _ROOT / "story_data" / "seed_glossaries" / "story_bound"
PILOT_CONTRACTS = _ROOT / ".agent" / "pilot_contracts"  # tp_pilot_contract_bootstrap output
_TRUTHY = {"1", "true", "yes", "on"}
# bible roles that are not persons → excluded from character identity
_NON_PERSON_ROLES = {"city", "place", "location", "region", "org", "faction"}


def seed_context_handoff_enabled() -> bool:
    """TP P1-Beta.2 Task B flag. OFF unless POLISH_SEED_CONTEXT_HANDOFF is truthy.

    When ON, load_story_context (DB-only / memory_dir=None) also loads the seed-bound bible +
    contract into ctx.characters/relationships IF they are otherwise empty. Default OFF → no
    behavior change."""
    return os.environ.get("POLISH_SEED_CONTEXT_HANDOFF", "").strip().lower() in _TRUTHY


def _key(name: str) -> str:
    """Normalized character key: lowercase, non-alnum → underscore (e.g. 'Sergeant Cole'→'sergeant_cole')."""
    return re.sub(r"[^a-z0-9]+", "_", (name or "").strip().lower()).strip("_")


def _context_types():
    """Import CharacterProfile/Relationship whether loaded as a package or top-level module."""
    try:
        from .context import CharacterProfile, Relationship
    except ImportError:
        from context import CharacterProfile, Relationship  # type: ignore
    return CharacterProfile, Relationship


def _bible_path(story_id: str) -> Path:
    return STORY_BOUND / f"{story_id}.bible_v1.json"


def _contract_path(story_id: str) -> Path:
    return STORY_BOUND / f"{story_id}.contract.json"


def load_seed_bound_context(story_id: str):
    """Return (characters, relationships, meta) parsed from the seed-bound files.

    Empty lists on missing/invalid files (OFF-safe). ``meta`` records provenance so callers can
    see these came from the human seed (not auto-generated) WITHOUT treating them as enforcement.
    """
    CharacterProfile, Relationship = _context_types()

    sid = str(story_id or "").strip()
    characters: list[CharacterProfile] = []
    relationships: list[Relationship] = []
    meta: dict = {"source": "seed_bound", "bible": False, "contract": False,
                  "alias_conflicts": [], "provenance": "human_seed"}
    if not sid:
        return characters, relationships, meta

    # --- identities from bible_v1.json core_characters ---
    bpath = _bible_path(sid)
    pov_keys: list[str] = []
    if bpath.exists():
        try:
            bible = json.loads(bpath.read_text(encoding="utf-8"))
        except Exception:
            bible = {}
        core = bible.get("core_characters") if isinstance(bible, dict) else None
        if isinstance(core, list):
            meta["bible"] = True
            for c in core:
                if not isinstance(c, dict):
                    continue
                role = str(c.get("role") or "").strip()
                if role.lower() in _NON_PERSON_ROLES:
                    continue
                en = str(c.get("en") or "").strip()
                vi = str(c.get("vi") or en).strip()
                if not (en or vi):
                    continue
                key = _key(en or vi)
                pronoun = str(c.get("pronoun") or "").strip()
                self_addr = str(c.get("self") or "").strip()
                speech = f"tự xưng: {self_addr}" if self_addr else ""
                is_pov = role.upper() in {"MC", "POV", "PROTAGONIST"}
                if is_pov:
                    pov_keys.append(key)
                characters.append(CharacterProfile(
                    key=key,
                    source_names=list(dict.fromkeys(s for s in (vi, en) if s)),
                    name_vi=vi or en,
                    gender="unknown",
                    role=role,
                    narrator_reference={"neutral": pronoun} if pronoun else {},
                    speech_style=speech,
                ))
    meta["pov_keys"] = pov_keys

    # --- directional addressing from contract.json pairs ---
    cpath = _contract_path(sid)
    if cpath.exists():
        try:
            contract = json.loads(cpath.read_text(encoding="utf-8"))
        except Exception:
            contract = {}
        pairs = contract.get("pairs") if isinstance(contract, dict) else None
        if isinstance(pairs, list):
            meta["contract"] = True
            for p in pairs:
                if not isinstance(p, dict):
                    continue
                spk = _key(str(p.get("speaker") or ""))
                adr = _key(str(p.get("addressee") or ""))
                if not (spk and adr):
                    continue
                relationships.append(Relationship(
                    speaker=spk,
                    addressee=adr,
                    self_pronoun=str(p.get("self") or ""),
                    you_pronoun=str(p.get("you") or ""),
                    third_reference="",
                    tone=str(p.get("note") or "").strip()[:40] or "seed",
                    forbidden_you=[str(x) for x in (p.get("forbidden_you") or []) if x],
                    note=str(p.get("note") or ""),
                ))
        fn = contract.get("forbidden_narrator") if isinstance(contract, dict) else None
        if isinstance(fn, list):
            meta["forbidden_narrator"] = [str(x) for x in fn if x]

    _drop_alias_conflicts(characters, meta)
    return characters, relationships, meta


def _drop_alias_conflicts(characters: list, meta: dict) -> None:
    """If one surface maps to >1 character key, drop it from every character's surfaces so the
    resolver keeps it ambiguous (UNKNOWN) rather than binding to an arbitrary one."""
    surface_to_keys: dict[str, set[str]] = {}
    for c in characters:
        for s in c.all_surfaces:
            surface_to_keys.setdefault(s.lower(), set()).add(c.key)
    conflicts = {s for s, keys in surface_to_keys.items() if len(keys) > 1}
    if not conflicts:
        return
    meta["alias_conflicts"] = sorted(conflicts)
    for c in characters:
        c.source_names = [s for s in c.source_names if s.lower() not in conflicts]


def _bootstrap_path(story_id: str) -> Path:
    return PILOT_CONTRACTS / f"{story_id}.pilot_contract.json"


def _field(v, key="value", default=""):
    """Bootstrap fields are {value,state,confidence,provenance} dicts (or bare scalars)."""
    if isinstance(v, dict):
        return v.get(key, default)
    return v if key == "value" else default


def load_bootstrap_contract_context(story_id: str):
    """Return (characters, relationships, meta) from the deterministic char-map bootstrap output
    (`.agent/pilot_contracts/{id}.pilot_contract.json`). Reuses the EXISTING bootstrap — no new
    parser. Everything here is STATED (auto char-map), carries provenance + chapter bounds, and is
    NEVER promoted to verified: it feeds the resolver's predictive context only.
    """
    CharacterProfile, Relationship = _context_types()
    characters: list = []
    relationships: list = []
    meta: dict = {"source": "bootstrap_charmap", "provenance": "charmap_stated",
                  "state": "stated", "alias_conflicts": [], "chapter_bounds": {},
                  "relationship_bounds": {}}
    sid = str(story_id or "").strip()
    bpath = _bootstrap_path(sid)
    if not sid or not bpath.exists():
        return characters, relationships, meta
    try:
        data = json.loads(bpath.read_text(encoding="utf-8"))
    except Exception:
        return characters, relationships, meta
    if not isinstance(data, dict):
        return characters, relationships, meta

    alias_map: dict[str, list[str]] = {}
    for a in data.get("aliases") or []:
        if isinstance(a, dict) and a.get("canonical"):
            alias_map.setdefault(str(a["canonical"]), []).append(str(a.get("alias") or ""))

    for c in data.get("characters") or []:
        if not isinstance(c, dict):
            continue
        cid = str(c.get("character_id") or "").strip()
        if not cid:
            continue
        pronoun = str(_field(c.get("third_person_ref")) or "")
        self_addr = str(_field(c.get("self_pronoun")) or "")
        role = str(_field(c.get("role")) or "")
        surfaces = [cid] + [s for s in (c.get("aliases") or []) if s] + \
                   [s for s in alias_map.get(cid, []) if s]
        characters.append(CharacterProfile(
            key=_key(cid),
            source_names=list(dict.fromkeys(s for s in surfaces if s)),
            name_vi=cid,
            gender=str(_field(c.get("gender")) or "unknown"),
            role=role,
            narrator_reference={"neutral": pronoun} if pronoun else {},
            speech_style=f"tự xưng: {self_addr}" if self_addr else "",
        ))
        meta["chapter_bounds"][_key(cid)] = [c.get("first_chapter"), c.get("last_chapter")]

    for r in data.get("relationships") or []:
        if not isinstance(r, dict):
            continue
        spk = _key(str(r.get("speaker") or ""))
        adr = _key(str(r.get("addressee") or ""))
        if not (spk and adr):
            continue
        # chapter validity range of this addressing pair (None,None = undetermined evidence chapter)
        rng = r.get("chapter_range") or [None, None]
        try:
            lo = rng[0] if isinstance(rng, (list, tuple)) and len(rng) >= 1 else None
            hi = rng[1] if isinstance(rng, (list, tuple)) and len(rng) >= 2 else None
        except Exception:
            lo = hi = None
        meta["relationship_bounds"][(spk, adr)] = [lo, hi]
        note = str(_field(r.get("register"), "provenance") or _field(r.get("register")) or "")
        relationships.append(Relationship(
            speaker=spk, addressee=adr,
            self_pronoun=str(_field(r.get("self_pronoun")) or ""),
            you_pronoun=str(_field(r.get("you_pronoun")) or ""),
            third_reference="",
            tone=str(_field(r.get("register")) or "stated")[:40],
            forbidden_you=[str(x) for x in (r.get("forbidden_you") or []) if x],
            note=note,
        ))

    _drop_alias_conflicts(characters, meta)
    us = data.get("unknown_summary") or {}
    meta["verified_relationships"] = us.get("verified_relationships", 0)
    return characters, relationships, meta


def enrich_context_from_seed_bound(ctx: "StoryContext") -> int:
    """Populate ctx.characters/relationships IFF ctx.characters is empty. Prefers the human
    seed-bound bible/contract (verified provenance); falls back to the char-map bootstrap (STATED)
    when no seed-bound files exist (e.g. Regressor). Returns number of characters added."""
    if getattr(ctx, "characters", None):
        return 0  # never clobber memory_dir-loaded identity
    sid = getattr(ctx, "story_id", "")
    chars, rels, meta = load_seed_bound_context(sid)
    if not chars and not rels:
        chars, rels, meta = load_bootstrap_contract_context(sid)  # Regressor path (reuse bootstrap)
    if not chars and not rels:
        return 0
    ctx.characters = chars
    # append relationships without duplicating existing directional pairs
    existing = {(r.speaker, r.addressee) for r in getattr(ctx, "relationships", [])}
    for r in rels:
        if (r.speaker, r.addressee) not in existing:
            ctx.relationships.append(r)
    # stash provenance for observability (does NOT drive enforcement)
    try:
        ctx.seed_context_meta = meta  # type: ignore[attr-defined]
    except Exception:
        pass
    return len(chars)


# ---------------------------------------------------------------------------------------------
# TP P3 preflight — chapter-safe context filter (conservative; CPU-only; benchmark pre-step)
# ---------------------------------------------------------------------------------------------
# GPT blocker before any GPU Context Benchmark: a resolver context assembled from the WHOLE story
# would leak future-chapter facts into a chunk being evaluated at an early chapter — inflating
# accuracy and spoiling content. This filter trims the enriched context to what is knowable at a
# target chapter, keeping three timelines DISTINCT (GPT):
#   1. appearance  — the chapter a character first appears (identity becomes knowable).
#   2. evidence    — the chapter a FACT's supporting evidence is observed (often UNKNOWN for a
#                    char-map bootstrap: the map samples surfaces, it does not date each fact).
#   3. validity    — the chapter range in which a relationship / addressing is in effect.
# Conservative rules:
#   * A character APPEARS after the target chapter  -> dropped (future identity leak).
#   * A character's appearance is UNDETERMINED       -> identity kept (a name is low-spoiler), but
#     every derived fact is flagged evidence_chapter=unknown -> a hint, never a certain fact.
#   * A relationship valid-from is after the target  -> dropped (future addressing leak).
#   * A relationship validity is UNDETERMINED        -> dropped (register drives enforcement; an
#     undatable pair must not be used as a certain fact in a temporal benchmark).
#   * A relationship whose speaker or addressee was dropped -> dropped (cannot address an absent
#     character).
# This never promotes anything: it only removes / flags. It is a pure function the benchmark calls
# on the enriched context; it does not touch load_story_context, so the runtime flag stays OFF-safe.

def _bound_lo(bounds, key, default=None):
    v = (bounds or {}).get(key)
    if isinstance(v, (list, tuple)) and v:
        return v[0]
    return default


def filter_context_for_chapter(characters, relationships, meta, chapter, *,
                               keep_undetermined_identity: bool = True,
                               seed_verified_story_wide: bool = False):
    """Return (kept_characters, kept_relationships, report) trimmed to what is knowable at
    ``chapter`` under the conservative rules above.

    ``report`` separates the three timelines so the benchmark can state the ACTUAL in-context
    character count (not the raw 25/16) and audit what was dropped as future / undetermined.

    ``seed_verified_story_wide`` (default False = strict): when True AND ``meta['source']`` is the
    human-curated ``seed_bound`` bible/contract, an undated relationship is treated as valid from
    chapter 1 (a human curator asserted a persistent relationship fact, not a plot reveal) instead
    of being dropped. It NEVER applies to the ``bootstrap_charmap`` STATED source — an auto-sampled
    pair with no evidence chapter stays dropped. This is a reviewable knob, OFF by default, so the
    strict result is always the baseline.
    """
    try:
        ch = int(chapter)
    except Exception:
        ch = None
    char_bounds = (meta or {}).get("chapter_bounds") or {}
    rel_bounds = (meta or {}).get("relationship_bounds") or {}

    kept_chars = []
    report = {
        "chapter": ch,
        "source": (meta or {}).get("source"),
        "characters_total": len(characters or []),
        "characters_in_scope": [],      # appearance <= chapter (facts still evidence-undated)
        "characters_undetermined": [],  # appearance unknown -> identity hint only
        "characters_future_dropped": [],
        "relationships_total": len(relationships or []),
        "relationships_in_scope": [],
        "relationships_undetermined_dropped": [],
        "relationships_undetermined_seed_story_wide": [],  # kept only via seed_verified_story_wide
        "relationships_future_dropped": [],
        "relationships_absent_endpoint_dropped": [],
        # every retained fact from this source is evidence-undated unless a per-field evidence
        # chapter is supplied (the char-map bootstrap supplies none) -> not a certain fact.
        "evidence_dated": False,
    }

    dropped_keys = set()
    for c in characters or []:
        appear = _bound_lo(char_bounds, c.key, None)
        if ch is not None and appear is not None and appear > ch:
            report["characters_future_dropped"].append(c.key)
            dropped_keys.add(c.key)
            continue
        if appear is None:
            report["characters_undetermined"].append(c.key)
            if not keep_undetermined_identity:
                dropped_keys.add(c.key)
                continue
        else:
            report["characters_in_scope"].append(c.key)
        kept_chars.append(c)

    kept_keys = {c.key for c in kept_chars}
    kept_rels = []
    for r in relationships or []:
        pair = (r.speaker, r.addressee)
        # an addressing pair needs both endpoints present in the chapter-safe context (an endpoint
        # that is future-dropped or simply absent cannot be addressed yet)
        if r.speaker not in kept_keys or r.addressee not in kept_keys:
            report["relationships_absent_endpoint_dropped"].append(pair)
            continue
        valid_from = _bound_lo(rel_bounds, pair, None)
        if valid_from is None:
            is_seed = (meta or {}).get("source") == "seed_bound"
            if seed_verified_story_wide and is_seed:
                # human-verified persistent relationship, undated -> treat as valid from ch1
                report["relationships_undetermined_seed_story_wide"].append(pair)
                report["relationships_in_scope"].append(pair)
                kept_rels.append(r)
            else:
                report["relationships_undetermined_dropped"].append(pair)
            continue
        if ch is not None and valid_from > ch:
            report["relationships_future_dropped"].append(pair)
            continue
        report["relationships_in_scope"].append(pair)
        kept_rels.append(r)

    report["characters_kept"] = len(kept_chars)
    report["relationships_kept"] = len(kept_rels)
    return kept_chars, kept_rels, report


def project_identity_only_context(characters, meta, chapter, observed_surfaces=None):
    """TP P3 C1 **strict identity-only** projection (GPT: isolate identity-context value).

    Builds the C1 character set from the chapter-safe filter, then applies GPT's tightened preflight:
      * undated identity is NOT automatically safe — an undated character is kept ONLY when one of
        its surfaces is **directly observed** in the supplied source (`observed_surfaces`);
      * attributes (gender / role / narrator_reference / speech_style) and unobserved aliases are
        **stripped** — they lack as-of evidence, so only NAMES survive;
      * relationships are excluded entirely (strict C1 carries no register pairs).
    Returns ``(identity_characters, report)`` with an exact included / excluded audit (key + reason),
    so the benchmark can log precisely what entered C1 and why. Never promotes anything.
    """
    CharacterProfile, _ = _context_types()
    kept, _rels, rep = filter_context_for_chapter(characters, [], meta, chapter)
    char_bounds = (meta or {}).get("chapter_bounds") or {}
    obs = {s.lower() for s in (observed_surfaces or []) if s}
    have_obs = observed_surfaces is not None

    identity = []
    included, excluded = [], []
    for c in kept:
        dated = _bound_lo(char_bounds, c.key, None) is not None
        surf_obs = [s for s in c.source_names if s.lower() in obs] if have_obs else list(c.source_names)
        if not dated and have_obs and not surf_obs:
            excluded.append({"key": c.key, "reason": "undated_unobserved"})
            continue
        # names-only: observed surfaces when we have an observation set, else the canonical name
        names = list(dict.fromkeys(surf_obs)) if surf_obs else ([c.name_vi] if c.name_vi else [])
        if not names:
            excluded.append({"key": c.key, "reason": "no_surface"})
            continue
        identity.append(CharacterProfile(
            key=c.key, source_names=names, name_vi=c.name_vi,
            gender="", role="", narrator_reference={}, speech_style=""))
        included.append({"key": c.key, "reason": "dated" if dated else "observed",
                         "surfaces": names})

    report = {
        "chapter": rep["chapter"],
        "source": (meta or {}).get("source"),
        "raw_characters": len(characters or []),
        "identity_count": len(identity),
        "included": included,
        "excluded_undated_unobserved": [e["key"] for e in excluded
                                        if e["reason"] == "undated_unobserved"],
        "excluded_other": [e for e in excluded if e["reason"] != "undated_unobserved"],
        "future_dropped": rep["characters_future_dropped"],
        "undated_total": len(rep["characters_undetermined"]),
        "attributes_stripped": True,
        "relationships_excluded": True,
        "observation_gated": have_obs,
    }
    return identity, report
