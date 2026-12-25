#!/usr/bin/env python3
"""TP P1-Beta.1 — structured contract bootstrap (pilot, deterministic, CPU-only).

Transforms EXISTING evidence into a typed, provenance-tagged contract for the two pilot
stories (Regressor + Soldier). No LLM, no DB writes, no migration. Output goes to ISOLATED
pilot files under ``.agent/pilot_contracts/`` — the live char-map / seed contract are read-only
inputs and are left untouched.

Per GPT P1:
  - reuse existing data (prose char-map + seed contract.json);
  - typed characters / aliases / gender / narrative POV / directional relationships;
  - every field carries value + state + confidence + provenance (source + evidence);
  - UNKNOWN and partial fields stay EXPLICIT (a usable field is kept even when others are UNKNOWN);
  - historical translated/polished text is NOT used as ground truth;
  - no speculative high-confidence relationships — char-map facts are ``stated`` (medium), only the
    human seed contract is ``verified`` (high). Runtime confirmation (resolver matrix_locked) is a
    separate step and is never assumed here.

Usage:
  python scripts/story_pipeline/tp_pilot_contract_bootstrap.py            # both pilot stories
  python scripts/story_pipeline/tp_pilot_contract_bootstrap.py --story soldier
"""
from __future__ import annotations

import argparse
import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

PILOT = {
    "regressor": "1a1af87a-e85e-476f-87b7-1aeac2dadb1d",
    "soldier": "0f3e3695-cb82-4e51-bc60-9d766c206f4e",
}
SEED_DIR = Path("story_data/seed_glossaries/story_bound")
OUT_DIR = Path(".agent/pilot_contracts")

# state ∈ verified (human seed) | stated (explicit in char-map) | inferred | unknown


@dataclass
class Field:
    value: Any
    state: str
    confidence: float
    provenance: str  # "source:evidence"


@dataclass
class Character:
    character_id: str
    aliases: list[str] = field(default_factory=list)
    gender: Field | None = None
    third_person_ref: Field | None = None
    self_pronoun: Field | None = None
    role: Field | None = None
    first_chapter: int | None = None
    last_chapter: int | None = None
    forbidden_you: list[str] = field(default_factory=list)


@dataclass
class Relationship:
    speaker: str
    addressee: str
    self_pronoun: Field | None = None
    you_pronoun: Field | None = None
    register: Field | None = None   # hostile | neutral | formal | intimate | unknown
    forbidden_you: list[str] = field(default_factory=list)
    chapter_range: list[int | None] = field(default_factory=lambda: [None, None])
    you_candidates: list[str] = field(default_factory=list)   # alternate address forms (you-options)
    addressing_format: str = ""     # how the "A -> B: X/Y" line was parsed (audit trail)


# --- TP P1-Beta.3 Track A: format-aware directional-pronoun disambiguation -------------------
# The char-map "Xưng hô theo đối tượng: A -> B: X/Y" line is AMBIGUOUS (GPT P3 data-quality):
#   * template intent is self/you (e.g. "tôi/cô"), BUT
#   * the hostile Western/Korean guidance ("dùng mày/tên kia/lược đại từ") makes the model emit
#     you-only variants with the self OMITTED (e.g. "mày/tên kia").
# So we disambiguate by whether the FIRST token is a plausible self-pronoun, instead of blindly
# assuming X=self, Y=you.
_SELF_FORMS = {"tôi", "ta", "tao", "tớ", "mình", "con", "cháu", "thần", "trẫm", "mỗ",
               "bổn tọa", "bổn cung", "bổn vương", "lão phu", "lão tử", "lão nạp"}
_YOU_FORMS = {"mày", "mi", "ngươi", "các ngươi", "chúng mày", "tên kia", "ngươi kia", "cậu",
              "anh", "ông", "ngài", "bà", "cô", "em", "huynh", "đệ", "tỷ", "muội", "chú", "bác"}


def _classify_pron(tok: str) -> str:
    t = (tok or "").strip().lower()
    if t in _SELF_FORMS:
        return "self"
    if t in _YOU_FORMS:
        return "you"
    return "unknown"


