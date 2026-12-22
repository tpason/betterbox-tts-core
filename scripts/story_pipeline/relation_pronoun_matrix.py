#!/usr/bin/env python3
"""GalTransl-inspired relation pronoun matrix + presence-filtered GPT dictionary.

GalTransl strengths ported here (algorithm concepts, not a code copy):
1. GPT dictionary: Src[TAB]Dst[TAB]Note — character gender/role/relation notes
2. Presence filter: only inject entries whose surfaces appear in the current chunk
3. Dictionary-use check: if src was in source, at least one dst alternative must appear
4. Arinashi-style forbidden surfaces: relation pairs must not use rough pronouns

Seed: story_data/seed_glossaries/relation_pronoun_matrix.json
Optional override: story_memory/<slug>/relation_pronoun_matrix.json
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SEED = ROOT / "story_data" / "seed_glossaries" / "relation_pronoun_matrix.json"

_ROUGH_WORD_RE = re.compile(r"(?<!\w)(mày|tao)(?!\w)", re.IGNORECASE)
_TRUE = frozenset({"1", "true", "yes", "on"})


@dataclass
class RelationMatrixEntry:
    speaker: str
    addressee: str
    self_pronoun: str
    you_pronoun: str
    third_reference: str = ""
    tone: str = "neutral"
    forbidden_you: list[str] = field(default_factory=list)
    note: str = ""
    genres: list[str] = field(default_factory=list)
    story_ids: list[str] = field(default_factory=list)
    name_surfaces: list[str] = field(default_factory=list)

    def surfaces(self) -> list[str]:
        base = [self.speaker, self.addressee, *self.name_surfaces]
        return [s for s in dict.fromkeys(base) if s and s != "office_seniors"]


@dataclass
class GptDictEntry:
    src: str
    dst: str
    note: str = ""
    genres: list[str] = field(default_factory=list)
    story_ids: list[str] = field(default_factory=list)
    aliases: list[str] = field(default_factory=list)

    def search_surfaces(self) -> list[str]:
        return [s for s in dict.fromkeys([self.src, *self.aliases]) if s]

    def dst_alternatives(self) -> list[str]:
        parts = re.split(r"[/|]", self.dst)
        return [p.strip() for p in parts if p.strip()]


@dataclass
class RelationPronounMatrix:
    entries: list[RelationMatrixEntry] = field(default_factory=list)
    gpt_dict: list[GptDictEntry] = field(default_factory=list)


def _matches_scope(
    genres: list[str],
    story_ids: list[str],
    *,
    genre: str,
    story_id: str,
) -> bool:
    if story_ids and story_id and story_id not in story_ids:
        return False
    if genres and genre and genre not in genres:
        # Allow empty genre filter bypass only when story_id matched an explicit list
        if not (story_ids and story_id and story_id in story_ids):
            return False
    return True


def _parse_entry(raw: dict[str, Any]) -> RelationMatrixEntry:
    return RelationMatrixEntry(
        speaker=str(raw.get("speaker") or "").strip(),
        addressee=str(raw.get("addressee") or "").strip(),
        self_pronoun=str(raw.get("self") or raw.get("self_pronoun") or "").strip(),
        you_pronoun=str(raw.get("you") or raw.get("you_pronoun") or "").strip(),
        third_reference=str(raw.get("third_reference") or "").strip(),
        tone=str(raw.get("tone") or "neutral").strip(),
        forbidden_you=[str(x).strip() for x in (raw.get("forbidden_you") or []) if str(x).strip()],
        note=str(raw.get("note") or "").strip(),
        genres=[str(x).strip() for x in (raw.get("genres") or []) if str(x).strip()],
        story_ids=[str(x).strip() for x in (raw.get("story_ids") or []) if str(x).strip()],
        name_surfaces=[str(x).strip() for x in (raw.get("name_surfaces") or []) if str(x).strip()],
    )


def _parse_gpt(raw: dict[str, Any]) -> GptDictEntry:
    return GptDictEntry(
        src=str(raw.get("src") or raw.get("source") or "").strip(),
        dst=str(raw.get("dst") or raw.get("target") or "").strip(),
        note=str(raw.get("note") or "").strip(),
        genres=[str(x).strip() for x in (raw.get("genres") or []) if str(x).strip()],
        story_ids=[str(x).strip() for x in (raw.get("story_ids") or []) if str(x).strip()],
        aliases=[str(x).strip() for x in (raw.get("aliases") or []) if str(x).strip()],
    )


def load_relation_matrix(
    path: str | Path | None = None,
    *,
    genre: str = "",
    story_id: str = "",
) -> RelationPronounMatrix:
    """Load seed (+ optional override path already resolved by caller)."""
    p = Path(path) if path else DEFAULT_SEED
    matrix = RelationPronounMatrix()
    if not p.exists():
        return matrix
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return matrix

    for raw in data.get("entries") or []:
        if not isinstance(raw, dict):
            continue
        entry = _parse_entry(raw)
        if not entry.speaker or not entry.addressee:
            continue
        if not _matches_scope(entry.genres, entry.story_ids, genre=genre, story_id=story_id):
            continue
        matrix.entries.append(entry)

    for raw in data.get("gpt_dict") or []:
        if not isinstance(raw, dict):
            continue
        g = _parse_gpt(raw)
        if not g.src or not g.dst:
            continue
        if not _matches_scope(g.genres, g.story_ids, genre=genre, story_id=story_id):
            continue
        matrix.gpt_dict.append(g)

    return matrix


def merge_seed_and_override(
    *,
    genre: str = "",
    story_id: str = "",
    memory_dir: str | Path | None = None,
) -> RelationPronounMatrix:
    """Seed first, then story override (override wins on same speaker→addressee / src)."""
    # Fleet EN snapshot mode: never reload live seed/override files.
    if (os.environ.get("FLEET_SNAPSHOT_MODE") or "").strip() == "1":
        frozen_path = (os.environ.get("FLEET_SNAPSHOT_MATRIX_JSON") or "").strip()
        if frozen_path and Path(frozen_path).is_file():
            return load_relation_matrix(Path(frozen_path), genre=genre, story_id=story_id)
        return RelationPronounMatrix(entries=[], gpt_dict=[])

    seed = load_relation_matrix(DEFAULT_SEED, genre=genre, story_id=story_id)
    if not memory_dir:
        return seed
    override_path = Path(memory_dir) / "relation_pronoun_matrix.json"
    if not override_path.exists():
        return seed
    ov = load_relation_matrix(override_path, genre=genre, story_id=story_id)
    if not ov.entries and not ov.gpt_dict:
        return seed

    by_pair = {(e.speaker.lower(), e.addressee.lower()): e for e in seed.entries}
    for e in ov.entries:
        by_pair[(e.speaker.lower(), e.addressee.lower())] = e
    by_src = {g.src.lower(): g for g in seed.gpt_dict}
    for g in ov.gpt_dict:
        by_src[g.src.lower()] = g
    return RelationPronounMatrix(
        entries=list(by_pair.values()),
        gpt_dict=list(by_src.values()),
    )


def _surface_in_text(surface: str, text_lower: str) -> bool:
    s = surface.lower().strip()
    if not s:
        return False
    return s in text_lower


def _party_surfaces(entry: RelationMatrixEntry, party: str) -> list[str]:
    if party == "office_seniors":
        return [s for s in entry.name_surfaces if s.lower() not in entry.speaker.lower()]
    party_l = party.lower().strip()
    last = party_l.split()[-1] if party_l.split() else party_l
    out: list[str] = [party]
    for s in entry.name_surfaces:
        sl = s.lower()
        if party_l in sl or sl in party_l or (len(last) > 2 and last in sl):
            out.append(s)
    return list(dict.fromkeys(x for x in out if x))


def pair_present_in_text(entry: RelationMatrixEntry, text: str) -> bool:
    """True when both speaker-side and addressee-side surfaces appear (GalTransl presence)."""
    text_lower = text.lower()
    speaker_ok = any(_surface_in_text(s, text_lower) for s in _party_surfaces(entry, entry.speaker))
    if entry.addressee == "office_seniors":
        office_ok = any(
            k in text_lower for k in ("giám đốc", "trưởng phòng", "chủ tịch", "manager")
        ) or any(_surface_in_text(s, text_lower) for s in _party_surfaces(entry, "office_seniors"))
        return speaker_ok and office_ok
    addressee_ok = any(_surface_in_text(s, text_lower) for s in _party_surfaces(entry, entry.addressee))
    return speaker_ok and addressee_ok


def relevant_relations(matrix: RelationPronounMatrix, text: str) -> list[RelationMatrixEntry]:
    return [e for e in matrix.entries if pair_present_in_text(e, text)]


def relevant_gpt_dict(matrix: RelationPronounMatrix, text: str) -> list[GptDictEntry]:
    """GalTransl CGptDict.gen_prompt presence filter (incl. alias parent chaining)."""
    text_work = text
    text_lower = text.lower()
    used: list[str] = []
    out: list[GptDictEntry] = []
    # Longest search first (GalTransl sort_dic)
    ordered = sorted(matrix.gpt_dict, key=lambda g: max(len(s) for s in g.search_surfaces()), reverse=True)
    for g in ordered:
        hit = False
        for s in g.search_surfaces():
            if s.lower() in text_lower or s in text_work:
                hit = True
                break
        if not hit:
            # Parent of already-used shorter terms (GalTransl used_dic nest)
            for s in g.search_surfaces():
                if any(u in s for u in used if u):
                    hit = True
                    break
        if not hit:
            continue
        out.append(g)
        for s in g.search_surfaces():
            text_work = text_work.replace(s, "")
            used.append(s)
        text_lower = text_work.lower()
    return out


def format_gpt_dict_prompt(entries: Iterable[GptDictEntry]) -> str:
    """GalTransl GPT glossary markdown table."""
    rows = list(entries)
    if not rows:
        return ""
    lines = [
        "# Glossary (GalTransl-style)",
        "| Src | Dst(/Dst2/..) | Note |",
        "| --- | --- | --- |",
    ]
    for g in rows:
        note = f" {g.note}" if g.note else ""
        lines.append(f"| {g.src} | {g.dst} |{note} |")
    return "\n".join(lines)


def format_relation_prompt(entries: Iterable[RelationMatrixEntry]) -> str:
    rows = list(entries)
    if not rows:
        return ""
    lines = ["RELATION_PRONOUN_MATRIX (bắt buộc khi cả hai bên trong đoạn):"]
    for e in rows:
        forb = ", ".join(e.forbidden_you) if e.forbidden_you else "(none)"
        note = f" — {e.note}" if e.note else ""
        lines.append(
            f"- {e.speaker} → {e.addressee}: self={e.self_pronoun}, you={e.you_pronoun}, "
            f"forbidden=[{forb}], tone={e.tone}{note}"
        )
    return "\n".join(lines)


def build_relation_prompt_block(
    *,
    text: str,
    genre: str = "",
    story_id: str = "",
    memory_dir: str | Path | None = None,
    max_relations: int = 12,
    max_gpt: int = 16,
) -> str:
    matrix = merge_seed_and_override(genre=genre, story_id=story_id, memory_dir=memory_dir)
    if not matrix.entries and not matrix.gpt_dict:
        return ""
    parts: list[str] = []
    rels = relevant_relations(matrix, text)[:max_relations]
    gpt = relevant_gpt_dict(matrix, text)[:max_gpt]
    if rels:
        parts.append(format_relation_prompt(rels))
    if gpt:
        parts.append(format_gpt_dict_prompt(gpt))
    return "\n\n".join(parts)


def check_gpt_dict_use(
    *,
    source_text: str,
    dest_text: str,
    entries: Iterable[GptDictEntry],
) -> list[str]:
    """GalTransl check_dic_use: src in source → one of dst alternatives must appear in dest."""
    problems: list[str] = []
    src_l = source_text
    for g in entries:
        if not any(s in src_l for s in g.search_surfaces()):
            continue
        alts = g.dst_alternatives()
        if not alts:
            continue
        if not any(a in dest_text for a in alts):
            problems.append(f"gpt_dict_unused:{g.src}---{g.dst}")
    return problems


def find_forbidden_pronoun_violations(
    text: str,
    entries: Iterable[RelationMatrixEntry],
) -> list[str]:
    """When a known pair is present, flag forbidden second-person pronouns in the chunk."""
    issues: list[str] = []
    for e in entries:
        if not pair_present_in_text(e, text):
            continue
        forb = e.forbidden_you or []
        rough_needed = [f for f in forb if f.lower() in {"mày", "tao"}]
        for word in forb:
            if word.lower() in {"mày", "tao"}:
                continue
            w = (word or "").strip()
            if not w:
                continue
            # Word-boundary for short tokens (cô ⊂ công); multi-word keep substring.
            if " " in w or len(w) > 4:
                hit = w in text
            else:
                hit = bool(re.search(rf"(?<!\w){re.escape(w)}(?!\w)", text, re.IGNORECASE))
            if hit:
                issues.append(
                    f"relation_forbidden:{e.speaker}->{e.addressee}:{w}"
                )
        if rough_needed and _ROUGH_WORD_RE.search(text):
            # Count real rough pronouns (caller may re-check with soft_voice mask)
            n = len(_ROUGH_WORD_RE.findall(text))
            if n > 0:
                issues.append(
                    f"relation_rough_pronoun:{e.speaker}->{e.addressee}:count={n}"
                )
    return issues


def primary_pronoun(field: str) -> str:
    """First alternative from `tôi|ta` / `anh|huynh` style matrix fields."""
    parts = re.split(r"[|/]", field or "")
    return (parts[0] or "").strip()


def _normalize_label(value: str) -> str:
    return re.sub(r"\s+", " ", (value or "").strip().lower())


def _label_matches_party(label: str, party: str, entry: RelationMatrixEntry) -> bool:
    """True when resolver label matches matrix party via name / surfaces / office titles."""
    lab = _normalize_label(label)
    if not lab:
        return False
    if party == "office_seniors":
        if any(
            k in lab
            for k in (
                "giám đốc",
                "trưởng phòng",
                "chủ tịch",
                "manager",
                "director",
                "office",
                "senior",
            )
        ):
            return True
        speaker_l = _normalize_label(entry.speaker)
        for s in entry.name_surfaces:
            sn = _normalize_label(s)
            if not sn or speaker_l and speaker_l in sn:
                continue
            if sn == lab or sn in lab or lab in sn:
                return True
        return False
    for s in _party_surfaces(entry, party):
        sn = _normalize_label(s)
        if not sn:
            continue
        if sn == lab or sn in lab or lab in sn:
            return True
        last = sn.split()[-1] if sn.split() else sn
        if len(last) > 2 and last in lab:
            return True
    return False


def lookup_pair(
    speaker: str,
    addressee: str,
    *,
    genre: str = "",
    story_id: str = "",
    memory_dir: str | Path | None = None,
) -> RelationMatrixEntry | None:
    """Return matrix entry for speaker→addressee, or None."""
    if not (speaker or "").strip() or not (addressee or "").strip():
        return None
    matrix = merge_seed_and_override(
        genre=genre, story_id=story_id, memory_dir=memory_dir
    )
    for entry in matrix.entries:
        if _label_matches_party(speaker, entry.speaker, entry) and _label_matches_party(
            addressee, entry.addressee, entry
        ):
            return entry
    return None


def apply_matrix_lock_to_turns(
    turns: Iterable[dict[str, Any]],
    *,
    genre: str = "",
    story_id: str = "",
    memory_dir: str | Path | None = None,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Override self/you from matrix when pair matches. Returns (turns, hit/miss stats)."""
    out: list[dict[str, Any]] = []
    hits = 0
    misses = 0
    for raw in turns or []:
        turn = dict(raw or {})
        speaker = str(turn.get("speaker") or "").strip()
        addressee = str(turn.get("addressee") or "").strip()
        entry = lookup_pair(
            speaker,
            addressee,
            genre=genre,
            story_id=story_id,
            memory_dir=memory_dir,
        )
        if entry is not None:
            hits += 1
            turn["self_pronoun_vi"] = primary_pronoun(entry.self_pronoun)
            turn["you_pronoun_vi"] = primary_pronoun(entry.you_pronoun)
            turn["forbidden_you"] = list(entry.forbidden_you)
            turn["matrix_locked"] = True
            turn["matrix_tone"] = entry.tone
            if entry.note:
                turn["matrix_note"] = entry.note
        else:
            if speaker and addressee:
                misses += 1
            turn.setdefault("matrix_locked", False)
        out.append(turn)
    return out, {"hits": hits, "misses": misses}


