"""Story contract — per-story locked pronoun / glossary binding for translate.

Slice 2 of polish-improve: only inject locks when both self and you are known.
Sources (priority):
  1. story_data/seed_glossaries/story_bound/{story_id}.contract.json
  2. StoryContext.locked_relationship_pairs() from char-map addressing
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
STORY_BOUND = ROOT / "story_data" / "seed_glossaries" / "story_bound"


@dataclass
class ContractPair:
    speaker: str
    addressee: str
    self_pronoun: str
    you_pronoun: str
    forbidden_you: list[str] = field(default_factory=list)
    note: str = ""


@dataclass
class StoryContract:
    story_id: str
    pairs: list[ContractPair] = field(default_factory=list)
    glossary_notes: list[str] = field(default_factory=list)
    # Narration-only bans (evaluated outside dialogue quotes) — root prevention
    forbidden_narrator: list[str] = field(default_factory=list)
    # Optional override when DB metadata.genre is wrong (EN LitRPG fleet).
    genre_hint: str = ""

    def prompt_block(self) -> str:
        if not self.pairs and not self.glossary_notes and not self.forbidden_narrator:
            return ""
        lines = ["STORY_CONTRACT (LOCKED — prefer these when speaker/addressee match):"]
        for p in self.pairs:
            forb = f" forbidden=[{', '.join(p.forbidden_you)}]" if p.forbidden_you else ""
            note = f" — {p.note}" if p.note else ""
            lines.append(
                f"- [{p.speaker}→{p.addressee} | self={p.self_pronoun} you={p.you_pronoun}{forb}]{note}"
            )
        if self.forbidden_narrator:
            lines.append(
                "NARRATION (not dialogue quotes): never use "
                + ", ".join(f'"{t}"' for t in self.forbidden_narrator)
                + " — prefer anh ta / cô ấy / họ."
            )
        for g in self.glossary_notes[:12]:
            lines.append(f"- term: {g}")
        return "\n".join(lines)


def _norm_key(name: str) -> str:
    return re.sub(r"[^a-z0-9_]+", "_", (name or "").strip().lower()).strip("_")


def load_story_contract_file(story_id: str) -> StoryContract | None:
    sid = (story_id or "").strip()
    if not sid:
        return None
    path = STORY_BOUND / f"{sid}.contract.json"
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    pairs: list[ContractPair] = []
    seen: set[tuple[str, str]] = set()
    for raw in data.get("pairs") or []:
        if not isinstance(raw, dict):
            continue
        speaker = str(raw.get("speaker") or "").strip()
        addressee = str(raw.get("addressee") or "").strip()
        self_p = str(raw.get("self") or raw.get("self_pronoun") or "").strip()
        you_p = str(raw.get("you") or raw.get("you_pronoun") or "").strip()
        if not speaker or not addressee or not self_p or not you_p:
            continue
        key = (_norm_key(speaker), _norm_key(addressee))
        if not key[0] or not key[1]:
            continue
        if key in seen:
            continue  # first wins; reject duplicate normalized pairs
        seen.add(key)
        forb_raw = raw.get("forbidden_you") or []
        if not isinstance(forb_raw, list):
            forb_raw = []
        pairs.append(
            ContractPair(
                speaker=speaker,
                addressee=addressee,
                self_pronoun=self_p,
                you_pronoun=you_p,
                forbidden_you=[str(x).strip() for x in forb_raw if str(x).strip()],
                note=str(raw.get("note") or "").strip(),
            )
        )
    notes_raw = data.get("glossary_notes") or []
    if not isinstance(notes_raw, list):
        notes_raw = []
    notes = [str(x).strip() for x in notes_raw if str(x).strip()]
    narr_raw = data.get("forbidden_narrator") or []
    if not isinstance(narr_raw, list):
        narr_raw = []
    forbidden_narrator = [str(x).strip() for x in narr_raw if str(x).strip()]
    genre_hint = str(data.get("genre_hint") or "").strip()
    return StoryContract(
        story_id=sid,
        pairs=pairs,
        glossary_notes=notes,
        forbidden_narrator=forbidden_narrator,
        genre_hint=genre_hint,
    )


def build_story_contract_from_context(ctx: Any) -> StoryContract:
    """Build contract from context relationships with complete self/you."""
    import os

    sid = str(getattr(ctx, "story_id", "") or "")
    # Snapshot mode: never reload live contract file — use frozen ctx only.
    if (os.environ.get("FLEET_SNAPSHOT_MODE") or "").strip() == "1" or getattr(
        ctx, "snapshot_mode", False
    ):
        frozen = str(getattr(ctx, "frozen_contract_prompt_block", "") or "")
        pairs: list[ContractPair] = []
        seen: set[tuple[str, str]] = set()
        for r in getattr(ctx, "relationships", None) or []:
            speaker = str(getattr(r, "speaker", "") or "").strip()
            addressee = str(getattr(r, "addressee", "") or "").strip()
            self_p = str(getattr(r, "self_pronoun", "") or "").strip()
            you_p = str(getattr(r, "you_pronoun", "") or "").strip()
            key = (_norm_key(speaker), _norm_key(addressee))
            if not (key[0] and key[1] and self_p and you_p) or key in seen:
                continue
            seen.add(key)
            forb = getattr(r, "forbidden_you", None) or []
            if not isinstance(forb, list):
                forb = []
            pairs.append(
                ContractPair(
                    speaker=speaker,
                    addressee=addressee,
                    self_pronoun=self_p,
                    you_pronoun=you_p,
                    forbidden_you=[str(x).strip() for x in forb if str(x).strip()],
                    note=str(getattr(r, "note", "") or ""),
                )
            )
        notes: list[str] = []
        contract = StoryContract(story_id=sid, pairs=pairs, glossary_notes=notes)
        if frozen and not contract.prompt_block():
            # Preserve exact frozen prompt when pairs empty but block was stamped
            contract.glossary_notes = [frozen] if frozen else []
        return contract

    file_c = load_story_contract_file(sid)
    pairs = list(file_c.pairs) if file_c else []
    seen = {(_norm_key(p.speaker), _norm_key(p.addressee)) for p in pairs}
    locked = []
    if hasattr(ctx, "locked_relationship_pairs"):
        locked = ctx.locked_relationship_pairs()
    elif hasattr(ctx, "relationships"):
        locked = [
            r for r in (ctx.relationships or [])
            if (getattr(r, "self_pronoun", "") or "").strip()
            and (getattr(r, "you_pronoun", "") or "").strip()
        ]
    for r in locked:
        speaker = str(getattr(r, "speaker", "") or "").strip()
        addressee = str(getattr(r, "addressee", "") or "").strip()
        key = (_norm_key(speaker), _norm_key(addressee))
        if not key[0] or not key[1] or key in seen:
            continue
        seen.add(key)
        forb = getattr(r, "forbidden_you", None) or []
        if not isinstance(forb, list):
            forb = []
        pairs.append(
            ContractPair(
                speaker=speaker,
                addressee=addressee,
                self_pronoun=r.self_pronoun,
                you_pronoun=r.you_pronoun,
                forbidden_you=[str(x).strip() for x in forb if str(x).strip()],
                note=str(getattr(r, "note", "") or ""),
            )
        )
    notes = list(file_c.glossary_notes) if file_c else []
    forbidden_narrator = list(file_c.forbidden_narrator) if file_c else []
    genre_hint = str(getattr(file_c, "genre_hint", "") or "") if file_c else ""
    return StoryContract(
        story_id=sid,
        pairs=pairs,
        glossary_notes=notes,
        forbidden_narrator=forbidden_narrator,
        genre_hint=genre_hint,
    )


def apply_contract_lock_to_turns(
    turns: list[dict[str, Any]],
    contract: StoryContract,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Override self/you when turn speaker/addressee match a contract pair."""
    stats = {"hits": 0, "misses": 0}
    if not contract.pairs or not turns:
        return turns, stats
    by_pair: dict[tuple[str, str], ContractPair] = {}
    for p in contract.pairs:
        key = (_norm_key(p.speaker), _norm_key(p.addressee))
        if not key[0] or not key[1]:
            continue  # fail-closed: never index empty identities
        by_pair.setdefault(key, p)
    out: list[dict[str, Any]] = []
    for turn in turns:
        t = dict(turn)
        sp = _norm_key(str(t.get("speaker") or ""))
        ad = _norm_key(str(t.get("addressee") or ""))
        if not sp or not ad:
            stats["misses"] += 1
            out.append(t)
            continue
        pair = by_pair.get((sp, ad))
        if not pair:
            stats["misses"] += 1
            out.append(t)
            continue
        t["self_pronoun_vi"] = pair.self_pronoun
        t["you_pronoun_vi"] = pair.you_pronoun
        if pair.forbidden_you:
            t["forbidden_you"] = list(pair.forbidden_you)
        t["matrix_locked"] = True
        t["contract_locked"] = True
        stats["hits"] += 1
        out.append(t)
    return out, stats
