#!/usr/bin/env python3
"""TP P1-Alpha — Polish Integrity quality report generator (offline, no LLM, no DB).

Reads the benchmark raw JSON produced by tp_polish_integrity_benchmark.py and emits a
Markdown report whose metric families are kept SEPARATE (GPT review requirement):

  1. Timing (wall seconds per anchor/profile).
  2. Register integrity (polish_delta flags: introduced/corrected pronoun & person-flip events).
  3. Pronoun register counts (toi/tao/ban/cau/may) translated vs polished vs output.
  4. Fluency proxy (English-residue tokens, length ratio) — reported on its own, never mixed in.
  5. Semantic-delta guard verdicts (frozen profile D only: PASS/UNKNOWN/FAIL/REVERTED counts).
  6. Before/after passages (frozen --dump-text only): real differing lines, B vs C vs D.

Usage:
  tp_polish_integrity_report.py --abc .agent/TP_P1A_BENCHMARK_RAW.json \
      [--frozen .agent/TP_P1A_FROZEN_RAW.json] [--passages 16] \
      [--out .agent/TP_P1A_QUALITY_REPORT.md]
"""
from __future__ import annotations

import argparse
import difflib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.story_pipeline.polish_integrity_metrics import (  # noqa: E402
    audit_may_occurrences,
    score_polish_delta,
)


def _load(path: str | None) -> list[dict]:
    if not path:
        return []
    p = Path(path)
    if not p.exists():
        return []
    data = json.loads(p.read_text())
    return list(data.get("results") or [])


def _flag_summary(delta: dict | None) -> str:
    if not delta:
        return "—"
    flags = delta.get("flags") or []
    if not flags:
        return "clean"
    return ",".join(flags)


def _nonzero_events(delta: dict | None) -> dict:
    """Integrity events the delta scorer measured (independent of whether a flag fired)."""
    if not delta:
        return {}
    keys = ("tao_introduced", "toi_reduced", "ban_erased", "cau_erased",
            "may_introduced", "person_flip_3to1")
    return {k: delta.get(k) for k in keys if delta.get(k)}


def section_timing(abc: list[dict]) -> str:
    lines = ["## 1. Timing (wall seconds)", "",
             "| Anchor | Profile | Desc | wall_s |", "|---|---|---|---|"]
    for r in abc:
        lines.append(f"| {r.get('anchor')} | {r.get('profile')} | "
                     f"{r.get('profile_desc')} | {r.get('wall_s')} |")
    return "\n".join(lines)


def section_integrity(abc: list[dict]) -> str:
    lines = ["## 2. Register integrity (polish_delta) — v1 vs v2 kept separate", "",
             "v1 flags = the frozen benchmark criterion. v2 suspicious_signals = independent "
             "coverage added after Regressor ch2/B exposed a blind spot (+mày introduced without "
             "bạn/cậu erasure passed v1 with flags=[]). Profile A is translate-only (no polish → n/a).",
             "", "| Anchor | Profile | v1 flags | v2 suspicious_signals | measured events |",
             "|---|---|---|---|---|"]
    v1_fired = v2_fired = 0
    for r in abc:
        d = r.get("polish_delta")
        is_a = r.get("profile") == "A"
        v1 = "n/a (translate-only)" if is_a else _flag_summary(d)
        v2 = "n/a" if is_a else (",".join((d or {}).get("suspicious_signals") or []) or "clean"
                                 if d is not None else "—")
        if d and d.get("flags"):
            v1_fired += 1
        if d and d.get("suspicious_signals"):
            v2_fired += 1
        ev = _nonzero_events(d)
        ev_s = ", ".join(f"{k}={v}" for k, v in ev.items()) or "—"
        lines.append(f"| {r.get('anchor')} | {r.get('profile')} | {v1} | {v2} | {ev_s} |")
    npol = sum(1 for r in abc if r.get("profile") != "A")
    lines.append("")
    lines.append(f"**Polish runs with ≥1 v1 flag:** {v1_fired} / {npol}. "
                 f"**With ≥1 v2 signal:** {v2_fired} / {npol}.")
    lines.append("")
    lines.append("> Note: a difference between v1 and v2 counts is the whole point — it is the "
                 "blind spot v1 missed, now visible. flags=0 alone must NOT be read as semantic "
                 "integrity (per review guidance).")
    return "\n".join(lines)