def relation_register_block_enabled() -> bool:
    """Eval/opt-in: promote relation register hits to blocking (default off)."""
    raw = os.environ.get("QUALITY_BLOCK_RELATION_REGISTER", "").strip().lower()
    return raw in _TRUE


def collect_relation_register_issues(
    text: str,
    *,
    genre: str = "",
    story_id: str = "",
    memory_dir: str | Path | None = None,
) -> list[str]:
    """Single source of truth for relation forbidden / rough hits on polished text."""
    if not (text or "").strip():
        return []
    matrix = merge_seed_and_override(
        genre=genre, story_id=story_id, memory_dir=memory_dir
    )
    active = relevant_relations(matrix, text)
    return find_forbidden_pronoun_violations(text, active)


def merge_relation_register_into_lists(
    text: str,
    *,
    genre: str = "",
    story_id: str = "",
    memory_dir: str | Path | None = None,
    blocking: list[str] | None = None,
    warnings: list[str] | None = None,
) -> tuple[list[str], list[str]]:
    """Append relation issues as blocking (env on) or warnings (default)."""
    blocking_out = list(blocking or [])
    warnings_out = list(warnings or [])
    issues = collect_relation_register_issues(
        text, genre=genre, story_id=story_id, memory_dir=memory_dir
    )
    promote = relation_register_block_enabled()
    for issue in issues:
        code = issue if issue.startswith("register:") else f"register:{issue}"
        if promote:
            if code not in blocking_out:
                blocking_out.append(code)
        elif code not in warnings_out and code not in blocking_out:
            warnings_out.append(code)
    return blocking_out, warnings_out


