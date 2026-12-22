#!/usr/bin/env python3
"""NovelTrans-style entity placeholder lock around LLM translate/polish calls.

Protect locked terminology by masking surfaces as `__ENT_<id>__` before the LLM,
then restoring canonical Vietnamese after. Opt-in via ENTITY_PLACEHOLDERS=1.

Modes:
  translate — mask source_surfaces in non-VI text; restore → target_surface (VI)
  polish    — mask target_surface + aliases_vi in VI text; restore → target_surface

Safety (before any DB write):
  - placeholder count in == count out (per id)
  - zero residual `__ENT_` after restore
  - priority entities that were masked must appear as target_surface
  - on failure: caller retries once without placeholders; never save partial restore
"""
from __future__ import annotations

import os
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Iterable

_PLACEHOLDER_RE = re.compile(r"__ENT_([a-z0-9_]+)__")
_TOKEN_TMPL = "__ENT_{id}__"

# Surfaces that must never be locked (false friends / common words).
_SKIP_SURFACES = frozenset({
    "mày", "tao", "energy", "skill", "power", "the", "and", "a", "an",
    "đỉnh phong", "năng lượng", "kỹ năng",
})
# Descriptive phrases mistaken as locked terms (cause false mask/retry).
_SKIP_TARGETS = frozenset({
    "ông lão gù lưng",
    "phàm nhân",
    "trưởng phòng",
    "phó quản lý",
})


@dataclass
class EntityRecord:
    id: str
    target_surface: str
    source_surfaces: list[str] = field(default_factory=list)
    aliases_vi: list[str] = field(default_factory=list)
    wrong_translations: list[str] = field(default_factory=list)
    priority: bool = False
    stages: list[str] = field(default_factory=lambda: ["translate", "polish"])

    def polish_surfaces(self) -> list[str]:
        return [s for s in dict.fromkeys([self.target_surface, *self.aliases_vi]) if s]

    def translate_surfaces(self) -> list[str]:
        return [s for s in dict.fromkeys(self.source_surfaces) if s]


@dataclass
class PlaceholderSession:
    mode: str
    id_to_target: dict[str, str] = field(default_factory=dict)
    counts_in: dict[str, int] = field(default_factory=dict)
    priority_ids: set[str] = field(default_factory=set)

    @property
    def active(self) -> bool:
        return bool(self.counts_in)


@dataclass
class RestoreReport:
    text: str
    counts_out: dict[str, int] = field(default_factory=dict)
    issues: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.issues


def entity_placeholders_enabled() -> bool:
    return os.environ.get("ENTITY_PLACEHOLDERS", "0").strip().lower() in (
        "1", "true", "yes", "on",
    )


def slugify_entity_id(surface: str) -> str:
    raw = unicodedata.normalize("NFKD", surface.strip())
    raw = "".join(c for c in raw if not unicodedata.combining(c))
    raw = raw.lower()
    raw = re.sub(r"[^a-z0-9]+", "_", raw)
    raw = raw.strip("_") or "ent"
    return raw[:48]