def section_pronouns(abc: list[dict]) -> str:
    lines = ["## 3. Pronoun register counts (toi/tao/ban/cau/may)", "",
             "`tao`/`may` = coarse register that western_fantasy must avoid; `toi` = neutral. "
             "Translated vs output shows whether polish shifted register.", "",
             "| Anchor | Profile | translated | output |", "|---|---|---|---|"]
    for r in abc:
        tc = r.get("translated_counts") or {}
        oc = r.get("output_counts") or {}
        def fmt(c):
            return " ".join(f"{k}={c.get(k, 0)}" for k in ("toi", "tao", "ban", "cau", "may"))
        lines.append(f"| {r.get('anchor')} | {r.get('profile')} | {fmt(tc)} | {fmt(oc)} |")
    return "\n".join(lines)


def section_fluency(abc: list[dict]) -> str:
    lines = ["## 4. Fluency proxy (reported separately)", "",
             "English-residue tokens (lower = fewer untranslated EN words left in output) and "
             "length ratio (output_len / raw_char_len). These are proxies, NOT a quality verdict.",
             "", "| Anchor | Profile | en_residue | out_len | raw_len | len_ratio |",
             "|---|---|---|---|---|---|"]
    for r in abc:
        fl = r.get("fluency") or {}
        en = fl.get("en_residue_tokens")
        outl = r.get("polished_len") or r.get("translated_len") or fl.get("char_len")
        rawl = r.get("raw_char_len") or 0
        ratio = round(outl / rawl, 3) if (outl and rawl) else "—"
        lines.append(f"| {r.get('anchor')} | {r.get('profile')} | {en} | {outl} | {rawl} | {ratio} |")
    return "\n".join(lines)


def section_guard(frozen: list[dict]) -> str:
    if not frozen:
        return ("## 5. Semantic-delta guard verdicts (frozen D)\n\n"
                "_No frozen run loaded — run `--mode frozen --profiles B,C,D` to populate._")
    lines = ["## 5. Semantic-delta guard verdicts (frozen D)", "",
             "Profile D applies the full guard (conservative-register + semantic-delta). "
             "Verdict counts come from the guard's per-span decisions.", "",
             "| Anchor | Profile | guard verdicts |", "|---|---|---|"]
    any_d = False
    for r in frozen:
        if r.get("profile") == "D":
            any_d = True
            lines.append(f"| {r.get('anchor')} | D | {r.get('guard')} |")
    if not any_d:
        lines.append("| — | — | (profile D not in frozen set) |")
    return "\n".join(lines)


def _diff_passages(frozen_text: str, polished_text: str, limit: int) -> list[tuple[str, str]]:
    """Return up to `limit` (before, after) line pairs that actually differ."""
    fb = [ln for ln in frozen_text.splitlines() if ln.strip()]
    pa = [ln for ln in polished_text.splitlines() if ln.strip()]
    sm = difflib.SequenceMatcher(a=fb, b=pa, autojunk=False)
    pairs: list[tuple[str, str]] = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "replace":
            before = " ".join(fb[i1:i2]).strip()
            after = " ".join(pa[j1:j2]).strip()
            if before and after and before != after:
                pairs.append((before, after))
        if len(pairs) >= limit:
            break
    return pairs[:limit]