def _parse_directional_pron(pron: str, char_self: "Field | None", line: str):
    """Return (self_field, you_field, you_candidates, fmt). Format-aware (GPT Track A):
      * token0 is a self-form  -> template self/you  (self=t0, you=t1).
      * token0 is a you-form   -> address candidates (you=t0, alts=t1..); self from the character's
        OWN "Tự xưng" field as a GENERAL candidate (conf 0.4, flagged not pair-specific), else None.
      * token0 is neither       -> ambiguous: self=None(UNKNOWN), you=t0 at state 'unknown', raw prov.
    Never promotes to verified; never rewrites mày->tao; preserves raw provenance.
    """
    toks = [x.strip() for x in re.split(r"[/、,]", pron) if x.strip()]
    if not toks:
        return None, None, [], "empty"
    c0 = _classify_pron(toks[0])
    if c0 == "self":
        self_f = Field(toks[0], "stated", 0.5, f"charmap:{line}")
        you_f = Field(toks[1], "stated", 0.5, f"charmap:{line}") if len(toks) > 1 else None
        return self_f, you_f, toks[2:], "self_you"
    if c0 == "you":
        you_f = Field(toks[0], "stated", 0.5, f"charmap-addressing-candidate:{line}")
        if char_self and char_self.value:
            self_f = Field(char_self.value, "stated", 0.4,
                           f"charmap-general-self:{char_self.value} (not pair-specific); from:{line}")
        else:
            self_f = None  # UNKNOWN self — no appropriate evidence
        return self_f, you_f, toks[1:], "address_candidates"
    # ambiguous first token -> keep raw, mark UNKNOWN
    return None, Field(toks[0], "unknown", 0.0, f"charmap-ambiguous:{line}"), toks[1:], "ambiguous"


def _gender(vi: str) -> tuple[str, str, float]:
    v = (vi or "").strip().lower()
    if v.startswith("nam"):
        return "male", "stated", 0.8
    if v.startswith("nữ"):
        return "female", "stated", 0.8
    return "unknown", "unknown", 0.0


_HOSTILE_HINT = re.compile(r"thù địch|thô|hostile|mày|tao|tên kia|các mày", re.IGNORECASE)
_FORMAL_HINT = re.compile(r"kính ngữ|cấp trên|trang trọng|formal|ngài", re.IGNORECASE)
_FRIENDLY_HINT = re.compile(r"thân thiện|bạn bè|thân thiết|intimate|friendly", re.IGNORECASE)


def _register_from_hint(text: str, you: str = "") -> tuple[str, str, float]:
    t = f"{text} {you}"
    if _HOSTILE_HINT.search(t):
        return "hostile", "stated", 0.6
    if _FRIENDLY_HINT.search(text):
        return "intimate", "stated", 0.5
    if _FORMAL_HINT.search(text):
        return "formal", "stated", 0.5
    return "unknown", "unknown", 0.0


# ---------------------------------------------------------------------------- regressor

_SEC_RE = re.compile(r"^###\s+(.+?)\s*$", re.MULTILINE)
_DIR_RE = re.compile(r"->\s*|→\s*")


def _field_line(block: str, label: str) -> str | None:
    m = re.search(rf"^-\s*{re.escape(label)}:\s*(.+?)\s*$", block, re.MULTILINE)
    return m.group(1).strip() if m else None


def _all_field_lines(block: str, label: str) -> list[str]:
    return [m.group(1).strip() for m in
            re.finditer(rf"^-\s*{re.escape(label)}:\s*(.+?)\s*$", block, re.MULTILINE)]