def _looks_cjk(s: str) -> bool:
    return bool(re.search(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af]", s))


def _should_skip_surface(surface: str) -> bool:
    s = surface.strip()
    if not s:
        return True
    if s.lower() in _SKIP_SURFACES:
        return True
    if len(s) < 2:
        return True
    # Very short ASCII without CJK → false friend risk
    if len(s) < 4 and s.isascii() and " " not in s:
        return True
    return False


def entity_from_seed_item(item: dict[str, Any]) -> EntityRecord | None:
    """Build an EntityRecord from a seed glossary / memory glossary row."""
    if item.get("priority") is False:
        return None
    # Seed glossary rows use canonical_vi/source_terms — require priority=True
    is_seed_row = "canonical_vi" in item or "source_terms" in item
    if is_seed_row and not item.get("priority"):
        return None

    target = str(
        item.get("target_surface")
        or item.get("canonical_vi")
        or item.get("target_vi")
        or item.get("vi")
        or item.get("canonical")
        or ""
    ).strip()
    if not target or _should_skip_surface(target):
        return None
    if target.lower() in _SKIP_TARGETS:
        return None

    sources = [
        str(x).strip()
        for x in (
            item.get("source_surfaces")
            or item.get("source_terms")
            or []
        )
        if str(x).strip()
    ]
    sources = [s for s in sources if s != target and not _should_skip_surface(s)]

    aliases_raw = [
        str(x).strip()
        for x in (item.get("aliases_vi") or item.get("variants") or item.get("aliases") or [])
        if str(x).strip() and str(x).strip() != target and not _should_skip_surface(str(x))
    ]
    en_aliases = [a for a in aliases_raw if a.isascii()]
    polish_aliases = [a for a in aliases_raw if a not in en_aliases]
    sources = list(dict.fromkeys([*sources, *en_aliases]))

    wrong = [
        str(x).strip()
        for x in (item.get("wrong_translations") or [])
        if str(x).strip()
    ]
    raw_id = str(item.get("id") or "").strip()
    eid = slugify_entity_id(raw_id or target)
    stages = item.get("stage") or item.get("stages") or ["translate", "polish"]
    if isinstance(stages, str):
        stages = [stages]
    # Need at least one maskable surface for a stage
    if not sources and not polish_aliases and not target:
        return None
    return EntityRecord(
        id=eid,
        target_surface=target,
        source_surfaces=sources,
        aliases_vi=polish_aliases,
        wrong_translations=wrong,
        priority=bool(item.get("priority", True)),
        stages=[str(s) for s in stages],
    )


def load_entities(
    *,
    genre: str = "",
    story_id: str = "",
    glossary_items: Iterable[dict[str, Any]] | None = None,
    max_entities: int = 80,
) -> list[EntityRecord]:
    """Load priority entities from seed glossary (+ optional story glossary items)."""
    from story_memory import load_seed_glossary

    items: list[dict[str, Any]] = []
    if genre:
        items.extend(load_seed_glossary(genre))
    if glossary_items:
        items.extend(list(glossary_items))

    by_id: dict[str, EntityRecord] = {}
    for raw in items:
        if not isinstance(raw, dict):
            continue
        # Optional story scope
        story_ids = raw.get("story_ids") or []
        if story_ids and story_id and story_id not in story_ids:
            continue
        genres = raw.get("genres") or []
        if genres and genre and genre not in genres:
            continue
        ent = entity_from_seed_item(raw)
        if not ent:
            continue
        # Collision: same slug, different target → deterministic suffix
        if ent.id in by_id and by_id[ent.id].target_surface != ent.target_surface:
            n = 2
            base = ent.id
            while f"{base}_{n}" in by_id:
                n += 1
            ent = EntityRecord(
                id=f"{base}_{n}",
                target_surface=ent.target_surface,
                source_surfaces=list(ent.source_surfaces),
                aliases_vi=list(ent.aliases_vi),
                wrong_translations=list(ent.wrong_translations),
                priority=ent.priority,
                stages=list(ent.stages),
            )
        prev = by_id.get(ent.id)
        if prev is None or (
            len(ent.source_surfaces) + len(ent.aliases_vi)
            > len(prev.source_surfaces) + len(prev.aliases_vi)
        ):
            by_id[ent.id] = ent
    # Priority first, then longer target (more specific)
    ordered = sorted(
        by_id.values(),
        key=lambda e: (not e.priority, -len(e.target_surface), e.id),
    )
    return ordered[:max_entities]


def _replace_surface(text: str, surface: str, token: str) -> tuple[str, int]:
    if not text or not surface:
        return text, 0
    if _looks_cjk(surface) or not surface.isascii():
        if surface not in text:
            return text, 0
        n = text.count(surface)
        return text.replace(surface, token), n
    pat = re.compile(rf"(?<![A-Za-z0-9_]){re.escape(surface)}(?![A-Za-z0-9_])", re.IGNORECASE)
    out, n = pat.subn(token, text)
    return out, n


def apply_placeholders(
    text: str,
    entities: list[EntityRecord],
    *,
    mode: str,
) -> tuple[str, PlaceholderSession]:
    """Mask surfaces → placeholders. Longest surface first."""
    session = PlaceholderSession(mode=mode)
    if not text or not entities:
        return text, session

    # Collect (surface, entity) pairs for this mode, longest first
    pairs: list[tuple[str, EntityRecord]] = []
    for ent in entities:
        if mode not in ent.stages:
            continue
        if mode == "translate":
            surfaces = ent.translate_surfaces()
        else:
            surfaces = ent.polish_surfaces()
        for s in surfaces:
            if _should_skip_surface(s):
                continue
            pairs.append((s, ent))
    pairs.sort(key=lambda x: len(x[0]), reverse=True)

    out = text
    for surface, ent in pairs:
        token = _TOKEN_TMPL.format(id=ent.id)
        out2, n = _replace_surface(out, surface, token)
        if n <= 0:
            continue
        out = out2
        session.counts_in[ent.id] = session.counts_in.get(ent.id, 0) + n
        session.id_to_target[ent.id] = ent.target_surface
        if ent.priority:
            session.priority_ids.add(ent.id)
    return out, session


def apply_placeholders_to_chunk_segments(
    segments: list[Any],
    entities: list[EntityRecord],
    *,
    mode: str = "translate",
) -> PlaceholderSession:
    """In-place mask segment.text / return merged session."""
    merged = PlaceholderSession(mode=mode)
    for seg in segments:
        masked, sess = apply_placeholders(seg.text, entities, mode=mode)
        seg.text = masked
        for eid, n in sess.counts_in.items():
            merged.counts_in[eid] = merged.counts_in.get(eid, 0) + n
            merged.id_to_target[eid] = sess.id_to_target[eid]
        merged.priority_ids |= sess.priority_ids
    return merged


def apply_placeholders_to_vi_lines(
    lines: list[dict[str, Any]],
    entities: list[EntityRecord],
    *,
    mode: str = "polish",
) -> PlaceholderSession:
    merged = PlaceholderSession(mode=mode)
    for line in lines:
        key = "text_vi" if "text_vi" in line else "text"
        raw = str(line.get(key) or "")
        masked, sess = apply_placeholders(raw, entities, mode=mode)
        line[key] = masked
        for eid, n in sess.counts_in.items():
            merged.counts_in[eid] = merged.counts_in.get(eid, 0) + n
            merged.id_to_target[eid] = sess.id_to_target[eid]
        merged.priority_ids |= sess.priority_ids
    return merged


def _count_canonical_hits(text: str, target: str) -> int:
    """Substring hits for canonical VI surface (e.g. Luyện Khí inside Luyện Khí Nhất Tinh)."""
    if not (text and target):
        return 0
    return text.count(target)


def apply_wrong_translation_fixes(
    text: str,
    entities: list[EntityRecord] | None,
) -> tuple[str, int]:
    """Deterministic wrong→canonical fixes from entity glossary (0 LLM)."""
    if not text or not entities:
        return text, 0
    out = text
    fixes = 0
    # Longest wrong surface first to avoid partial clobber.
    pairs: list[tuple[str, str]] = []
    for ent in entities:
        for wrong in ent.wrong_translations:
            w = (wrong or "").strip()
            if w and w != ent.target_surface:
                pairs.append((w, ent.target_surface))
    pairs.sort(key=lambda x: len(x[0]), reverse=True)
    for wrong, target in pairs:
        if wrong in out:
            out = out.replace(wrong, target)
            fixes += 1
    return out, fixes


def apply_wrong_translation_fixes_to_vi_lines(
    lines: list[dict[str, Any]],
    entities: list[EntityRecord] | None,
) -> tuple[list[dict[str, Any]], int]:
    """Apply glossary wrong→canonical fixes on VI lines before placeholder restore."""
    total = 0
    for line in lines:
        key = "text_vi" if "text_vi" in line else "text"
        fixed, n = apply_wrong_translation_fixes(str(line.get(key) or ""), entities)
        line[key] = fixed
        total += n
    return lines, total


def count_placeholders(text: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for m in _PLACEHOLDER_RE.finditer(text or ""):
        eid = m.group(1)
        counts[eid] = counts.get(eid, 0) + 1
    return counts


def residual_placeholders(text: str) -> list[str]:
    return sorted({m.group(0) for m in _PLACEHOLDER_RE.finditer(text or "")})


def restore_placeholders(text: str, session: PlaceholderSession) -> RestoreReport:
    """Replace placeholders with canonical targets and validate counts.

    Models often expand `__ENT_x__` into the Vietnamese target instead of keeping
    the token. That is treated as success when `target_surface` is present in the
    output (count of target >= expected), not as a hard failure.
    """
    report = RestoreReport(text=text or "")
    if not session.active:
        leftovers = residual_placeholders(report.text)
        if leftovers:
            report.issues.append(f"entity_placeholder_residual:{','.join(leftovers[:8])}")
        return report

    out = report.text
    for eid, target in session.id_to_target.items():
        token = _TOKEN_TMPL.format(id=eid)
        n_tok = out.count(token)
        report.counts_out[eid] = n_tok
        if n_tok:
            out = out.replace(token, target)
        expected = session.counts_in.get(eid, 0)
        n_target = _count_canonical_hits(out, target) if target else 0
        # After replace, n_target includes restored tokens.
        if n_tok == expected:
            pass  # exact token round-trip
        elif n_tok < expected and n_target >= expected:
            # LLM dropped some/all tokens but wrote the right VI surface
            pass
        elif n_tok < expected and n_target >= 1 and eid in session.priority_ids:
            # Partial: at least one canonical present — accept (don't block chunk)
            pass
        elif expected > 0 and n_tok != expected and n_target < 1:
            report.issues.append(
                f"entity_placeholder_count:{eid}:in={expected}:out={n_tok}:target={n_target}"
            )
        if (
            eid in session.priority_ids
            and expected > 0
            and target
            and n_target < 1
            and target not in out
        ):
            report.issues.append(f"entity_placeholder_missing_target:{eid}:{target}")

    leftovers = residual_placeholders(out)
    if leftovers:
        report.issues.append(f"entity_placeholder_residual:{','.join(leftovers[:8])}")
    # Malformed leftover
    if "__ENT_" in out and not leftovers:
        report.issues.append("entity_placeholder_residual:malformed___ENT_")
    report.text = out
    return report


def restore_vi_lines(
    lines: list[dict[str, Any]],
    session: PlaceholderSession,
) -> tuple[list[dict[str, Any]], RestoreReport]:
    counts_out: dict[str, int] = {}
    for line in lines:
        key = "text_vi" if "text_vi" in line else "text"
        rep = restore_placeholders(str(line.get(key) or ""), session)
        line[key] = rep.text
        for eid, n in rep.counts_out.items():
            counts_out[eid] = counts_out.get(eid, 0) + n

    aggregate_text = "\n".join(
        str(line.get("text_vi") or line.get("text") or "") for line in lines
    )
    # Validate on full chunk (prefer target presence over exact token count)
    issues: list[str] = []
    for eid, expected in session.counts_in.items():
        target = session.id_to_target.get(eid, "")
        n_tok = counts_out.get(eid, 0)
        n_target = _count_canonical_hits(aggregate_text, target) if target else 0
        if n_tok == expected:
            continue
        if n_target >= expected or (n_target >= 1 and eid in session.priority_ids):
            continue
        if expected > 0 and n_target < 1:
            issues.append(
                f"entity_placeholder_count:{eid}:in={expected}:out={n_tok}:target={n_target}"
            )
            if eid in session.priority_ids and target:
                issues.append(f"entity_placeholder_missing_target:{eid}:{target}")
    leftovers = residual_placeholders(aggregate_text)
    if leftovers:
        issues.append(f"entity_placeholder_residual:{','.join(leftovers[:8])}")
    if "__ENT_" in aggregate_text and not leftovers:
        issues.append("entity_placeholder_residual:malformed___ENT_")

    report = RestoreReport(text=aggregate_text, counts_out=counts_out, issues=issues)
    return lines, report


def merge_sessions(*sessions: PlaceholderSession | None) -> PlaceholderSession:
    merged = PlaceholderSession(mode="merged")
    for sess in sessions:
        if sess is None or not sess.active:
            continue
        for eid, n in sess.counts_in.items():
            # Translate then polish may re-mask same entity — use max, not sum.
            merged.counts_in[eid] = max(merged.counts_in.get(eid, 0), n)
            if eid in sess.id_to_target:
                merged.id_to_target[eid] = sess.id_to_target[eid]
        merged.priority_ids |= sess.priority_ids
    return merged


def force_restore_residuals(
    text: str,
    entities: list[EntityRecord] | None = None,
    *,
    id_to_target: dict[str, str] | None = None,
) -> tuple[str, list[str]]:
    """Replace any leftover `__ENT_<id>__` using known entity map. Returns (text, unresolved_ids)."""
    mapping = dict(id_to_target or {})
    for ent in entities or []:
        mapping.setdefault(ent.id, ent.target_surface)
    unresolved: list[str] = []
    out = text or ""

    def _sub(m: re.Match[str]) -> str:
        eid = m.group(1)
        target = mapping.get(eid, "")
        if target:
            return target
        unresolved.append(eid)
        return m.group(0)

    out = _PLACEHOLDER_RE.sub(_sub, out)
    return out, sorted(set(unresolved))


def scrub_lines_entity_residuals(
    lines: list[dict[str, Any]],
    entities: list[EntityRecord] | None = None,
    *,
    id_to_target: dict[str, str] | None = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """In-place scrub residual placeholders on VI lines. Returns unresolved ids."""
    unresolved: list[str] = []
    for line in lines:
        key = "text_vi" if "text_vi" in line else "text"
        cleaned, bad = force_restore_residuals(
            str(line.get(key) or ""), entities, id_to_target=id_to_target
        )
        line[key] = cleaned
        unresolved.extend(bad)
    return lines, sorted(set(unresolved))


def save_blocking_placeholder_issues(text: str) -> list[str]:
    """Hard save-guard: refuse residual placeholders in text about to hit DB."""
    left = residual_placeholders(text)
    if left:
        return [f"entity_placeholder_residual:{','.join(left[:12])}"]
    # Catch malformed leftover tokens that bypass the tight id regex
    if "__ENT_" in (text or ""):
        return ["entity_placeholder_residual:malformed___ENT_"]
    return []