_ROUGH_TONES = frozenset({"hostile", "street", "enemy"})
_WORD_BOUNDARY_FORBIDDEN = frozenset({"mày", "tao", "cô", "bạn", "anh", "em", "cậu"})


def _word_replace(text: str, word: str, replacement: str) -> tuple[str, int]:
    """Case-aware word replace; multi-word surfaces use plain substring."""
    if not word or not replacement or word == replacement:
        return text, 0
    if " " in word or len(word) > 6 and word not in _WORD_BOUNDARY_FORBIDDEN:
        if word not in text:
            return text, 0
        return text.replace(word, replacement), text.count(word)
    pat = re.compile(rf"(?<!\w){re.escape(word)}(?!\w)", re.IGNORECASE)

    def _sub(m: re.Match[str]) -> str:
        src = m.group(0)
        if src.isupper():
            return replacement.upper()
        if src[:1].isupper():
            return replacement[:1].upper() + replacement[1:]
        return replacement

    out, n = pat.subn(_sub, text)
    return out, n


def apply_relation_forbidden_mop(
    text: str,
    *,
    genre: str = "",
    story_id: str = "",
    memory_dir: str | Path | None = None,
) -> tuple[str, dict[str, str]]:
    """Deterministic mop: when a matrix pair is present, scrub forbidden_you surfaces.

    Rough mày/tao are mopped only for non-hostile tones (office/mentor/hyung).
    Title-like forbidden (cô/bạn/Tiểu thư) always mop when the pair is present.
    """
    if not (text or "").strip():
        return text or "", {}
    matrix = merge_seed_and_override(
        genre=genre, story_id=story_id, memory_dir=memory_dir
    )
    active = relevant_relations(matrix, text)
    if not active:
        return text, {}

    out = text
    corr: dict[str, str] = {}
    # Longest forbidden first to prefer "Tiểu thư" over short tokens
    for entry in active:
        tone = (entry.tone or "").strip().lower()
        rough_ok = any(t in tone for t in _ROUGH_TONES)
        you = primary_pronoun(entry.you_pronoun) or "anh"
        self_p = primary_pronoun(entry.self_pronoun) or "tôi"
        forb = sorted(entry.forbidden_you or [], key=len, reverse=True)
        for word in forb:
            w = (word or "").strip()
            if not w:
                continue
            wl = w.lower()
            if wl in {"mày", "tao"} and rough_ok:
                continue
            if wl == "mày":
                repl = you
            elif wl == "tao":
                repl = self_p
            else:
                repl = you
            out2, n = _word_replace(out, w, repl)
            if n:
                key = f"{entry.speaker}->{entry.addressee}:{w}"
                corr[key] = f"{repl}×{n}"
                out = out2
    return out, corr


