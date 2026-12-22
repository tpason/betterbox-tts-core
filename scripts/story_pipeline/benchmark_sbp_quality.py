#!/usr/bin/env python3
"""Before/after quality snapshot for Story-Bound Pipeline (SBP) slice 1.

Measures *offline* metrics only (no retranslate). Use this to prove:
  - fleet safety: negative mop fixtures (school "lớp học" must stay)
  - ship-killers: EN dialogue residue, blocking issues on DB chapters
  - compare two JSON snapshots → delta report with measured vs assumed notes

Usage:
  PYTHONPATH=.:scripts/story_pipeline viterbox/venv/bin/python \\
    scripts/story_pipeline/benchmark_sbp_quality.py snapshot \\
    --label after --story-id 0f3e3695-cb82-4e51-bc60-9d766c206f4e --from 1 --to 3

  PYTHONPATH=.:scripts/story_pipeline viterbox/venv/bin/python \\
    scripts/story_pipeline/benchmark_sbp_quality.py compare \\
    --before /tmp/betterbox-benchmark/sbp/before.json \\
    --after /tmp/betterbox-benchmark/sbp/after.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = Path(__file__).resolve().parent
for p in (str(ROOT), str(SCRIPT_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from check_translation_quality import (  # noqa: E402
    check_polished_quality,
    find_en_dialogue_residue,
    split_blocking_warnings,
)
from soft_voice import (  # noqa: E402
    apply_soft_surface_fixes,
    load_soft_voice_pack,
    soft_voice_quality_issues,
)

DEFAULT_OUT = Path("/tmp/betterbox-benchmark/sbp")
SOLDIER = "0f3e3695-cb82-4e51-bc60-9d766c206f4e"
SCHEMA_VERSION = "sbp_offline_v2"

# Fixtures: must NOT be rewritten for a non-Soldier story (fleet safety).
NEGATIVE_MOP_FIXTURES = [
    {
        "id": "school_lop_hoc",
        "genre": "xuyen_khong",
        "text": "Cô bé nói: Không có lớp học hôm nay. Mai mới khai giảng.",
        "must_keep": "Không có lớp học",
        "must_not": "Không có Class",
    },
    {
        "id": "limp_metaphor_other",
        "genre": "western_fantasy",
        "text": "Anh ta lim dim đi vào giấc ngủ sau ca trực.",
        "must_keep": "lim dim đi",
        "must_not": "khập khiễng đi",
    },
]


def _chapter_metrics(
    *,
    chapter: int,
    polished: str,
    raw: str,
    genre: str,
    char_map: str,
    source_language: str,
) -> dict[str, Any]:
    issues = check_polished_quality(
        polished or "",
        source_text=raw or "",
        source_language=source_language,
        genre=genre,
        char_map_path=char_map or "",
    )
    blocking, warnings = split_blocking_warnings(issues, source_language=source_language)
    en_dlg = find_en_dialogue_residue(polished or "")
    soft = soft_voice_quality_issues(polished or "", genre=genre)
    killers = {
        "According to": (polished or "").count("According to"),
        "lớp học": (polished or "").count("lớp học"),
        "Thiếu tá": (polished or "").count("Thiếu tá"),
        "lim dim đi": (polished or "").count("lim dim đi"),
    }
    return {
        "chapter": chapter,
        "chars": len(polished or ""),
        "blocking": blocking,
        "blocking_n": len(blocking),
        "warnings_n": len(warnings),
        "en_dialogue_n": len(en_dlg),
        "soft_voice": soft,
        "killers": killers,
        "ok": not blocking and not en_dlg,
    }


def _mop_fixture_metrics(story_id: str, *, ignore_story_ids: bool = False) -> list[dict[str, Any]]:
    load_soft_voice_pack.cache_clear()
    rows: list[dict[str, Any]] = []
    for fix in NEGATIVE_MOP_FIXTURES:
        if ignore_story_ids:
            # Simulate pre-v47 genre-wide mop (Codex failure mode).
            from soft_voice import _merged_surface_fix_items
            import re

            out = fix["text"]
            corr: dict[str, str] = {}
            genre_parts = {fix["genre"]}
            items = _merged_surface_fix_items(fix["genre"])
            items.sort(key=lambda x: len(str(x.get("from") or "")), reverse=True)
            for item in items:
                surface = str(item.get("from") or "").strip()
                replacement = str(item.get("to") or "").strip()
                if not surface or not replacement:
                    continue
                # legacy: ignore story_ids; honor genres if present else apply
                only_genres = item.get("genres")
                only_stories = item.get("story_ids")
                if only_stories and not only_genres:
                    # v47 soldier rows have story_ids only — legacy treated them as genre xuyen
                    if fix["genre"] not in {"xuyen_khong", "western_fantasy", "he_thong"}:
                        continue
                elif only_genres:
                    allowed = {str(g).strip().lower() for g in only_genres if str(g).strip()}
                    if allowed and not (genre_parts & allowed):
                        continue
                pat = re.compile(re.escape(surface), re.IGNORECASE)
                if pat.search(out):
                    out, n = pat.subn(replacement, out)
                    if n:
                        corr[surface] = replacement
        else:
            out, corr = apply_soft_surface_fixes(
                fix["text"], genre=fix["genre"], story_id=story_id
            )
        kept = fix["must_keep"] in out
        polluted = fix["must_not"] in out
        rows.append(
            {
                "id": fix["id"],
                "kept_ok": kept,
                "polluted": polluted,
                "corrections": corr,
                "pass": kept and not polluted,
            }
        )
    return rows


def cmd_snapshot(args: argparse.Namespace) -> int:
    from story_db.story_pipeline_db import db

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    story_id = args.story_id
    genre = args.genre
    lang = "en"

    with db.connect() as conn:
        row = conn.execute(
            "SELECT metadata->>'char_map_content' AS cm, metadata->>'genre' AS genre FROM stories WHERE id=%s",
            (story_id,),
        ).fetchone()
        if not row:
            print(f"[ERROR] story not found: {story_id}", file=sys.stderr)
            return 2
        char_map = row.get("cm") if isinstance(row, dict) else row[0]
        meta_genre = row.get("genre") if isinstance(row, dict) else row[1]
        genre = genre or meta_genre or "xuyen_khong"
        chapters = conn.execute(
            """
            SELECT chapter_number, raw_text_content, polished_text_content
            FROM chapters
            WHERE story_id=%s AND chapter_number BETWEEN %s AND %s
            ORDER BY chapter_number
            """,
            (story_id, args.from_chapter, args.to_chapter),
        ).fetchall()

    chapter_rows = []
    source_parts: list[str] = []
    output_parts: list[str] = []
    for row in chapters:
        if isinstance(row, dict):
            ch, raw, vi = row["chapter_number"], row["raw_text_content"], row["polished_text_content"]
        else:
            ch, raw, vi = row
        source_parts.append(
            f"{int(ch)}:{hashlib.sha256((raw or '').encode()).hexdigest()}"
        )
        output_parts.append(
            f"{int(ch)}:{hashlib.sha256((vi or '').encode()).hexdigest()}"
        )
        chapter_rows.append(
            _chapter_metrics(
                chapter=int(ch),
                polished=vi or "",
                raw=raw or "",
                genre=genre,
                char_map=char_map or "",
                source_language=lang,
            )
        )

    # Fleet safety: other story (current) vs legacy genre-wide simulation (before)
    other_id = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
    mop_other = _mop_fixture_metrics(other_id)
    mop_legacy = _mop_fixture_metrics(other_id, ignore_story_ids=True)
    source_corpus_hash = hashlib.sha256("|".join(source_parts).encode()).hexdigest()[:32]
    output_hash = hashlib.sha256("|".join(output_parts).encode()).hexdigest()[:32]
    snap = {
        "label": args.label,
        "schema_version": SCHEMA_VERSION,
        "is_simulation": False,
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "story_id": story_id,
        "genre": genre,
        "slice": "sbp_stabilize_v1",
        "from_chapter": args.from_chapter,
        "to_chapter": args.to_chapter,
        "expected_chapter_n": max(0, args.to_chapter - args.from_chapter + 1),
        # Codex: source identity separate from polished output (before≠after output OK)
        "source_corpus_hash": source_corpus_hash,
        "output_hash": output_hash,
        "corpus_hash": source_corpus_hash,  # alias = source-only (compat)
        "analyzer": {
            "module": "benchmark_sbp_quality",
            "schema_version": SCHEMA_VERSION,
            "soft_voice_pack_version": (load_soft_voice_pack() or {}).get("version"),
        },
        "chapters": chapter_rows,
        "chapter_ok_n": sum(1 for r in chapter_rows if r["ok"]),
        "chapter_n": len(chapter_rows),
        "mop_as_other_story": mop_other,
        "mop_as_this_story": _mop_fixture_metrics(story_id),
        "mop_legacy_genre_wide_sim": mop_legacy,
        "fleet_safety_pass": all(r["pass"] for r in mop_other),
        "fleet_safety_legacy_pass": all(r["pass"] for r in mop_legacy),
        "notes": {
            "measured": [
                "offline blocking / en_dialogue / soft_voice on DB polished text",
                "negative mop fixtures (other story must not be rewritten)",
            ],
            "simulation_only": [
                "before_sim_legacy_mop = same DB chapters + legacy genre-wide mop fixtures",
                "NOT a frozen historical baseline of pre-change prose",
            ],
            "not_measured_this_slice": [
                "deep-read naturalness / DocLN pairwise",
                "full retranslate A/B quality delta",
            ],
        },
    }
    if len(chapter_rows) < snap["expected_chapter_n"]:
        print(
            json.dumps({
                "error": "incomplete_chapters",
                "got": len(chapter_rows),
                "expected": snap["expected_chapter_n"],
            }, indent=2),
            file=sys.stderr,
        )
        return 1
    path = out_dir / f"{args.label}.json"
    path.write_text(json.dumps(snap, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # Paired SIMULATION of legacy mop — not a measured historical before
    before_sim = dict(snap)
    before_sim["label"] = "before_sim_legacy_mop"
    before_sim["is_simulation"] = True
    before_sim["simulation_kind"] = "legacy_genre_wide_mop"
    before_sim["fleet_safety_pass"] = snap["fleet_safety_legacy_pass"]
    before_sim["mop_as_other_story"] = mop_legacy
    before_path = out_dir / "before_sim_legacy_mop.json"
    before_path.write_text(json.dumps(before_sim, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(json.dumps({
        "wrote": str(path),
        "wrote_before_sim": str(before_path),
        "before_sim_is_simulation": True,
        "chapter_ok": f"{snap['chapter_ok_n']}/{snap['chapter_n']}",
        "fleet_safety_pass": snap["fleet_safety_pass"],
        "fleet_safety_legacy_pass": snap["fleet_safety_legacy_pass"],
        "mop_other": snap["mop_as_other_story"],
        "mop_legacy": mop_legacy,
    }, ensure_ascii=False, indent=2))
    return 0


def cmd_compare(args: argparse.Namespace) -> int:
    before = json.loads(Path(args.before).read_text(encoding="utf-8"))
    after = json.loads(Path(args.after).read_text(encoding="utf-8"))

    if not before.get("chapters") or not after.get("chapters"):
        print(json.dumps({"error": "empty_snapshot", "verdict": "insufficient_data"}, indent=2))
        return 1

    b_schema = before.get("schema_version") or "legacy"
    a_schema = after.get("schema_version") or "legacy"
    # Legacy snapshots: explicit insufficient-data (no silent bypass)
    if b_schema == "legacy" or a_schema == "legacy":
        print(json.dumps({
            "error": "legacy_snapshot_unsupported",
            "before_schema": b_schema,
            "after_schema": a_schema,
            "verdict": "insufficient_data",
            "note": "Re-run snapshot under sbp_offline_v2 with source_corpus_hash + analyzer.",
        }, indent=2))
        return 1
    if b_schema != a_schema:
        print(json.dumps({
            "error": "incompatible_schema",
            "before_schema": b_schema,
            "after_schema": a_schema,
            "verdict": "insufficient_data",
        }, indent=2))
        return 1
    if before.get("story_id") != after.get("story_id"):
        print(json.dumps({
            "error": "story_id_mismatch",
            "before": before.get("story_id"),
            "after": after.get("story_id"),
            "verdict": "insufficient_data",
        }, indent=2))
        return 1
    if (
        before.get("from_chapter") != after.get("from_chapter")
        or before.get("to_chapter") != after.get("to_chapter")
    ):
        print(json.dumps({
            "error": "chapter_range_mismatch",
            "verdict": "insufficient_data",
        }, indent=2))
        return 1

    def _source_hash(snap: dict[str, Any]) -> str:
        return str(snap.get("source_corpus_hash") or snap.get("corpus_hash") or "")

    b_src, a_src = _source_hash(before), _source_hash(after)
    if not b_src or not a_src:
        print(json.dumps({
            "error": "missing_source_corpus_hash",
            "verdict": "insufficient_data",
        }, indent=2))
        return 1
    if b_src != a_src:
        print(json.dumps({
            "error": "source_corpus_hash_mismatch",
            "before": b_src,
            "after": a_src,
            "verdict": "insufficient_data",
        }, indent=2))
        return 1

    b_an = before.get("analyzer") or {}
    a_an = after.get("analyzer") or {}
    if not b_an or not a_an:
        print(json.dumps({
            "error": "missing_analyzer",
            "verdict": "insufficient_data",
        }, indent=2))
        return 1
    if (
        b_an.get("module") != a_an.get("module")
        or b_an.get("schema_version") != a_an.get("schema_version")
    ):
        print(json.dumps({
            "error": "analyzer_mismatch",
            "before": b_an,
            "after": a_an,
            "verdict": "insufficient_data",
        }, indent=2))
        return 1
    b_pack = b_an.get("soft_voice_pack_version")
    a_pack = a_an.get("soft_voice_pack_version")
    if b_pack is None or a_pack is None or str(b_pack).strip() == "" or str(a_pack).strip() == "":
        print(json.dumps({
            "error": "missing_soft_voice_pack_version",
            "verdict": "insufficient_data",
        }, indent=2))
        return 1
    if str(b_pack) != str(a_pack):
        print(json.dumps({
            "error": "soft_voice_pack_version_mismatch",
            "before": b_pack,
            "after": a_pack,
            "verdict": "insufficient_data",
        }, indent=2))
        return 1
    if before.get("is_simulation"):
        print(
            "[note] before is a SIMULATION (legacy mop), not a frozen historical baseline",
            file=sys.stderr,
        )

    def _ch_map(snap: dict[str, Any]) -> dict[int, dict[str, Any]]:
        return {int(r["chapter"]): r for r in snap.get("chapters") or []}

    b_ch, a_ch = _ch_map(before), _ch_map(after)
    missing = sorted(set(b_ch) ^ set(a_ch))
    if missing:
        print(json.dumps({
            "error": "chapter_set_mismatch",
            "missing_or_extra": missing,
            "verdict": "insufficient_data",
        }, indent=2))
        return 1
    expected_n = after.get("expected_chapter_n") or before.get("expected_chapter_n")
    if expected_n and len(a_ch) != int(expected_n):
        print(json.dumps({
            "error": "incomplete_chapters",
            "got": len(a_ch),
            "expected": expected_n,
            "verdict": "insufficient_data",
        }, indent=2))
        return 1
    chapter_deltas = []
    for ch in sorted(set(b_ch) | set(a_ch)):
        b, a = b_ch.get(ch, {}), a_ch.get(ch, {})
        chapter_deltas.append({
            "chapter": ch,
            "blocking_n": {"before": b.get("blocking_n"), "after": a.get("blocking_n"),
                           "delta": (a.get("blocking_n") or 0) - (b.get("blocking_n") or 0)},
            "en_dialogue_n": {"before": b.get("en_dialogue_n"), "after": a.get("en_dialogue_n"),
                             "delta": (a.get("en_dialogue_n") or 0) - (b.get("en_dialogue_n") or 0)},
            "ok": {"before": b.get("ok"), "after": a.get("ok")},
        })

    b_fleet = before.get("fleet_safety_pass")
    a_fleet = after.get("fleet_safety_pass")
    report = {
        "compared_at": datetime.now(timezone.utc).isoformat(),
        "before_label": before.get("label"),
        "after_label": after.get("label"),
        "fleet_safety": {
            "before": b_fleet,
            "after": a_fleet,
            "improved": (not b_fleet) and bool(a_fleet),
        },
        "fleet_safety_vs_legacy": {
            "legacy_sim_pass": after.get("fleet_safety_legacy_pass"),
            "current_pass": after.get("fleet_safety_pass"),
            "upgrade": (
                (not after.get("fleet_safety_legacy_pass"))
                and bool(after.get("fleet_safety_pass"))
            ),
        },
        "chapter_ok": {
            "before": f"{before.get('chapter_ok_n')}/{before.get('chapter_n')}",
            "after": f"{after.get('chapter_ok_n')}/{after.get('chapter_n')}",
        },
        "quality_score_proxy": {
            "note": (
                "Proxy = chapter_ok_rate + fleet_safety (0/1). "
                "Not a deep-read naturalness score."
            ),
            "before_chapter_ok_rate": (
                (before.get("chapter_ok_n") or 0) / max(before.get("chapter_n") or 1, 1)
            ),
            "after_chapter_ok_rate": (
                (after.get("chapter_ok_n") or 0) / max(after.get("chapter_n") or 1, 1)
            ),
            "fleet_safety_before": 1.0 if b_fleet else 0.0,
            "fleet_safety_after": 1.0 if a_fleet else 0.0,
            "fleet_safety_delta_pp": (
                (100.0 if a_fleet else 0.0) - (100.0 if b_fleet else 0.0)
            ),
        },
        "chapter_deltas": chapter_deltas,
        "honesty": {
            "what_this_proves": (
                "Slice 1 proves fleet mop safety + offline ship-killer metrics on existing DB text. "
                "It does NOT prove deep-read naturalness upgrade % from retranslate."
            ),
            "before_is_simulation": bool(before.get("is_simulation")),
            "next_measured_upgrade": (
                "Run translate profile A/B (spine vs SBP) on 2 stories × 3 chapters, "
                "then compare deep-read checklist + relation hits."
            ),
        },
    }
    out = Path(args.report) if args.report else Path(args.after).with_name("compare_report.json")
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    print(f"\n[wrote] {out}")
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_snap = sub.add_parser("snapshot", help="Capture offline quality snapshot")
    p_snap.add_argument("--label", required=True, help="before | after | …")
    p_snap.add_argument("--story-id", default=SOLDIER)
    p_snap.add_argument("--from-chapter", type=int, default=1)
    p_snap.add_argument("--to-chapter", type=int, default=3)
    p_snap.add_argument("--genre", default="")
    p_snap.add_argument("--out-dir", default=str(DEFAULT_OUT))
    p_snap.set_defaults(func=cmd_snapshot)

    p_cmp = sub.add_parser("compare", help="Diff two snapshots")
    p_cmp.add_argument("--before", required=True)
    p_cmp.add_argument("--after", required=True)
    p_cmp.add_argument("--report", default="")
    p_cmp.set_defaults(func=cmd_compare)

    args = parser.parse_args()
    raise SystemExit(args.func(args))


if __name__ == "__main__":
    main()