def section_passages(frozen: list[dict], limit: int) -> str:
    dumped = [r for r in frozen if r.get("frozen_text") is not None
              and r.get("polished_text")]
    if not dumped:
        return ("## 6. Before/after passages (frozen)\n\n"
                "_No text dump loaded — run `--mode frozen --dump-text` to capture real passages._")
    lines = ["## 6. Before/after passages (frozen; before = frozen translation, after = polish)", ""]
    per = max(2, limit // max(1, len(dumped)))
    for r in dumped:
        pairs = _diff_passages(r["frozen_text"], r["polished_text"], per)
        lines.append(f"### {r.get('anchor')} / profile {r.get('profile')} "
                     f"({r.get('profile_desc')}) — {len(pairs)} shown")
        if not pairs:
            lines.append("_No differing lines (polish left the frozen translation unchanged)._")
        for i, (b, a) in enumerate(pairs, 1):
            lines.append(f"{i}. **before:** {b}")
            lines.append(f"   **after:**  {a}")
        lines.append("")
    return "\n".join(lines)


def section_replay(frozen: list[dict]) -> str:
    """Re-score v1+v2 and audit "mày" on the SAVED frozen snapshots — no Ollama call."""
    dumped = [r for r in frozen if r.get("frozen_text") is not None and r.get("polished_text")]
    if not dumped:
        return ("## 7. Scorer replay on saved snapshots (v1/v2/audit)\n\n"
                "_No text dump loaded — run `--mode frozen --dump-text` to enable offline replay._")
    lines = ["## 7. Scorer replay on saved snapshots (v1/v2/audit — no Ollama)", "",
             "Deterministic re-score of the frozen before/after text. The `mày` audit classifies "
             "each occurrence; speaker/addressee binding is UNKNOWN (never auto-repaired).", "",
             "| Anchor | Profile | v1 flags | v2 signals | mày: narration/dialogue/ambiguous | non-pronoun |",
             "|---|---|---|---|---|---|"]
    audits: list[tuple[str, dict]] = []
    for r in dumped:
        d = score_polish_delta(r["frozen_text"], r["polished_text"])
        occ = audit_may_occurrences(r["polished_text"])
        pron = [o for o in occ if o["is_pronoun"]]
        narr = sum(1 for o in pron if o["context"] == "narration")
        dial = sum(1 for o in pron if o["context"] == "dialogue")
        amb = sum(1 for o in pron if o["context"] == "ambiguous")
        nonp = sum(1 for o in occ if not o["is_pronoun"])
        v1 = ",".join(d.flags) or "clean"
        v2 = ",".join(d.suspicious_signals) or "clean"
        lines.append(f"| {r.get('anchor')} | {r.get('profile')} | {v1} | {v2} | "
                     f"{narr}/{dial}/{amb} | {nonp} |")
        for o in pron:
            if o["context"] == "narration":
                audits.append((f"{r.get('anchor')}/{r.get('profile')}", o))
    if audits:
        lines.append("")
        lines.append("**Narration-context `mày` (highest-suspicion; up to 20 shown):**")
        for tag, o in audits[:20]:
            lines.append(f"- [{tag}] (binding={o['binding']}) {o['excerpt']}")
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--abc", default=".agent/TP_P1A_BENCHMARK_RAW.json")
    ap.add_argument("--frozen", default=".agent/TP_P1A_FROZEN_RAW.json")
    ap.add_argument("--passages", type=int, default=16)
    ap.add_argument("--out", default=".agent/TP_P1A_QUALITY_REPORT.md")
    args = ap.parse_args()

    abc = _load(args.abc)
    frozen = _load(args.frozen)

    n_err = sum(1 for r in abc if r.get("error"))
    header = [
        "# TP P1-Alpha — Polish Integrity Quality Report",
        "",
        f"- A/B/C pipeline runs loaded: **{len(abc)}** (errors: {n_err})",
        f"- Frozen runs loaded: **{len(frozen)}**",
        "- Flags under test (OFF by default in production): "
        "`POLISH_CONSERVATIVE_REGISTER`, `POLISH_SEMANTIC_DELTA_GUARD`.",
        "- Profiles: A=translate-only · B=baseline polish · C=conservative-register · "
        "D=conservative-register + semantic-delta guard (frozen only).",
        "- Metric families are kept separate below; fluency is a proxy, not a verdict.",
        "",
    ]
    parts = [
        "\n".join(header),
        section_timing(abc),
        section_integrity(abc),
        section_pronouns(abc),
        section_fluency(abc),
        section_guard(frozen),
        section_passages(frozen, args.passages),
        section_replay(frozen),
    ]
    out = "\n\n".join(parts) + "\n"
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(out)
    print(f"[WROTE] {args.out} ({len(abc)} abc + {len(frozen)} frozen records)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
