"""TP P1-Beta.2 Task B — CPU-only tests for the seed-bound context hand-off.

Covers GPT's required cases: seed-only contract reaches context; partial data without promotion
to enforcement; alias conflicts preserve UNKNOWN; existing identity never clobbered; OFF unchanged.
No DB, no LLM, no network.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

import seed_context_handoff as sch

SOLDIER = "0f3e3695-cb82-4e51-bc60-9d766c206f4e"


# --- minimal ctx stub (no DB) ---------------------------------------------------------------
@dataclass
class _Ctx:
    story_id: str
    characters: list = field(default_factory=list)
    relationships: list = field(default_factory=list)


def _write_bible(tmp: Path, sid: str, core: list, pairs: list | None = None) -> None:
    (tmp / f"{sid}.bible_v1.json").write_text(
        json.dumps({"core_characters": core}), encoding="utf-8")
    if pairs is not None:
        (tmp / f"{sid}.contract.json").write_text(
            json.dumps({"pairs": pairs, "forbidden_narrator": ["hắn"]}), encoding="utf-8")


# --- 1. seed-only contract reaches context (real soldier seed) ------------------------------
def test_seed_only_contract_reaches_context():
    chars, rels, meta = sch.load_seed_bound_context(SOLDIER)
    assert meta["bible"] and meta["contract"]
    names = {c.name_vi for c in chars}
    assert "Edward" in names and "Trung sĩ Cole" in names
    assert "Stonegate" not in names            # city role excluded
    assert meta["pov_keys"] == ["edward"]      # MC identified as POV
    pairs = {(r.speaker, r.addressee): r for r in rels}
    assert pairs[("sergeant_cole", "edward")].you_pronoun == "mày"      # verified hostile pair
    assert pairs[("edward", "sergeant_cole")].you_pronoun == "trung sĩ"  # respectful pair
    assert "mày" in pairs[("edward", "sergeant_cole")].forbidden_you     # forbidden carried


# --- 2. relationships are PREDICTIVE context, never promoted to enforcement ------------------
def test_handoff_does_not_promote_to_verified_enforcement():
    chars, rels, meta = sch.load_seed_bound_context(SOLDIER)
    # the hand-off dataclass is context.Relationship — it carries NO contract_state / verified
    # field, so nothing here can be read as an enforcement instruction by the binding adapter.
    for r in rels:
        assert not hasattr(r, "contract_state")
        assert not hasattr(r, "verified")
    assert meta["provenance"] == "human_seed"   # provenance retained, not "verified instruction"


# --- 3. alias collision → surface dropped so resolver keeps it UNKNOWN -----------------------
def test_alias_conflict_preserves_unknown(tmp_path, monkeypatch):
    monkeypatch.setattr(sch, "STORY_BOUND", tmp_path)
    _write_bible(tmp_path, "sx", [
        {"en": "Rin", "vi": "Rin", "role": "named cast"},
        {"en": "Rin Jr", "vi": "Rin", "role": "named cast"},   # shares surface "Rin"
    ], pairs=[])
    chars, _, meta = sch.load_seed_bound_context("sx")
    assert "rin" in meta["alias_conflicts"]
    for c in chars:                                            # "Rin" removed from both
        assert "Rin" not in c.source_names
        assert "rin" not in [s.lower() for s in c.source_names]


# --- 4. existing identity is never clobbered ------------------------------------------------
def test_enrich_never_clobbers_existing_characters():
    CharacterProfile, _ = sch._context_types()
    ctx = _Ctx(story_id=SOLDIER,
               characters=[CharacterProfile(key="x", source_names=["X"], name_vi="X",
                                            gender="unknown", role="")])
    added = sch.enrich_context_from_seed_bound(ctx)
    assert added == 0
    assert len(ctx.characters) == 1 and ctx.characters[0].key == "x"


def test_enrich_fills_empty_context():
    ctx = _Ctx(story_id=SOLDIER)
    added = sch.enrich_context_from_seed_bound(ctx)
    assert added >= 15 and len(ctx.relationships) == 3
    assert getattr(ctx, "seed_context_meta", {}).get("contract") is True


# --- 5. OFF (default) and missing files are no-ops ------------------------------------------
def test_flag_off_by_default(monkeypatch):
    monkeypatch.delenv("POLISH_SEED_CONTEXT_HANDOFF", raising=False)
    assert sch.seed_context_handoff_enabled() is False


def test_flag_on_values(monkeypatch):
    for v in ("1", "true", "YES", "on"):
        monkeypatch.setenv("POLISH_SEED_CONTEXT_HANDOFF", v)
        assert sch.seed_context_handoff_enabled() is True


def test_missing_files_return_empty(tmp_path, monkeypatch):
    monkeypatch.setattr(sch, "STORY_BOUND", tmp_path)
    chars, rels, meta = sch.load_seed_bound_context("nonexistent")
    assert chars == [] and rels == [] and not meta["bible"] and not meta["contract"]


def test_load_story_context_off_is_unchanged(monkeypatch):
    """Integration: flag OFF → DB-only ctx keeps characters empty (historical behavior)."""
    monkeypatch.delenv("POLISH_SEED_CONTEXT_HANDOFF", raising=False)
    from context import load_story_context
    ctx = load_story_context(story_id=SOLDIER, slug="pilot-soldier",
                             genre="western_fantasy", memory_dir=None, char_map_raw="")
    assert ctx.characters == []


def test_load_story_context_on_enriches(monkeypatch):
    monkeypatch.setenv("POLISH_SEED_CONTEXT_HANDOFF", "1")
    from context import load_story_context
    ctx = load_story_context(story_id=SOLDIER, slug="pilot-soldier",
                             genre="western_fantasy", memory_dir=None, char_map_raw="")
    assert len(ctx.characters) >= 15
    assert any(c.role.upper() == "MC" for c in ctx.characters)


# --- P2: Regressor path (no seed-bound files) → reuse char-map bootstrap, STATED only ----------
REGRESSOR = "1a1af87a-e85e-476f-87b7-1aeac2dadb1d"


def test_regressor_falls_back_to_bootstrap():
    """Regressor has NO seed-bound bible → hand-off reuses the char-map bootstrap output."""
    chars, rels, meta = sch.load_bootstrap_contract_context(REGRESSOR)
    assert len(chars) == 25 and rels
    assert meta["source"] == "bootstrap_charmap" and meta["state"] == "stated"
    names = {c.name_vi for c in chars}
    assert "Deputy Manager Seo" in names and "Chief Oh" in names


def test_regressor_resolver_context_no_longer_empty(monkeypatch):
    monkeypatch.setenv("POLISH_SEED_CONTEXT_HANDOFF", "1")
    from context import load_story_context
    ctx = load_story_context(story_id=REGRESSOR, slug="pilot-regressor",
                             genre="korean_cultivation", memory_dir=None, char_map_raw="")
    assert len(ctx.characters) == 25                       # was 0 before the fix
    assert getattr(ctx, "seed_context_meta", {})["source"] == "bootstrap_charmap"


def test_bootstrap_context_is_stated_not_verified():
    """GPT P2.B: STATED context must NEVER become a verified enforcement permission."""
    chars, rels, meta = sch.load_bootstrap_contract_context(REGRESSOR)
    assert meta["state"] == "stated"
    assert meta["verified_relationships"] == 0            # bootstrap has 0 verified
    # context.Relationship carries no state/verified field → cannot be read as enforcement
    for r in rels:
        assert not hasattr(r, "contract_state") and not hasattr(r, "verified")


def test_bootstrap_stated_yields_no_allow_through_binding_adapter():
    """Actual consumer path: feed a Regressor binding + the bootstrap contract into the enforcement
    adapter → STATED relationships produce NO coarsen ALLOW (stated_shadow)."""
    import json as _json
    from binding_aware_register import (
        LineBinding, apply_contract_to_bindings, classify_line_register,
    )
    contract = _json.loads(
        (sch.PILOT_CONTRACTS / f"{REGRESSOR}.pilot_contract.json").read_text(encoding="utf-8"))
    b = LineBinding(line_id="r1", kind="dialogue", speaker="section_chief_jeon",
                    addressee="deputy_manager_seo", you_pronoun_vi="mày",
                    scene_register="hostile", matrix_locked=True, aligned=True)
    apply_contract_to_bindings({b.line_id: b}, contract)
    decision, _ = classify_line_register(b, "x")
    assert decision.value != "allow"                     # STATED → never enforces


def test_bootstrap_retains_chapter_bounds_and_provenance():
    """GPT P2: chapter-valid evidence + provenance retained (basis for no future-chapter leak)."""
    chars, rels, meta = sch.load_bootstrap_contract_context(REGRESSOR)
    assert meta["provenance"] == "charmap_stated"
    assert meta["chapter_bounds"]                         # per-character [first, last] carried
    assert all(isinstance(v, list) and len(v) == 2 for v in meta["chapter_bounds"].values())


def test_seed_bound_preferred_over_bootstrap(monkeypatch):
    """Soldier has BOTH a seed bible and a bootstrap contract → the verified seed wins."""
    ctx = _Ctx(story_id=SOLDIER)
    sch.enrich_context_from_seed_bound(ctx)
    assert getattr(ctx, "seed_context_meta", {})["source"] == "seed_bound"


def test_bootstrap_missing_returns_empty(tmp_path, monkeypatch):
    monkeypatch.setattr(sch, "PILOT_CONTRACTS", tmp_path)
    chars, rels, meta = sch.load_bootstrap_contract_context("nope")
    assert chars == [] and rels == []


# --- P3 preflight: chapter-safe context filter (no future-chapter leakage) -------------------
def _mk(key, *surfaces):
    CharacterProfile, _ = sch._context_types()
    return CharacterProfile(key=key, source_names=list(surfaces) or [key], name_vi=key,
                            gender="unknown", role="", narrator_reference={}, speech_style="")


def _mkrel(spk, adr):
    _, Relationship = sch._context_types()
    return Relationship(speaker=spk, addressee=adr, self_pronoun="", you_pronoun="",
                        third_reference="", tone="stated", note="")


def test_filter_drops_future_appearance_character():
    chars = [_mk("a"), _mk("b")]
    meta = {"source": "bootstrap_charmap",
            "chapter_bounds": {"a": [1, 5], "b": [10, 12]},
            "relationship_bounds": {}}
    kept, _, rep = sch.filter_context_for_chapter(chars, [], meta, chapter=3)
    assert [c.key for c in kept] == ["a"]
    assert rep["characters_in_scope"] == ["a"]
    assert rep["characters_future_dropped"] == ["b"]      # appears at ch10, benchmarking ch3


def test_filter_keeps_undetermined_identity_but_flags_facts_undated():
    chars = [_mk("x")]
    meta = {"source": "bootstrap_charmap", "chapter_bounds": {}, "relationship_bounds": {}}
    kept, _, rep = sch.filter_context_for_chapter(chars, [], meta, chapter=2)
    assert [c.key for c in kept] == ["x"]                 # identity kept (low-spoiler)
    assert rep["characters_undetermined"] == ["x"]
    assert rep["evidence_dated"] is False                 # facts are hints, not certain


def test_filter_can_drop_undetermined_identity_when_requested():
    chars = [_mk("x")]
    meta = {"source": "bootstrap_charmap", "chapter_bounds": {}, "relationship_bounds": {}}
    kept, _, rep = sch.filter_context_for_chapter(
        chars, [], meta, chapter=2, keep_undetermined_identity=False)
    assert kept == [] and rep["characters_undetermined"] == ["x"]


def test_filter_drops_undetermined_relationship_strict():
    chars = [_mk("a"), _mk("b")]
    rels = [_mkrel("a", "b")]
    meta = {"source": "bootstrap_charmap",
            "chapter_bounds": {"a": [1, 1], "b": [1, 1]},
            "relationship_bounds": {("a", "b"): [None, None]}}
    kept_c, kept_r, rep = sch.filter_context_for_chapter(chars, rels, meta, chapter=5)
    assert kept_r == []                                   # undated register pair -> not a fact
    assert rep["relationships_undetermined_dropped"] == [("a", "b")]


def test_filter_drops_future_relationship():
    chars = [_mk("a"), _mk("b")]
    rels = [_mkrel("a", "b")]
    meta = {"source": "bootstrap_charmap",
            "chapter_bounds": {"a": [1, 1], "b": [1, 1]},
            "relationship_bounds": {("a", "b"): [20, 40]}}
    _, kept_r, rep = sch.filter_context_for_chapter(chars, rels, meta, chapter=5)
    assert kept_r == [] and rep["relationships_future_dropped"] == [("a", "b")]


def test_filter_keeps_in_scope_relationship():
    chars = [_mk("a"), _mk("b")]
    rels = [_mkrel("a", "b")]
    meta = {"source": "bootstrap_charmap",
            "chapter_bounds": {"a": [1, 1], "b": [1, 1]},
            "relationship_bounds": {("a", "b"): [2, 40]}}
    _, kept_r, rep = sch.filter_context_for_chapter(chars, rels, meta, chapter=5)
    assert [(r.speaker, r.addressee) for r in kept_r] == [("a", "b")]
    assert rep["relationships_in_scope"] == [("a", "b")]


def test_filter_drops_relationship_with_absent_endpoint():
    chars = [_mk("a"), _mk("b")]                          # b appears at ch30 -> future-dropped
    rels = [_mkrel("a", "b")]
    meta = {"source": "bootstrap_charmap",
            "chapter_bounds": {"a": [1, 1], "b": [30, 40]},
            "relationship_bounds": {("a", "b"): [1, 40]}}
    kept_c, kept_r, rep = sch.filter_context_for_chapter(chars, rels, meta, chapter=5)
    assert [c.key for c in kept_c] == ["a"]
    assert "b" in rep["characters_future_dropped"]
    assert kept_r == [] and rep["relationships_absent_endpoint_dropped"] == [("a", "b")]


def test_filter_seed_story_wide_recovers_seed_pairs_only():
    """Undated HUMAN-SEED pairs may be treated story-wide; undated BOOTSTRAP pairs never are."""
    chars = [_mk("a"), _mk("b")]
    rels = [_mkrel("a", "b")]
    seed_meta = {"source": "seed_bound", "chapter_bounds": {},
                 "relationship_bounds": {("a", "b"): [None, None]}}
    _, kept_seed, rep_seed = sch.filter_context_for_chapter(
        chars, rels, seed_meta, chapter=1, seed_verified_story_wide=True)
    assert [(r.speaker, r.addressee) for r in kept_seed] == [("a", "b")]
    assert rep_seed["relationships_undetermined_seed_story_wide"] == [("a", "b")]
    # same flag must NOT rescue a STATED bootstrap pair
    boot_meta = {"source": "bootstrap_charmap", "chapter_bounds": {},
                 "relationship_bounds": {("a", "b"): [None, None]}}
    _, kept_boot, _ = sch.filter_context_for_chapter(
        chars, rels, boot_meta, chapter=1, seed_verified_story_wide=True)
    assert kept_boot == []


def test_filter_real_regressor_chapter2_no_leak():
    """Real pilot data: at ch2, no character dated after ch2 leaks in; undated STATED pairs drop."""
    chars, rels, meta = sch.load_bootstrap_contract_context(REGRESSOR)
    kept_c, kept_r, rep = sch.filter_context_for_chapter(chars, rels, meta, chapter=2)
    bounds = meta["chapter_bounds"]
    for c in kept_c:
        appear = (bounds.get(c.key) or [None])[0]
        assert appear is None or appear <= 2            # nothing from a future chapter
    assert kept_r == []                                  # all bootstrap pairs undated -> dropped
    assert rep["characters_kept"] == len(kept_c)


# --- P3 C1 strict identity-only projection (GPT tightened preflight) -------------------------
def test_identity_projection_strips_attributes_and_relationships():
    CharacterProfile, _ = sch._context_types()
    chars = [CharacterProfile(key="seo", source_names=["Seo"], name_vi="Seo", gender="male",
                              role="nhân vật chính", narrator_reference={"neutral": "anh ta"},
                              speech_style="tự xưng: tôi")]
    meta = {"source": "bootstrap_charmap", "chapter_bounds": {"seo": [1, 1]},
            "relationship_bounds": {}}
    ident, rep = sch.project_identity_only_context(chars, meta, chapter=1, observed_surfaces={"seo"})
    assert len(ident) == 1
    c = ident[0]
    assert c.name_vi == "Seo" and c.source_names == ["Seo"]
    assert c.gender == "" and c.role == "" and c.narrator_reference == {} and c.speech_style == ""
    assert rep["attributes_stripped"] and rep["relationships_excluded"]


def test_identity_projection_drops_undated_unobserved():
    CharacterProfile, _ = sch._context_types()
    chars = [CharacterProfile(key="seen", source_names=["Seen"], name_vi="Seen", gender="", role="",
                              narrator_reference={}, speech_style=""),
             CharacterProfile(key="hidden", source_names=["Hidden"], name_vi="Hidden", gender="",
                              role="", narrator_reference={}, speech_style="")]
    meta = {"source": "bootstrap_charmap", "chapter_bounds": {}, "relationship_bounds": {}}
    ident, rep = sch.project_identity_only_context(
        chars, meta, chapter=1, observed_surfaces={"seen"})
    assert [c.key for c in ident] == ["seen"]             # only the observed undated name survives
    assert rep["excluded_undated_unobserved"] == ["hidden"]


def test_identity_projection_keeps_dated_even_if_unobserved():
    CharacterProfile, _ = sch._context_types()
    chars = [CharacterProfile(key="a", source_names=["A"], name_vi="A", gender="", role="",
                              narrator_reference={}, speech_style="")]
    meta = {"source": "bootstrap_charmap", "chapter_bounds": {"a": [1, 1]},
            "relationship_bounds": {}}
    ident, rep = sch.project_identity_only_context(chars, meta, chapter=3, observed_surfaces=set())
    assert [c.key for c in ident] == ["a"]                # dated<=N kept (appearance is evidence)
    assert rep["included"][0]["reason"] == "dated"


def test_identity_projection_excludes_future_character():
    CharacterProfile, _ = sch._context_types()
    chars = [CharacterProfile(key="future", source_names=["Future"], name_vi="Future", gender="",
                              role="", narrator_reference={}, speech_style="")]
    meta = {"source": "bootstrap_charmap", "chapter_bounds": {"future": [50, 60]},
            "relationship_bounds": {}}
    ident, rep = sch.project_identity_only_context(
        chars, meta, chapter=2, observed_surfaces={"future"})
    assert ident == [] and "future" in rep["future_dropped"]   # future identity never leaks
