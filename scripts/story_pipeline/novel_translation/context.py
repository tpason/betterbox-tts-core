"""Per-story context loader.

Wraps StoryMemory + genre_prompts char-map to produce a StoryContext object
that every pipeline pass reads from. All data is per-story — no global config.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


_SELF_PRONOUN_CANDIDATES = (
    "tại hạ",
    "tôi",
    "ta",
    "mình",
    "anh",
)
# Longest / multi-word first — exact phrase match only (Codex)
_YOU_PRONOUN_CANDIDATES = (
    "công chúa",
    "các hạ",
    "đạo hữu",
    "sư phụ",
    "anh",
    "em",
    "cậu",
    "cô",
    "chị",
    "mày",
    "ngươi",
    "ông",
    "bà",
    "ngài",
    "huynh",
    "đệ",
    "thầy",
)
_SIDE_TRAILING_RE = re.compile(
    r"\s+(tùy\b.*|khi\b.*|nếu\b.*|private\b.*|office\b.*)$",
    re.IGNORECASE,
)


def _normalize_pronoun_side(side: str) -> str:
    text = " ".join((side or "").strip().lower().split())
    text = _SIDE_TRAILING_RE.sub("", text).strip()
    return text


def _exact_pronoun_phrase(side: str, candidates: tuple[str, ...]) -> str:
    """Match whole normalized side to a candidate phrase — never substring."""
    field = _normalize_pronoun_side(side)
    if not field:
        return ""
    for cand in candidates:
        c = " ".join(cand.lower().split())
        if field == c:
            return c
    return ""


def _parse_self_you_from_rule(rule_text: str) -> tuple[str, str]:
    """Extract (self, you) from slash-delimited addressing rules only.

    Codex: no free-text substring inference (avoids công→ông, công chúa→cô).
    Partial matches are rejected: both sides must resolve, or return blanks.
    """
    text = (rule_text or "").strip()
    if not text or "/" not in text:
        return "", ""
    for chunk in re.split(r"[|;,]", text):
        if "/" not in chunk:
            continue
        left, right = chunk.split("/", 1)
        if not _normalize_pronoun_side(left) or not _normalize_pronoun_side(right):
            continue
        self_p = _exact_pronoun_phrase(left, _SELF_PRONOUN_CANDIDATES)
        you_p = _exact_pronoun_phrase(right, _YOU_PRONOUN_CANDIDATES)
        if self_p and you_p:
            return self_p, you_p
    return "", ""


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------

@dataclass
class CharacterProfile:
    """Loaded per-story character entry with pronoun policy."""
    key: str                           # normalized key (e.g. "li_ming")
    source_names: list[str]            # original CJK/romanized names
    name_vi: str                       # canonical Vietnamese name
    gender: str                        # male | female | unknown
    role: str                          # male_lead | female_lead | antagonist | ...
    narrator_reference: dict[str, str] = field(default_factory=dict)
    # {"neutral": "hắn", "respectful": "chàng", "derogatory": "gã"}
    speech_style: str = ""

    @property
    def all_surfaces(self) -> list[str]:
        return list({self.name_vi, *self.source_names, self.key})

    def narrator_pronoun(self, tone: str = "neutral") -> str:
        return self.narrator_reference.get(tone) or self.narrator_reference.get("neutral") or ""


@dataclass
class Relationship:
    """Directional pronoun policy for a speaker→addressee pair."""
    speaker: str          # character key
    addressee: str        # character key
    self_pronoun: str     # what speaker calls themselves
    you_pronoun: str      # what speaker calls addressee
    third_reference: str  # how narrator refers to addressee in this context
    tone: str = "neutral"
    # GalTransl-style extensions (relation matrix / GPT-dict notes)
    forbidden_you: list[str] = field(default_factory=list)
    note: str = ""
    name_surfaces: list[str] = field(default_factory=list)


@dataclass
class GlossaryEntry:
    source: str
    target_vi: str
    term_type: str = ""   # sect | cultivation_level | skill | item | place | title
    aliases: list[str] = field(default_factory=list)
    do_not_translate: bool = False
    notes: str = ""
    priority: bool = False

    @property
    def all_sources(self) -> list[str]:
        return list({self.source, *self.aliases})


@dataclass
class StoryContext:
    """Complete per-story context for one pipeline run."""
    story_id: str
    slug: str
    genre: str
    style_profile: str = ""    # voice/tone description from story_bible
    char_map_raw: str = ""     # raw char_map text (legacy format, for genre_prompts compat)
    story_voice_block: str = ""       # DB char-map voice/rules section
    author_voice_block: str = ""      # compact author_voice from stories.metadata
    catchup_prompt_block: str = ""    # recurring quality rules from quality_catchup.json
    gotchas_prompt_block: str = ""    # cross-story pipeline gotchas (Hermes-lite)
    # Fleet EN snapshot: frozen prompt blocks (no live matrix/contract reload)
    frozen_relation_prompt_block: str = ""
    frozen_contract_prompt_block: str = ""
    snapshot_mode: bool = False

    characters: list[CharacterProfile] = field(default_factory=list)
    relationships: list[Relationship] = field(default_factory=list)
    glossary: list[GlossaryEntry] = field(default_factory=list)

    # chapter recaps for context injection
    recaps: dict[str, str] = field(default_factory=dict)

    def character_by_key(self, key: str) -> CharacterProfile | None:
        for c in self.characters:
            if c.key == key:
                return c
        return None

    def relationship(self, speaker: str, addressee: str) -> Relationship | None:
        for r in self.relationships:
            if r.speaker == speaker and r.addressee == addressee:
                return r
        return None

    def relevant_characters(self, text: str, max_items: int = 12) -> list[CharacterProfile]:
        """Return characters whose names/surfaces appear in text."""
        text_lower = text.lower()
        result: list[CharacterProfile] = []
        main: list[CharacterProfile] = []
        for c in self.characters:
            if "lead" in c.role or "main" in c.role:
                main.append(c)
            if any(s.lower() in text_lower for s in c.all_surfaces if s):
                result.append(c)
        merged: list[CharacterProfile] = []
        seen: set[str] = set()
        for c in [*result, *main]:
            if c.key not in seen:
                seen.add(c.key)
                merged.append(c)
        return merged[:max_items]

    def relevant_glossary(self, text: str, max_items: int = 20) -> list[GlossaryEntry]:
        """Return glossary entries whose sources appear in text."""
        text_lower = text.lower()
        result: list[GlossaryEntry] = []
        priority: list[GlossaryEntry] = []
        for entry in self.glossary:
            if entry.priority:
                priority.append(entry)
            if any(s.lower() in text_lower for s in entry.all_sources if s):
                result.append(entry)
        merged: list[GlossaryEntry] = []
        seen: set[str] = set()
        for entry in [*result, *priority]:
            k = entry.source
            if k not in seen:
                seen.add(k)
                merged.append(entry)
        return merged[:max_items]

    def relevant_relationships(self, active_character_keys: list[str]) -> list[Relationship]:
        """Return relationships where both parties are in active_character_keys."""
        keys = set(active_character_keys)
        return [
            r for r in self.relationships
            if r.speaker in keys or r.addressee in keys
        ]

    def format_characters_for_prompt(self, characters: list[CharacterProfile]) -> str:
        lines = []
        for c in characters:
            ref = "/".join(f"{k}:{v}" for k, v in c.narrator_reference.items() if v)
            line = f"- {c.name_vi} ({c.gender}, {c.role}): narrator_ref={ref or '?'}"
            if c.speech_style:
                line += f" | speech: {c.speech_style}"
            lines.append(line)
        return "\n".join(lines)

    def format_glossary_for_prompt(self, entries: list[GlossaryEntry]) -> str:
        lines = []
        for e in entries:
            aliases = f" (aliases: {', '.join(e.aliases)})" if e.aliases else ""
            note = f" — {e.notes}" if e.notes else ""
            lines.append(f"- {e.source}{aliases} → {e.target_vi}{note}")
        return "\n".join(lines)

    def format_relationships_for_prompt(self, rels: list[Relationship]) -> str:
        lines = []
        for r in rels:
            # Fail-closed: incomplete self/you must not inject empty locks (slice 2)
            if not (r.self_pronoun or "").strip() or not (r.you_pronoun or "").strip():
                continue
            forb = f", forbidden=[{', '.join(r.forbidden_you)}]" if r.forbidden_you else ""
            note = f" — {r.note}" if r.note else ""
            lines.append(
                f"- {r.speaker} → {r.addressee}: "
                f"self={r.self_pronoun}, you={r.you_pronoun}, "
                f"narrator_ref={r.third_reference}, tone={r.tone}{forb}{note}"
            )
        return "\n".join(lines)

    def locked_relationship_pairs(self) -> list[Relationship]:
        """Pairs with both self and you set — safe for generate lock inject."""
        return [
            r for r in self.relationships
            if (r.self_pronoun or "").strip() and (r.you_pronoun or "").strip()
        ]

    def learning_prompt_block(self) -> str:
        """Catchup rules + DB char-map voice — injected into every novel pass."""
        parts: list[str] = []
        if self.author_voice_block.strip():
            parts.append(
                "AUTHOR_VOICE (bám giọng raw của truyện này, không đổi style):\n"
                f"{self.author_voice_block.strip()[:700]}"
            )
        if self.story_voice_block.strip():
            parts.append(f"STORY_VOICE_RULES (bắt buộc):\n{self.story_voice_block.strip()[:3500]}")
        if self.catchup_prompt_block.strip():
            parts.append(self.catchup_prompt_block.strip())
        if self.gotchas_prompt_block.strip():
            parts.append(self.gotchas_prompt_block.strip())
        return "\n\n".join(parts)


# ---------------------------------------------------------------------------
# Loaders
# ---------------------------------------------------------------------------

def _parse_gender_from_narration(narration: str, role: str) -> str:
    """Infer gender from third_person_narration / role text."""
    text = (narration + " " + role).lower()
    if any(w in text for w in ("nữ", "cô", "cô ta", "tiên nữ", "nàng", "bà", "female")):
        return "female"
    if any(w in text for w in ("nam", "anh", "anh ta", "hắn", "chàng", "ông", "gã", "male")):
        return "male"
    return "unknown"


def _narrator_reference_from_narration(narration: str, gender: str) -> dict[str, str]:
    """Extract narrator pronoun choices from third_person_narration text."""
    if not narration:
        defaults = {"male": "anh ta", "female": "cô ta"}
        return {"neutral": defaults.get(gender) or "họ"}

    # Pick the first-mentioned pronoun as neutral reference
    pronouns_male = ["anh ta", "anh", "hắn", "y", "gã", "cậu ta", "chàng"]
    pronouns_female = ["cô ta", "cô", "nàng", "bà", "ả", "cô ấy"]
    all_pronouns = (pronouns_male if gender != "female" else pronouns_female) + pronouns_female + pronouns_male

    result: dict[str, str] = {}
    for p in all_pronouns:
        if p in narration and "neutral" not in result:
            result["neutral"] = p
        elif p in narration and p != result.get("neutral") and "respectful" not in result:
            result["respectful"] = p

    if not result:
        result["neutral"] = "anh ta" if gender == "male" else ("cô ta" if gender == "female" else "họ")
    return result


def _load_characters_json(path: Path) -> tuple[list[CharacterProfile], list[Relationship]]:
    """Load characters.json (story_memory format — list of character objects)."""
    if not path.exists():
        return [], []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, list):
            return [], []
    except Exception:
        return [], []

    characters: list[CharacterProfile] = []
    relationships: list[Relationship] = []

    for entry in data:
        key = entry.get("id") or ""
        if not key:
            continue
        name_vi = entry.get("canonical_name") or key

        narration = entry.get("third_person_narration") or ""
        role = entry.get("role") or ""
        gender = _parse_gender_from_narration(narration, role)
        narrator_ref = _narrator_reference_from_narration(narration, gender)

        # Build source_names from wrong_spellings + allowed_nicknames + canonical
        source_names: list[str] = [name_vi]
        source_names += entry.get("wrong_spellings") or []
        source_names += entry.get("allowed_nicknames") or []

        speech_parts = []
        if entry.get("self_address"):
            speech_parts.append(f"tự xưng: {entry['self_address']}")
        if entry.get("voice_style"):
            speech_parts.append(entry["voice_style"])

        characters.append(CharacterProfile(
            key=key,
            source_names=list(dict.fromkeys(s for s in source_names if s)),
            name_vi=name_vi,
            gender=gender,
            role=role,
            narrator_reference=narrator_ref,
            speech_style="; ".join(speech_parts),
        ))

        # Extract directional relationship rules from addressing_by_target.
        # Supports two schemas:
        #   dict: {"Krang_private": "tôi/anh tùy câu", ...}
        #   list: ["Speaker -> Target: tôi/cậu", ...]
        addressing = entry.get("addressing_by_target")
        if isinstance(addressing, dict):
            for target_context, rule_text in addressing.items():
                # "Krang_private" → addressee=krang, tone=private
                parts = target_context.split("_", 1)
                addressee_key = parts[0].lower() if parts else ""
                tone = parts[1] if len(parts) > 1 else "neutral"
                if not addressee_key or addressee_key in ("hostile", "subordinates", "civilians", "children"):
                    # Non-character addressing contexts — skip structural relationships
                    continue
                self_p, you_p = _parse_self_you_from_rule(str(rule_text))
                relationships.append(Relationship(
                    speaker=key,
                    addressee=addressee_key,
                    self_pronoun=self_p,
                    you_pronoun=you_p,
                    third_reference=narrator_ref.get("neutral") or "",
                    tone=tone,
                ))
        elif isinstance(addressing, list):
            # List format: "Speaker -> Target: rule text" — parse loosely
            import re as _re
            for rule in addressing:
                if not isinstance(rule, str):
                    continue
                # Try "Speaker -> Target: ..." pattern (avoid `[^->]` — `-` is a class range)
                m = _re.match(r"^(.+?)\s*->\s*(.+?):\s*(.+)$", rule)
                if not m:
                    continue
                speaker_raw, target_raw, rule_text = m.group(1).strip(), m.group(2).strip(), m.group(3).strip()
                # Only create relationship if speaker is self (current character)
                if key.lower() not in speaker_raw.lower() and speaker_raw.lower() not in (entry.get("canonical_name") or "").lower():
                    continue
                addressee_key = _re.sub(r"[^a-z0-9_]", "_", target_raw.lower())[:30]
                self_p, you_p = _parse_self_you_from_rule(rule_text)
                relationships.append(Relationship(
                    speaker=key,
                    addressee=addressee_key,
                    self_pronoun=self_p,
                    you_pronoun=you_p,
                    third_reference=narrator_ref.get("neutral") or "",
                    tone="neutral",
                ))

    return characters, relationships


def _load_char_map_v2(path: Path) -> tuple[list[CharacterProfile], list[Relationship]]:
    """Load char-map v2 JSON (explicit format with narrator_reference + relationships dict)."""
    if not path.exists():
        return [], []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return [], []

    characters: list[CharacterProfile] = []
    for key, entry in (data.get("characters") or {}).items():
        characters.append(CharacterProfile(
            key=key,
            source_names=entry.get("source_names") or [],
            name_vi=entry.get("name_vi") or key,
            gender=entry.get("gender") or "unknown",
            role=entry.get("role") or "",
            narrator_reference=entry.get("narrator_reference") or {},
            speech_style=entry.get("speech_style") or "",
        ))

    relationships: list[Relationship] = []
    for rel in (data.get("relationships") or []):
        relationships.append(Relationship(
            speaker=rel.get("speaker") or "",
            addressee=rel.get("addressee") or "",
            self_pronoun=rel.get("self") or "",
            you_pronoun=rel.get("you") or "",
            third_reference=rel.get("third_person_reference") or "",
            tone=rel.get("tone") or "neutral",
            forbidden_you=list(rel.get("forbidden_you") or []),
            note=str(rel.get("note") or ""),
            name_surfaces=list(rel.get("name_surfaces") or []),
        ))

    return characters, relationships


def _load_glossary_v2(path: Path) -> list[GlossaryEntry]:
    """Load glossary v2 JSON (also story_bound source_terms / wrong_translations)."""
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return []

    entries: list[GlossaryEntry] = []
    items = data if isinstance(data, list) else (data.get("terms") or [])
    for item in items:
        source_terms = item.get("source_terms") or []
        if isinstance(source_terms, str):
            source_terms = [source_terms]
        source = (
            item.get("source")
            or (source_terms[0] if source_terms else "")
            or ""
        )
        aliases = list(item.get("aliases") or [])
        for extra in source_terms[1:]:
            s = str(extra).strip()
            if s and s not in aliases and s != source:
                aliases.append(s)
        notes = (item.get("notes") or item.get("policy") or "").strip()
        wrong = item.get("wrong_translations") or []
        if wrong:
            wrong_s = ", ".join(str(w).strip() for w in wrong if str(w).strip())
            if wrong_s:
                avoid = f"avoid: {wrong_s}"
                notes = f"{notes} — {avoid}".strip(" —") if notes else avoid
        target = item.get("target_vi") or item.get("canonical_vi") or item.get("vi") or ""
        if not source and not target:
            continue
        entries.append(GlossaryEntry(
            source=str(source),
            target_vi=str(target),
            term_type=item.get("type") or item.get("term_type") or item.get("kind") or "",
            aliases=aliases,
            do_not_translate=bool(item.get("do_not_translate")),
            notes=notes,
            priority=bool(item.get("priority")),
        ))
    return entries


def _load_story_context_from_fleet_snapshot(
    snap_dir: str,
    *,
    story_id: str,
    slug: str,
    genre: str,
    char_map_raw: str = "",
) -> StoryContext:
    """Build StoryContext from a frozen fleet snapshot cell (no DB/fs fallback)."""
    from fleet_en_quality import load_context_snapshot_cell

    _raw, bundle, _hashes = load_context_snapshot_cell(Path(snap_dir))
    if str(bundle.get("story_id") or "") and str(bundle.get("story_id")) != str(story_id):
        raise RuntimeError(
            f"snapshot_story_id_mismatch:{bundle.get('story_id')}!={story_id}"
        )
    resolved_genre = str(bundle.get("genre") or genre or "")
    resolved_slug = str(bundle.get("slug") or slug or "")
    cm = str(bundle.get("char_map_content") or char_map_raw or "")
    ctx = StoryContext(
        story_id=story_id,
        slug=resolved_slug,
        genre=resolved_genre,
        char_map_raw=cm,
        author_voice_block=str(bundle.get("author_voice_block") or ""),
        style_profile=str(bundle.get("style_profile") or ""),
        story_voice_block=str(bundle.get("story_voice_block") or ""),
        catchup_prompt_block=str(bundle.get("catchup_prompt_block") or ""),
        gotchas_prompt_block=str(bundle.get("gotchas_prompt_block") or ""),
        frozen_relation_prompt_block=str(bundle.get("relation_prompt_block") or ""),
        frozen_contract_prompt_block=str(
            (bundle.get("story_contract_resolved") or {}).get("prompt_block") or ""
        ),
        snapshot_mode=True,
        recaps={str(k): str(v) for k, v in (bundle.get("recaps") or {}).items()},
    )
    # Restore glossary entries (minimal)
    for g in bundle.get("glossary") or (bundle.get("memory") or {}).get("glossary") or []:
        if not isinstance(g, dict):
            continue
        src = str(g.get("source") or g.get("source_terms") or "")
        if isinstance(g.get("source_terms"), list) and g["source_terms"]:
            src = str(g["source_terms"][0])
        tgt = str(g.get("target_vi") or g.get("canonical_vi") or "")
        if src and tgt:
            ctx.glossary.append(GlossaryEntry(source=src, target_vi=tgt))
    # Restore characters
    for raw in bundle.get("characters") or []:
        if not isinstance(raw, dict):
            continue
        key = str(raw.get("key") or "").strip()
        if not key:
            continue
        ctx.characters.append(
            CharacterProfile(
                key=key,
                source_names=list(raw.get("source_names") or []),
                name_vi=str(raw.get("name_vi") or key),
                gender=str(raw.get("gender") or "unknown"),
                role=str(raw.get("role") or ""),
            )
        )
    if cm.strip():
        _enrich_voice_from_char_map(ctx)
    # Restore relationship locks from frozen bundle (do not merge live matrix).
    for raw in bundle.get("relationships") or []:
        if not isinstance(raw, dict):
            continue
        speaker = str(raw.get("speaker") or "").strip()
        addressee = str(raw.get("addressee") or "").strip()
        if not speaker or not addressee:
            continue
        ctx.relationships.append(
            Relationship(
                speaker=speaker,
                addressee=addressee,
                self_pronoun=str(raw.get("self_pronoun") or "").strip(),
                you_pronoun=str(raw.get("you_pronoun") or "").strip(),
                third_reference=str(raw.get("third_reference") or "").strip(),
                forbidden_you=[
                    str(x).strip()
                    for x in (raw.get("forbidden_you") or [])
                    if str(x).strip()
                ],
            )
        )
    # Contract pairs → relationships if not already present
    resolved = bundle.get("story_contract_resolved") or {}
    for raw in resolved.get("pairs") or []:
        if not isinstance(raw, dict):
            continue
        speaker = str(raw.get("speaker") or "").strip()
        addressee = str(raw.get("addressee") or "").strip()
        self_p = str(raw.get("self_pronoun") or "").strip()
        you_p = str(raw.get("you_pronoun") or "").strip()
        if not (speaker and addressee and self_p and you_p):
            continue
        if any(
            r.speaker == speaker and r.addressee == addressee for r in ctx.relationships
        ):
            continue
        ctx.relationships.append(
            Relationship(
                speaker=speaker,
                addressee=addressee,
                self_pronoun=self_p,
                you_pronoun=you_p,
                third_reference="",
                forbidden_you=[
                    str(x).strip()
                    for x in (raw.get("forbidden_you") or [])
                    if str(x).strip()
                ],
            )
        )
    return ctx


def load_story_context(
    story_id: str,
    slug: str,
    genre: str,
    memory_dir: str | Path | None = None,
    char_map_raw: str = "",
) -> StoryContext:
    """Load per-story context from story_memory directory.

    Supports both legacy (char_map raw text) and new v2 JSON formats.
    V2 files take precedence when present.

    When ``FLEET_SNAPSHOT_CELL_DIR`` is set (fleet EN verify), load quality-affecting
    context exclusively from that cell's ``context_bundle.json`` and refuse DB fallback.

    Args:
        story_id:     DB story ID
        slug:         story slug (e.g. "21180-vinh-thoai-hiep-si")
        genre:        detected genre (e.g. "western_fantasy")
        memory_dir:   path to story_memory/<story-slug>/ directory
        char_map_raw: raw char_map text from DB (legacy fallback)
    """
    snap_dir = (os.environ.get("FLEET_SNAPSHOT_CELL_DIR") or "").strip()
    if snap_dir:
        return _load_story_context_from_fleet_snapshot(
            snap_dir,
            story_id=story_id,
            slug=slug,
            genre=genre,
            char_map_raw=char_map_raw,
        )

    ctx = StoryContext(
        story_id=story_id,
        slug=slug,
        genre=genre,
        char_map_raw=char_map_raw,
    )

    if memory_dir is None:
        if char_map_raw.strip():
            ctx.char_map_raw = char_map_raw
            _enrich_voice_from_char_map(ctx)
        _enrich_author_voice_from_db(ctx)
        _merge_relation_pronoun_matrix(ctx, memory_dir=None)
        _maybe_handoff_seed_bound_context(ctx)
        return ctx

    mem_path = Path(memory_dir)
    if not mem_path.exists():
        if char_map_raw.strip():
            _enrich_voice_from_char_map(ctx)
        _enrich_author_voice_from_db(ctx)
        _merge_relation_pronoun_matrix(ctx, memory_dir=None)
        return ctx

    # Load story bible / style guide
    for fname in ("story_bible.txt", "story_bible.md", "style_guide.txt"):
        p = mem_path / fname
        if p.exists():
            ctx.style_profile = p.read_text(encoding="utf-8").strip()
            break

    # Load characters: prefer char_map_v2.json (explicit), fall back to characters.json (story_memory format)
    v2_char = mem_path / "char_map_v2.json"
    chars_json = mem_path / "characters.json"
    if v2_char.exists():
        ctx.characters, ctx.relationships = _load_char_map_v2(v2_char)
    elif chars_json.exists():
        ctx.characters, ctx.relationships = _load_characters_json(chars_json)

    # Load glossary v2 if present, fall back to glossary.json
    for gname in ("glossary_v2.json", "glossary.json"):
        gpath = mem_path / gname
        if gpath.exists():
            ctx.glossary = _load_glossary_v2(gpath)
            break

    # Load recaps
    recaps_path = mem_path / "recaps.json"
    if recaps_path.exists():
        try:
            data = json.loads(recaps_path.read_text(encoding="utf-8"))
            ctx.recaps = {str(k): str(v.get("recap") or v) for k, v in data.items() if v}
        except Exception:
            pass

    _enrich_context_from_learnings(ctx, memory_dir=mem_path)
    _merge_relation_pronoun_matrix(ctx, memory_dir=mem_path)

    return ctx


def _merge_relation_pronoun_matrix(ctx: StoryContext, memory_dir: Path | None = None) -> None:
    """GalTransl-style relation matrix + GPT dict from seed/override."""
    try:
        from relation_pronoun_matrix import merge_matrix_into_story_context
    except ImportError:
        try:
            from scripts.story_pipeline.relation_pronoun_matrix import (  # type: ignore
                merge_matrix_into_story_context,
            )
        except ImportError:
            return
    merge_matrix_into_story_context(ctx, memory_dir=memory_dir)


def _maybe_handoff_seed_bound_context(ctx: StoryContext) -> None:
    """TP P1-Beta.2 Task B: feature-gated seed-bound context hand-off (flag OFF → no-op).

    Only runs when POLISH_SEED_CONTEXT_HANDOFF is on; only fills ctx.characters when it is empty
    (DB-only mode leaves it empty today). Feeds the resolver's predictive context; enforcement
    stays gated behind the separate verified-contract adapter."""
    try:
        from seed_context_handoff import (
            enrich_context_from_seed_bound,
            seed_context_handoff_enabled,
        )
    except ImportError:
        try:
            from .seed_context_handoff import (  # type: ignore
                enrich_context_from_seed_bound,
                seed_context_handoff_enabled,
            )
        except ImportError:
            return
    if not seed_context_handoff_enabled():
        return
    try:
        enrich_context_from_seed_bound(ctx)
    except Exception:
        pass


def _enrich_voice_from_char_map(ctx: StoryContext) -> None:
    raw = (ctx.char_map_raw or "").strip()
    if not raw:
        return
    try:
        from genre_prompts import _extract_story_voice_section

        voice = _extract_story_voice_section(raw).strip()
        if voice:
            ctx.story_voice_block = voice[:4000]
    except ImportError:
        pass


def _enrich_author_voice_from_db(ctx: StoryContext) -> None:
    """Load compact author_voice from stories.metadata when available."""
    if (os.environ.get("FLEET_SNAPSHOT_MODE") or "").strip() == "1":
        return
    if (ctx.author_voice_block or "").strip() or not ctx.story_id:
        return
    try:
        from story_pipeline_db import repository as repo

        story = repo.get_story_by_id(ctx.story_id)
        if not story:
            return
        meta = story.get("metadata") or {}
        from author_voice import author_voice_prompt_block

        block = author_voice_prompt_block(meta, max_chars=700)
        if block:
            ctx.author_voice_block = block
    except Exception:
        pass


def _enrich_context_from_learnings(ctx: StoryContext, *, memory_dir: Path) -> None:
    """Merge DB char-map voice + quality_catchup into StoryContext for novel prompts."""
    _enrich_voice_from_char_map(ctx)
    _enrich_author_voice_from_db(ctx)
    try:
        from quality_catchup import build_catchup_prompt_block, load_catchup

        ctx.catchup_prompt_block = build_catchup_prompt_block(
            story_id=ctx.story_id,
            slug=ctx.slug,
            story_memory_dir=str(memory_dir),
            genre=ctx.genre,
        )
        store = load_catchup(
            story_id=ctx.story_id,
            slug=ctx.slug,
            story_memory_dir=str(memory_dir),
        )
        existing_sources = {e.source.lower() for e in ctx.glossary}
        for wrong, correct in store.replacements.items():
            if not wrong or not correct or wrong.lower() in existing_sources:
                continue
            ctx.glossary.append(
                GlossaryEntry(
                    source=wrong,
                    target_vi=correct,
                    term_type="catchup",
                    priority=True,
                    notes="quality_catchup",
                ),
            )
            existing_sources.add(wrong.lower())
    except ImportError:
        pass
    try:
        from pipeline_gotchas import build_gotchas_prompt_block

        ctx.gotchas_prompt_block = build_gotchas_prompt_block(genre=ctx.genre)
    except ImportError:
        pass


def build_recap_context(ctx: StoryContext, current_chapter: int, max_prev: int | None = None) -> str:
    """Return last N chapter recaps as a context block."""
    if max_prev is None:
        import os
        max_prev = int(os.environ.get("NOVEL_RECAP_MAX_PREVIOUS", "5") or "5")
    if not ctx.recaps:
        return ""
    chapters = sorted(int(k) for k in ctx.recaps if k.isdigit())
    prev = [c for c in chapters if c < current_chapter][-max_prev:]
    if not prev:
        return ""
    lines = []
    for c in prev:
        recap = ctx.recaps.get(str(c), "")
        if recap:
            lines.append(f"Chương {c}: {recap}")
    return "\n".join(lines)
