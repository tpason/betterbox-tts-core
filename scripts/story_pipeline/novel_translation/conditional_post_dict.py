"""GalTransl-style conditional post-dict (context-signal gated replace).

Format (story_bound/{story_id}.post_dict.json):
  {
    "rules": [
      {"when": "source", "signal": "Sergeant", "find": "Thiếu tá", "replace": "Trung sĩ"},
      {"when": "dest", "signal": "!mày", "find": "ngươi", "replace": "cậu"}
    ]
  }

Codex fail-closed:
- source-gated rules require explicit paired (src, dest) segments — never infer
  alignment from assembled chapter text (single-newline / same-paragraph bleed).
- dest-gated rules apply per destination line; signal must be in that line.
- find uses whole-phrase boundaries.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
STORY_BOUND = ROOT / "story_data" / "seed_glossaries" / "story_bound"


@dataclass(frozen=True)
class CondRule:
    when: str  # source | dest
    signal: str
    find: str
    replace: str


def _signal_matches(haystack: str, signal: str) -> bool:
    raw = (signal or "").strip()
    if not raw:
        return False
    negate = raw.startswith("!")
    expr = raw[1:].strip() if negate else raw
    # Case-insensitive so "Thiếu tá" signal hits "thiếu tá" in dest.
    hay = haystack.casefold()

    def _one(token: str) -> bool:
        t = token.strip()
        return bool(t) and t.casefold() in hay

    if "[and]" in expr:
        parts = [p for p in expr.split("[and]") if p.strip()]
        hit = all(_one(p) for p in parts) if parts else False
    elif "[or]" in expr:
        parts = [p for p in expr.split("[or]") if p.strip()]
        hit = any(_one(p) for p in parts) if parts else False
    else:
        hit = _one(expr)
    return (not hit) if negate else hit


def _phrase_replace(text: str, find: str, replace: str) -> tuple[str, int]:
    """Replace whole-phrase `find` only (Unicode-aware, case-insensitive)."""
    needle = (find or "").strip()
    if not needle:
        return text, 0
    pat = re.compile(
        rf"(?<![\w]){re.escape(needle)}(?![\w])",
        re.UNICODE | re.IGNORECASE,
    )
    return pat.subn(replace, text)


def load_post_dict_rules(story_id: str) -> list[CondRule]:
    sid = (story_id or "").strip()
    if not sid:
        return []
    path = STORY_BOUND / f"{sid}.post_dict.json"
    if not path.is_file():
        cpath = STORY_BOUND / f"{sid}.contract.json"
        if not cpath.is_file():
            return []
        path = cpath
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    if not isinstance(data, dict):
        return []
    raw_rules = data.get("post_dict") or data.get("rules") or []
    out: list[CondRule] = []
    for raw in raw_rules:
        if not isinstance(raw, dict):
            continue
        find = str(raw.get("find") or raw.get("search") or "").strip()
        replace = str(raw.get("replace") or raw.get("dst") or "")
        signal = str(raw.get("signal") or raw.get("judgment") or "").strip()
        when = str(raw.get("when") or raw.get("side") or "source").strip().lower()
        if when in {"pre", "pre_jp", "src", "en"}:
            when = "source"
        if when in {"post", "post_jp", "vi", "zh"}:
            when = "dest"
        if when not in {"source", "dest"} or not find or not signal:
            continue
        out.append(CondRule(when=when, signal=signal, find=find, replace=replace))
    return out


def apply_conditional_post_dict_paired(
    pairs: list[tuple[str, str]],
    *,
    rules: list[CondRule],
) -> tuple[list[str], list[str]]:
    """Apply rules to explicit (source_seg, dest_seg) pairs. Returns dest list + tags."""
    corr: list[str] = []
    out: list[str] = []
    for src_seg, dest_seg in pairs:
        new_seg = dest_seg
        for rule in rules:
            hay = src_seg if rule.when == "source" else new_seg
            if not _signal_matches(hay, rule.signal):
                continue
            replaced, n = _phrase_replace(new_seg, rule.find, rule.replace)
            if n:
                new_seg = replaced
                corr.append(f"post_dict:{rule.find}->{rule.replace}")
        out.append(new_seg)
    return out, corr


def apply_conditional_post_dict(
    dest_text: str,
    *,
    source_text: str = "",
    story_id: str = "",
    rules: list[CondRule] | None = None,
    paired_segments: list[tuple[str, str]] | None = None,
) -> tuple[str, list[str]]:
    """Chapter-level apply.

    - If ``paired_segments`` given: full source+dest rules on those pairs.
    - Else: dest-gated rules only, per destination line (fail-closed for source).
    """
    text = dest_text or ""
    active = rules if rules is not None else load_post_dict_rules(story_id)
    if not active or not text:
        return text, []

    if paired_segments is not None:
        if not paired_segments:
            return text, []
        segs, corr = apply_conditional_post_dict_paired(paired_segments, rules=active)
        # Reconstruct with same newline style as dest when possible
        if "\n" in text:
            return "\n".join(segs), corr
        return "".join(segs), corr

    # Assembled chapter — Codex: never run source-gated without true pairs
    dest_rules = [r for r in active if r.when == "dest"]
    if not dest_rules:
        return text, []

    lines = text.split("\n")
    corr: list[str] = []
    out_lines: list[str] = []
    for line in lines:
        new_line = line
        for rule in dest_rules:
            if not _signal_matches(new_line, rule.signal):
                continue
            replaced, n = _phrase_replace(new_line, rule.find, rule.replace)
            if n:
                new_line = replaced
                corr.append(f"post_dict:{rule.find}->{rule.replace}")
        out_lines.append(new_line)
    return "\n".join(out_lines), corr