def relation_forbidden_mop_enabled() -> bool:
    """Default on when relation-register blocking is on; else opt-in via env."""
    raw = os.environ.get("NOVEL_RELATION_FORBIDDEN_MOP", "").strip().lower()
    if raw in _TRUE:
        return True
    if raw in {"0", "false", "no", "off"}:
        return False
    return relation_register_block_enabled()


def matrix_to_relationships(matrix: RelationPronounMatrix) -> list[Any]:
    """Convert matrix entries to novel_translation.context.Relationship objects."""
    from novel_translation.context import Relationship

    out: list[Relationship] = []
    for e in matrix.entries:
        out.append(
            Relationship(
                speaker=e.speaker,
                addressee=e.addressee,
                self_pronoun=e.self_pronoun,
                you_pronoun=e.you_pronoun,
                third_reference=e.third_reference,
                tone=e.tone,
                forbidden_you=list(e.forbidden_you),
                note=e.note,
                name_surfaces=list(e.name_surfaces),
            )
        )
    return out


def merge_matrix_into_story_context(ctx: Any, memory_dir: str | Path | None = None) -> int:
    """Merge seed/override matrix into StoryContext.relationships. Returns added count."""
    matrix = merge_seed_and_override(
        genre=getattr(ctx, "genre", "") or "",
        story_id=getattr(ctx, "story_id", "") or "",
        memory_dir=memory_dir,
    )
    if not matrix.entries:
        return 0
    existing = {
        (r.speaker.lower(), r.addressee.lower()): r
        for r in (getattr(ctx, "relationships", None) or [])
    }
    added = 0
    for rel in matrix_to_relationships(matrix):
        key = (rel.speaker.lower(), rel.addressee.lower())
        if key in existing:
            old = existing[key]
            if not getattr(old, "forbidden_you", None) and rel.forbidden_you:
                old.forbidden_you = list(rel.forbidden_you)
            if not getattr(old, "note", "") and rel.note:
                old.note = rel.note
            if not getattr(old, "name_surfaces", None) and rel.name_surfaces:
                old.name_surfaces = list(rel.name_surfaces)
            continue
        ctx.relationships.append(rel)
        existing[key] = rel
        added += 1
    # Stash gpt dict for prompt builders
    setattr(ctx, "gpt_dict_entries", matrix.gpt_dict)
    return added