def parse_charmap_prose(prose: str) -> dict[str, Any]:
    """Deterministic parser for the rich ### Name char-map prose (the format the legacy
    contract parser misses, which is why it extracted 0 structured fields)."""
    characters: dict[str, Character] = {}
    relationships: list[Relationship] = []
    aliases: list[dict[str, str]] = []

    # [ALIASES] block
    am = re.search(r"\[ALIASES\](.*?)(?:\n---|\n###|\Z)", prose, re.DOTALL)
    if am:
        for ln in am.group(1).splitlines():
            ln = ln.strip()
            if ln.startswith("#") or "=" not in ln:
                continue
            wrong, correct = (x.strip() for x in ln.split("=", 1))
            if wrong and correct:
                aliases.append({"alias": wrong, "canonical": correct})

    # per-character sections
    secs = list(_SEC_RE.finditer(prose))
    for i, m in enumerate(secs):
        name = m.group(1).strip()
        _NON_CHAR = ("korean cultivation", "character pronoun", "địa điểm", "địa danh",
                     "bối cảnh", "thuật ngữ", "quy tắc", "pronoun policy")
        if name.lower().startswith(_NON_CHAR):
            continue
        start = m.end()
        end = secs[i + 1].start() if i + 1 < len(secs) else len(prose)
        block = prose[start:end]
        cid = name
        ch = characters.get(cid) or Character(character_id=cid)

        g = _field_line(block, "Giới tính")
        if g:
            gv, gs, gc = _gender(g)
            ch.gender = Field(gv, gs, gc, f"charmap:Giới tính={g}")
        tpr = _field_line(block, "Ngôi thứ ba")
        if tpr:
            ch.third_person_ref = Field(tpr, "stated", 0.6, f"charmap:Ngôi thứ ba={tpr}")
        slf = _field_line(block, "Tự xưng")
        if slf and "không rõ" not in slf.lower():
            ch.self_pronoun = Field(slf, "stated", 0.6, f"charmap:Tự xưng={slf}")
        role = _field_line(block, "Vai trò")
        if role:
            ch.role = Field(role, "stated", 0.6, f"charmap:Vai trò={role}")
        for lbl, attr in (("Lần đầu xuất hiện", "first_chapter"),
                          ("Lần cuối xuất hiện", "last_chapter")):
            v = _field_line(block, lbl)
            if v:
                mm = re.search(r"(\d+)", v)
                if mm:
                    setattr(ch, attr, int(mm.group(1)))
        for forb in _all_field_lines(block, "Xưng hô cấm"):
            if forb and forb not in ch.forbidden_you:
                ch.forbidden_you.append(forb)
        characters[cid] = ch

        # directional addressing: "A -> B: self/you"  and relationship register
        for line in _all_field_lines(block, "Xưng hô theo đối tượng"):
            if "->" not in line and "→" not in line:
                continue
            head, _, rest = re.split(r"->|→", line, maxsplit=1)[0], None, None
            parts = re.split(r"->|→", line, maxsplit=1)
            if len(parts) != 2:
                continue
            spk = parts[0].strip()
            tail = parts[1]
            if ":" not in tail:
                continue
            adr, pron = (x.strip() for x in tail.split(":", 1))
            # format-aware: X/Y may be self/you OR you-address candidates (hostile omits self)
            self_f, you_f, you_cand, fmt = _parse_directional_pron(pron, ch.self_pronoun, line)
            you_val = you_f.value if you_f else ""
            reg_text = ""
            for rel in _all_field_lines(block, "Quan hệ"):
                if adr.split()[-1].lower() in rel.lower():
                    reg_text = rel
            rv, rs, rc = _register_from_hint(reg_text, you_val)
            relationships.append(Relationship(
                speaker=spk, addressee=adr,
                self_pronoun=self_f,
                you_pronoun=you_f,
                register=Field(rv, rs, rc, f"charmap:{reg_text or line}"),
                forbidden_you=list(ch.forbidden_you),
                you_candidates=you_cand,
                addressing_format=fmt,
            ))
    return {"characters": characters, "relationships": relationships, "aliases": aliases}


# ------------------------------------------------------------------------------ soldier

def parse_seed_contract(contract: dict[str, Any]) -> dict[str, Any]:
    """The human seed contract.json is VERIFIED (high confidence)."""
    relationships: list[Relationship] = []
    for p in contract.get("pairs", []):
        you = (p.get("you") or "").strip()
        note = p.get("note") or ""
        rv, rs, rc = _register_from_hint(note, you)
        if you.lower() in {"mày", "tao"}:          # explicit coarse address in a human pair
            rv = "hostile"
        # The pair comes from the human seed contract → VERIFIED (GPT: only the seed is verified).
        reg_state = "verified" if rv != "unknown" else "unknown"
        reg_conf = 0.9 if rv != "unknown" else 0.0
        relationships.append(Relationship(
            speaker=p.get("speaker", ""), addressee=p.get("addressee", ""),
            self_pronoun=Field(p.get("self", ""), "verified", 0.95, f"seed:{note}") if p.get("self") else None,
            you_pronoun=Field(you, "verified", 0.95, f"seed:{note}") if you else None,
            register=Field(rv, reg_state, reg_conf, f"seed:{note}"),
            forbidden_you=list(p.get("forbidden_you", [])),
        ))
    return {
        "relationships": relationships,
        "forbidden_narrator": contract.get("forbidden_narrator", []),
        "glossary_notes": contract.get("glossary_notes", []),
    }


# -------------------------------------------------------------------------------- build

def _encode(o: Any) -> Any:
    if isinstance(o, (Character, Relationship, Field)):
        return {k: _encode(v) for k, v in asdict(o).items() if v is not None}
    if isinstance(o, dict):
        return {k: _encode(v) for k, v in o.items()}
    if isinstance(o, list):
        return [_encode(x) for x in o]
    return o


def _read_charmap(story_id: str) -> str:
    try:
        import sys
        sys.path.insert(0, "story_db")
        from story_db.story_pipeline_db.db import connect
        with connect() as c, c.cursor() as cur:
            cur.execute("select metadata from stories where id=%s", (story_id,))
            row = cur.fetchone()
            md = (row["metadata"] if row else {}) or {}
            cm = md.get("char_map_content")
            return cm if isinstance(cm, str) else (json.dumps(cm, ensure_ascii=False) if cm else "")
    except Exception as exc:  # noqa: BLE001
        print(f"  [warn] char-map DB read failed for {story_id}: {exc}")
        return ""


def bootstrap_story(key: str) -> dict[str, Any]:
    story_id = PILOT[key]
    out: dict[str, Any] = {
        "schema_version": "pilot-1",
        "story_id": story_id,
        "pilot_key": key,
        "source_note": "Deterministic bootstrap from existing char-map + seed contract. "
                       "Historical translated/polished text NOT used as ground truth.",
        "characters": [],
        "relationships": [],
        "aliases": [],
        "forbidden_narrator": [],
        "unknown_summary": {},
    }

    prose = _read_charmap(story_id)
    if prose:
        parsed = parse_charmap_prose(prose)
        out["characters"] = [_encode(c) for c in parsed["characters"].values()]
        out["relationships"] += [_encode(r) for r in parsed["relationships"]]
        out["aliases"] = parsed["aliases"]

    seed_path = SEED_DIR / f"{story_id}.contract.json"
    if seed_path.exists():
        seed = json.loads(seed_path.read_text(encoding="utf-8"))
        sp = parse_seed_contract(seed)
        out["relationships"] += [_encode(r) for r in sp["relationships"]]
        out["forbidden_narrator"] = sp["forbidden_narrator"]
        out["glossary_notes"] = sp["glossary_notes"]

    # explicit UNKNOWN accounting
    gender_unknown = sum(
        1 for c in out["characters"]
        if not c.get("gender") or c["gender"].get("state") == "unknown"
    )
    rel_reg_unknown = sum(
        1 for r in out["relationships"]
        if not r.get("register") or r["register"].get("state") == "unknown"
    )
    out["unknown_summary"] = {
        "characters_total": len(out["characters"]),
        "gender_unknown": gender_unknown,
        "relationships_total": len(out["relationships"]),
        "register_unknown": rel_reg_unknown,
        "verified_relationships": sum(
            1 for r in out["relationships"]
            if r.get("register", {}).get("state") == "verified"
        ),
    }
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--story", choices=list(PILOT), help="one pilot story (default: both)")
    ap.add_argument("--out-dir", default=str(OUT_DIR))
    args = ap.parse_args()
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    keys = [args.story] if args.story else list(PILOT)
    for key in keys:
        data = bootstrap_story(key)
        path = out_dir / f"{PILOT[key]}.pilot_contract.json"
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        us = data["unknown_summary"]
        print(f"[{key}] → {path}")
        print(f"    characters={us['characters_total']} (gender_unknown={us['gender_unknown']}) "
              f"relationships={us['relationships_total']} "
              f"(verified={us['verified_relationships']}, register_unknown={us['register_unknown']}) "
              f"aliases={len(data['aliases'])} forbidden_narrator={len(data['forbidden_narrator'])}")


if __name__ == "__main__":
    main()
