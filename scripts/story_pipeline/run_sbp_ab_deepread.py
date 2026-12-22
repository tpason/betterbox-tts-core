#!/usr/bin/env python3
"""A/B translate: spine vs SBP on N stories × chapters, then deep-read score.

Dry-run (no DB save). Writes artifacts under /tmp/betterbox-benchmark/sbp_ab/.

Usage:
  PYTHONPATH=.:scripts/story_pipeline viterbox/venv/bin/python \\
    scripts/story_pipeline/run_sbp_ab_deepread.py run \\
    --stories 0f3e3695-cb82-4e51-bc60-9d766c206f4e,d8bcc486-b7ad-427f-958f-185f75df451e \\
    --from-chapter 1 --to-chapter 3 --model qwen3:14b

  PYTHONPATH=.:scripts/story_pipeline viterbox/venv/bin/python \\
    scripts/story_pipeline/run_sbp_ab_deepread.py deepread --run-dir /tmp/betterbox-benchmark/sbp_ab/<stamp>

  PYTHONPATH=.:scripts/story_pipeline viterbox/venv/bin/python \\
    scripts/story_pipeline/run_sbp_ab_deepread.py report --run-dir ...
"""
from __future__ import annotations

import argparse
import json
import logging
import math
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = Path(__file__).resolve().parent
for p in (str(ROOT), str(SCRIPT_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

log = logging.getLogger("sbp_ab")
BENCH = SCRIPT_DIR / "benchmark_translate_profiles.py"
DEFAULT_ROOT = Path("/tmp/betterbox-benchmark/sbp_ab")
DEFAULT_STORIES = (
    "0f3e3695-cb82-4e51-bc60-9d766c206f4e,"  # Soldier — has story contract
    "d8bcc486-b7ad-427f-958f-185f75df451e"  # Re-JAPAN — prior RLP proof story
)


def _stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def cmd_run(args: argparse.Namespace) -> int:
    stories = [s.strip() for s in args.stories.split(",") if s.strip()]
    run_dir = Path(args.output_dir) if args.output_dir else DEFAULT_ROOT / _stamp()
    run_dir.mkdir(parents=True, exist_ok=True)
    expected_n = (
        len(stories)
        * max(0, args.to_chapter - args.from_chapter + 1)
        * 2  # spine + sbp
    )
    meta = {
        "started_at": datetime.now(timezone.utc).isoformat(),
        "stories": stories,
        "from_chapter": args.from_chapter,
        "to_chapter": args.to_chapter,
        "profiles": ["spine", "sbp"],
        "expected_profile_runs": expected_n,
        "model": args.model,
        "ollama_url": args.ollama_url,
        "continue_on_error": bool(args.continue_on_error),
        "note": (
            "spine = bulk baseline (skip polish, rewrite always). "
            "sbp = polish on + relation lock + rewrite always + story soft mop."
        ),
    }
    (run_dir / "meta.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")

    results: list[dict[str, Any]] = []
    for sid in stories:
        story_out = run_dir / sid
        story_out.mkdir(parents=True, exist_ok=True)
        cmd = [
            str(ROOT / "viterbox/venv/bin/python"),
            str(BENCH),
            "--story-id",
            sid,
            "--model",
            args.model,
            "--ollama-url",
            args.ollama_url,
        ]
        if args.genre:
            cmd.extend(["--genre", args.genre])
        cmd.extend([
            "run",
            "--from-chapter",
            str(args.from_chapter),
            "--to-chapter",
            str(args.to_chapter),
            "--profiles",
            "spine,sbp",
            "--output-dir",
            str(story_out),
        ])
        log.info("RUN %s", " ".join(cmd))
        t0 = time.time()
        proc = subprocess.run(cmd, cwd=str(ROOT), env={**os.environ, "PYTHONPATH": f".:{SCRIPT_DIR}"})
        results.append({
            "story_id": sid,
            "exit_code": proc.returncode,
            "elapsed_s": round(time.time() - t0, 1),
            "out_dir": str(story_out),
        })
        if proc.returncode != 0:
            log.error("benchmark failed story=%s code=%s", sid, proc.returncode)
            if not args.continue_on_error:
                (run_dir / "results.json").write_text(json.dumps(results, indent=2) + "\n")
                return proc.returncode

    meta["finished_at"] = datetime.now(timezone.utc).isoformat()
    meta["all_stories_ok"] = all(r.get("exit_code") == 0 for r in results)
    (run_dir / "meta.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    (run_dir / "results.json").write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"run_dir": str(run_dir), "results": results}, indent=2))
    return 0 if meta["all_stories_ok"] else 1


def _find_vi_pair(story_dir: Path, chapter: int) -> tuple[Path | None, Path | None, Path | None]:
    """Return (en_src, spine_vi, sbp_vi) if present."""
    # benchmark layout: look for polished artifacts
    candidates = list(story_dir.rglob(f"*ch{chapter:04d}*")) + list(story_dir.rglob(f"*chapter_{chapter}*"))
    spine = sbp = en = None
    for p in story_dir.rglob("*"):
        if not p.is_file():
            continue
        name = p.name.lower()
        if f"ch{chapter:04d}" in name or f"chapter{chapter}" in name.replace("_", "") or f"_c{chapter}." in name:
            if "spine" in str(p).lower() and name.endswith((".vi.txt", ".txt")) and "en" not in name:
                spine = p
            if "sbp" in str(p).lower() and name.endswith((".vi.txt", ".txt")) and "en" not in name:
                sbp = p
            if name.endswith(".en.txt") or (name.endswith(".txt") and "raw" in name):
                en = p
    # Also scan summary JSON for paths
    for summary in story_dir.rglob("*.json"):
        try:
            data = json.loads(summary.read_text(encoding="utf-8"))
        except Exception:
            continue
        # scores list may include polished paths
        for row in data.get("scores") or data.get("chapters") or []:
            if int(row.get("chapter_number") or row.get("chapter") or 0) != chapter:
                continue
            prof = str(row.get("profile") or "")
            art = row.get("artifact") or row.get("polished_path") or ""
            if art and Path(art).is_file():
                if prof == "spine":
                    spine = Path(art)
                elif prof == "sbp":
                    sbp = Path(art)
    return en, spine, sbp


def _collect_artifacts(run_dir: Path) -> list[dict[str, Any]]:
    """Discover spine/sbp polished texts from benchmark output dirs."""
    pairs: list[dict[str, Any]] = []
    for story_dir in sorted(p for p in run_dir.iterdir() if p.is_dir() and p.name.count("-") >= 4):
        # Prefer explicit polished files written by benchmark
        by_ch: dict[int, dict[str, Path]] = {}
        for p in story_dir.rglob("*.txt"):
            parts = p.parts
            profile = None
            if "spine" in parts:
                profile = "spine"
            elif "sbp" in parts:
                profile = "sbp"
            else:
                # filename pattern profile_chNNNN
                for prof in ("spine", "sbp"):
                    if prof in p.name:
                        profile = prof
                        break
            if not profile:
                continue
            ch = None
            stem = p.stem.replace("-", "_")
            # ch0001.vi.txt → stem ch0001.vi — strip suffixes after first dot
            stem_base = stem.split(".", 1)[0]
            for token in stem_base.split("_") + [stem_base]:
                if token.isdigit():
                    ch = int(token)
                if token.startswith("ch") and token[2:].isdigit():
                    ch = int(token[2:])
            if ch is None:
                m_ch = re.search(r"ch0*(\d+)", p.name, re.I)
                if m_ch:
                    ch = int(m_ch.group(1))
            if ch is None:
                continue
            by_ch.setdefault(ch, {})[profile] = p
        for ch, m in sorted(by_ch.items()):
            if "spine" in m and "sbp" in m:
                pairs.append({
                    "story_id": story_dir.name,
                    "chapter": ch,
                    "spine_path": str(m["spine"]),
                    "sbp_path": str(m["sbp"]),
                })
    return pairs


def _ollama_deepread(
    *,
    ollama_url: str,
    model: str,
    source_excerpt: str,
    spine_vi: str,
    sbp_vi: str,
) -> dict[str, Any]:
    system = (
        "Bạn là biên tập viên dịch EN→VI tiểu thuyết mạng. "
        "Chấm điểm nghiêm, không thiên vị profile. "
        "Trả JSON thuần: {"
        '"spine":{"naturalness":1-10,"fidelity":1-10,"register":1-10,"notes":"..."},'
        '"sbp":{"naturalness":1-10,"fidelity":1-10,"register":1-10,"notes":"..."},'
        '"winner":"spine|sbp|tie","why":"..."}'
    )
    user = (
        f"SOURCE (excerpt):\n{source_excerpt[:2500]}\n\n"
        f"--- SPINE VI ---\n{spine_vi[:3500]}\n\n"
        f"--- SBP VI ---\n{sbp_vi[:3500]}\n"
    )
    payload = {
        "model": model,
        "stream": False,
        "format": "json",
        "options": {"temperature": 0.2},
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
    }
    r = requests.post(f"{ollama_url.rstrip('/')}/api/chat", json=payload, timeout=300)
    r.raise_for_status()
    raw = r.json().get("message", {}).get("content") or "{}"
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return {"raw": raw, "winner": "tie", "error": "json_parse"}
    if not isinstance(data, dict):
        return {"raw": raw, "winner": "tie", "error": "not_object"}
    ok, reason = validate_judge_payload(data)
    if not ok:
        data = dict(data)
        data["error"] = f"schema:{reason}"
    return data


def validate_judge_payload(judge: Any) -> tuple[bool, str]:
    """Require allowed winner + numeric 1–10 scores for spine/sbp (Codex)."""
    if not isinstance(judge, dict):
        return False, "not_object"
    if judge.get("error"):
        return False, str(judge.get("error") or "error")
    winner = str(judge.get("winner") or "").strip().lower()
    if winner not in ("spine", "sbp", "tie"):
        return False, "bad_winner"
    for prof in ("spine", "sbp"):
        block = judge.get(prof)
        if not isinstance(block, dict):
            return False, f"missing_{prof}"
        for key in ("naturalness", "fidelity", "register"):
            val = block.get(key)
            if isinstance(val, bool) or not isinstance(val, (int, float)):
                return False, f"bad_{prof}_{key}"
            fval = float(val)
            if not math.isfinite(fval) or fval < 1 or fval > 10:
                return False, f"range_{prof}_{key}"
    return True, ""


def cmd_deepread(args: argparse.Namespace) -> int:
    run_dir = Path(args.run_dir)
    pairs = _collect_artifacts(run_dir)
    if not pairs:
        # fallback: parse summary.json scores + sibling polished
        log.warning("No pairs via txt walk; scanning summary json")
        for summary in run_dir.rglob("summary.json"):
            data = json.loads(summary.read_text(encoding="utf-8"))
            story_id = data.get("story_id") or summary.parent.name
            # group by chapter
            by_ch: dict[int, dict[str, Any]] = {}
            for row in data.get("scores") or []:
                ch = int(row["chapter_number"])
                by_ch.setdefault(ch, {})[row["profile"]] = row
            for ch, m in by_ch.items():
                if "spine" in m and "sbp" in m:
                    # polished files next to summary
                    spine_p = summary.parent / "spine" / f"ch{ch:04d}.vi.txt"
                    sbp_p = summary.parent / "sbp" / f"ch{ch:04d}.vi.txt"
                    # also try artifact dirs from row
                    for prof, row in m.items():
                        ap = row.get("artifact_dir") or row.get("out_dir")
                    pairs.append({
                        "story_id": story_id,
                        "chapter": ch,
                        "spine_path": str(spine_p) if spine_p.is_file() else "",
                        "sbp_path": str(sbp_p) if sbp_p.is_file() else "",
                        "spine_score": m["spine"],
                        "sbp_score": m["sbp"],
                    })

    # Enrich from benchmark layout used by run_profile_chapter
    if not any(p.get("spine_path") and Path(p["spine_path"]).is_file() for p in pairs):
        pairs = []
        for story_dir in run_dir.iterdir():
            if not story_dir.is_dir():
                continue
            for prof_dir in ("spine", "sbp"):
                pass
            # files like spine/ch0001.polished.txt written below
            for ch in range(args.from_chapter, args.to_chapter + 1):
                spine_p = story_dir / "spine" / f"ch{ch:04d}.vi.txt"
                sbp_p = story_dir / "sbp" / f"ch{ch:04d}.vi.txt"
                # alternate names from benchmark
                if not spine_p.is_file():
                    alts = list((story_dir / "spine").glob(f"*ch{ch:04d}*")) if (story_dir / "spine").is_dir() else []
                    spine_p = alts[0] if alts else spine_p
                if not sbp_p.is_file():
                    alts = list((story_dir / "sbp").glob(f"*ch{ch:04d}*")) if (story_dir / "sbp").is_dir() else []
                    sbp_p = alts[0] if alts else sbp_p
                if spine_p.is_file() and sbp_p.is_file():
                    pairs.append({
                        "story_id": story_dir.name,
                        "chapter": ch,
                        "spine_path": str(spine_p),
                        "sbp_path": str(sbp_p),
                    })

    judgements = []
    judge_errors = 0
    for pair in pairs:
        sp = Path(pair.get("spine_path") or "")
        bp = Path(pair.get("sbp_path") or "")
        if not (sp.is_file() and bp.is_file()):
            log.warning("skip missing texts %s", pair)
            continue
        spine_vi = sp.read_text(encoding="utf-8")
        sbp_vi = bp.read_text(encoding="utf-8")
        # load source from DB
        from story_db.story_pipeline_db import db

        with db.connect() as conn:
            row = conn.execute(
                "SELECT raw_text_content FROM chapters WHERE story_id=%s AND chapter_number=%s",
                (pair["story_id"], pair["chapter"]),
            ).fetchone()
        raw = (row["raw_text_content"] if isinstance(row, dict) else row[0]) if row else ""
        judge = _ollama_deepread(
            ollama_url=args.ollama_url,
            model=args.judge_model or args.model,
            source_excerpt=raw or "",
            spine_vi=spine_vi,
            sbp_vi=sbp_vi,
        )
        # Strip schema error for re-check of body; any error / failed schema → count
        body = {k: v for k, v in judge.items() if k != "error"}
        ok, _ = validate_judge_payload(body)
        if judge.get("error") or not ok:
            judge_errors += 1
        entry = {**pair, "judge": judge}
        judgements.append(entry)
        log.info(
            "ch%s %s winner=%s",
            pair["chapter"],
            pair["story_id"][:8],
            judge.get("winner"),
        )

    meta_path = run_dir / "meta.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.is_file() else {}
    stories = list(meta.get("stories") or [])
    from_ch = int(meta.get("from_chapter") or args.from_chapter)
    to_ch = int(meta.get("to_chapter") or args.to_chapter)
    if not stories:
        # Fallback only when meta missing stories — still require exact matrix from pairs
        stories = sorted({str(p["story_id"]) for p in pairs if p.get("story_id")})
    expected_pairs = len(stories) * max(0, to_ch - from_ch + 1)
    matrix_ok = _deepread_matrix_complete(
        judgements,
        stories=stories,
        from_chapter=from_ch,
        to_chapter=to_ch,
    )
    complete = (
        matrix_ok
        and judge_errors == 0
        and expected_pairs > 0
        and len(judgements) == expected_pairs
    )
    payload = {
        "judgements": judgements,
        "n": len(judgements),
        "expected_pairs": expected_pairs,
        "judge_errors": judge_errors,
        "matrix_ok": matrix_ok,
        "complete": complete,
    }
    out = run_dir / "deepread.json"
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({
        "wrote": str(out),
        "n": len(judgements),
        "expected": expected_pairs,
        "matrix_ok": matrix_ok,
        "complete": complete,
    }, indent=2))
    if not complete:
        log.error(
            "deepread incomplete: got %s/%s pairs, judge_errors=%s matrix_ok=%s",
            len(judgements),
            expected_pairs,
            judge_errors,
            matrix_ok,
        )
        return 1
    return 0


def _expected_matrix(run_dir: Path) -> dict[str, Any]:
    meta_path = run_dir / "meta.json"
    if not meta_path.is_file():
        return {}
    return json.loads(meta_path.read_text(encoding="utf-8"))


def _exact_story_results_ok(
    run_results: list[dict[str, Any]],
    stories: list[str],
) -> bool:
    """True when results.json has exactly one exit_code==0 row per meta story."""
    if not stories:
        return False
    by_sid: dict[str, list[dict[str, Any]]] = {}
    for r in run_results:
        sid = str(r.get("story_id") or "")
        if not sid:
            return False
        by_sid.setdefault(sid, []).append(r)
    if set(by_sid) != set(stories):
        return False
    for sid in stories:
        rows = by_sid[sid]
        if len(rows) != 1:
            return False
        if "exit_code" not in rows[0]:
            return False
        if int(rows[0]["exit_code"]) != 0:
            return False
    return True


def _deepread_matrix_complete(
    deep_rows: list[dict[str, Any]],
    *,
    stories: list[str],
    from_chapter: int,
    to_chapter: int,
) -> bool:
    """True when every (story, chapter) appears exactly once in deep-read judgments."""
    if not stories or from_chapter <= 0 or to_chapter < from_chapter:
        return False
    expected = {
        (sid, ch)
        for sid in stories
        for ch in range(from_chapter, to_chapter + 1)
    }
    seen: set[tuple[str, int]] = set()
    for row in deep_rows:
        sid = str(row.get("story_id") or "")
        try:
            ch = int(row.get("chapter") or 0)
        except (TypeError, ValueError):
            return False
        key = (sid, ch)
        if key not in expected or key in seen:
            return False
        seen.add(key)
    return seen == expected


def _offline_matrix_complete(
    offline_rows: list[dict[str, Any]],
    *,
    stories: list[str],
    from_chapter: int,
    to_chapter: int,
    profiles: tuple[str, ...] = ("spine", "sbp"),
) -> bool:
    """True when every (story, chapter, profile) appears exactly once."""
    if not stories or from_chapter <= 0 or to_chapter < from_chapter:
        return False
    expected = {
        (sid, ch, prof)
        for sid in stories
        for ch in range(from_chapter, to_chapter + 1)
        for prof in profiles
    }
    seen: set[tuple[str, int, str]] = set()
    for r in offline_rows:
        sid = str(r.get("story_id") or "")
        try:
            ch = int(r.get("chapter_number") or 0)
        except (TypeError, ValueError):
            return False
        prof = str(r.get("profile") or "")
        key = (sid, ch, prof)
        if key not in expected or key in seen:
            return False
        seen.add(key)
    return seen == expected


def cmd_report(args: argparse.Namespace) -> int:
    run_dir = Path(args.run_dir)
    meta = _expected_matrix(run_dir)
    results_path = run_dir / "results.json"
    run_results = json.loads(results_path.read_text(encoding="utf-8")) if results_path.is_file() else []
    deep_path = run_dir / "deepread.json"
    deep_payload: dict[str, Any] = {}
    deep_rows: list[dict[str, Any]] = []
    if deep_path.is_file():
        deep_payload = json.loads(deep_path.read_text(encoding="utf-8"))
        if isinstance(deep_payload, list):
            # legacy flat list
            deep_rows = deep_payload
            deep_payload = {"judgements": deep_rows, "n": len(deep_rows)}
        else:
            deep_rows = list(deep_payload.get("judgements") or [])

    offline_rows: list[dict[str, Any]] = []
    for summary in run_dir.rglob("summary.json"):
        data = json.loads(summary.read_text(encoding="utf-8"))
        for row in data.get("scores") or []:
            offline_rows.append({
                "story_id": data.get("story_id") or summary.parent.name,
                **{k: row.get(k) for k in (
                    "chapter_number", "profile", "success", "blocking_count",
                    "rough_may", "relation_rough_hits", "soft_voice_hits",
                    "elapsed_s", "polished_len",
                )},
            })

    wins = {"spine": 0, "sbp": 0, "tie": 0}
    nat = {"spine": [], "sbp": []}
    parse_errors = 0
    for row in deep_rows:
        j = row.get("judge") or {}
        body = {k: v for k, v in j.items() if k != "error"}
        ok, _ = validate_judge_payload(body)
        if j.get("error") or not ok:
            parse_errors += 1
            continue
        w = str(j.get("winner") or "tie").lower()
        if w not in wins:
            w = "tie"
        wins[w] += 1
        for prof in ("spine", "sbp"):
            sc = (j.get(prof) or {}).get("naturalness")
            if isinstance(sc, (int, float)) and not isinstance(sc, bool):
                nat[prof].append(float(sc))

    def _avg(xs: list[float]) -> float | None:
        return round(sum(xs) / len(xs), 2) if xs else None

    by_prof: dict[str, list[dict[str, Any]]] = {"spine": [], "sbp": []}
    for r in offline_rows:
        prof = r.get("profile")
        if prof in by_prof:
            by_prof[prof].append(r)

    def _off(prof: str) -> dict[str, Any]:
        rows = by_prof[prof]
        if not rows:
            return {}
        return {
            "n": len(rows),
            "success_n": sum(1 for r in rows if r.get("success")),
            "blocking_sum": sum(int(r.get("blocking_count") or 0) for r in rows),
            "avg_elapsed_s": round(sum(float(r.get("elapsed_s") or 0) for r in rows) / len(rows), 1),
            "relation_rough_sum": sum(int(r.get("relation_rough_hits") or 0) for r in rows),
        }

    stories = meta.get("stories") or []
    from_ch = int(meta.get("from_chapter") or 0)
    to_ch = int(meta.get("to_chapter") or 0)
    expected_pairs = (
        len(stories) * max(0, to_ch - from_ch + 1) if stories and from_ch and to_ch else 0
    )
    # Codex: exact story set in results.json (not “any subset of successes”)
    stories_ok = _exact_story_results_ok(run_results, list(stories))
    off_spine, off_sbp = _off("spine"), _off("sbp")
    offline_balanced = (
        bool(off_spine.get("n"))
        and off_spine.get("n") == off_sbp.get("n")
        and (not expected_pairs or off_spine.get("n") == expected_pairs)
    )
    # Codex: require every offline row successful and no blockers for promotion
    offline_clean = (
        offline_balanced
        and int(off_spine.get("success_n") or 0) == int(off_spine.get("n") or -1)
        and int(off_sbp.get("success_n") or 0) == int(off_sbp.get("n") or -1)
        and int(off_spine.get("blocking_sum") or 0) == 0
        and int(off_sbp.get("blocking_sum") or 0) == 0
    )
    # Exact (story, chapter, profile) matrix — no duplicates / missing cells
    matrix_ok = _offline_matrix_complete(
        offline_rows,
        stories=stories,
        from_chapter=from_ch,
        to_chapter=to_ch,
        profiles=("spine", "sbp"),
    )
    deepread_ok = (
        parse_errors == 0
        and _deepread_matrix_complete(
            deep_rows,
            stories=list(stories),
            from_chapter=from_ch,
            to_chapter=to_ch,
        )
    )
    complete = bool(
        stories_ok
        and offline_clean
        and matrix_ok
        and deepread_ok
        and (deep_payload.get("complete") is not False)
    )

    if not complete:
        verdict = "insufficient_data"
    elif wins["sbp"] > wins["spine"]:
        verdict = "sbp_better"
    elif wins["spine"] > wins["sbp"]:
        verdict = "spine_better"
    else:
        verdict = "tie"

    report = {
        "run_dir": str(run_dir),
        "completeness": {
            "complete": complete,
            "stories_ok": stories_ok,
            "offline_balanced": offline_balanced,
            "offline_clean": offline_clean,
            "matrix_ok": matrix_ok,
            "deepread_ok": deepread_ok,
            "expected_pairs": expected_pairs,
            "deepread_n": len(deep_rows),
            "judge_parse_errors": parse_errors,
            "run_results": run_results,
        },
        "offline": {"spine": off_spine, "sbp": off_sbp},
        "deepread": {
            "wins": wins,
            "avg_naturalness": {"spine": _avg(nat["spine"]), "sbp": _avg(nat["sbp"])},
            "naturalness_delta": (
                None
                if _avg(nat["spine"]) is None or _avg(nat["sbp"]) is None
                else round(_avg(nat["sbp"]) - _avg(nat["spine"]), 2)  # type: ignore[operator]
            ),
        },
        "verdict": verdict,
        "honesty": (
            "Deep-read is LLM-judge on excerpts — directional, not DocLN human gold. "
            "Offline blocking/relation are deterministic. "
            "Promotion requires exact story results, exact offline+deepread matrices, "
            "success_n==n, zero blockers, and zero judge parse errors."
        ),
    }
    out = run_dir / "AB_REPORT.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    md = run_dir / "AB_REPORT.md"
    md.write_text(
        "# SBP vs Spine A/B Report\n\n"
        f"- Run: `{run_dir}`\n"
        f"- Complete: `{complete}`\n"
        f"- Offline spine: `{report['offline']['spine']}`\n"
        f"- Offline sbp: `{report['offline']['sbp']}`\n"
        f"- Deep-read wins: `{wins}`\n"
        f"- Avg naturalness spine→sbp: "
        f"{report['deepread']['avg_naturalness']['spine']} → "
        f"{report['deepread']['avg_naturalness']['sbp']} "
        f"(Δ {report['deepread']['naturalness_delta']})\n"
        f"- Verdict: **{report['verdict']}**\n\n"
        f"{report['honesty']}\n",
        encoding="utf-8",
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    print(f"\n[wrote] {out}\n[wrote] {md}")
    return 0 if complete else 1


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_run = sub.add_parser("run", help="Run spine,sbp benchmarks for stories")
    p_run.add_argument("--stories", default=DEFAULT_STORIES)
    p_run.add_argument("--from-chapter", type=int, default=1)
    p_run.add_argument("--to-chapter", type=int, default=3)
    p_run.add_argument("--model", default="qwen3:14b")
    p_run.add_argument("--ollama-url", default="http://127.0.0.1:11434")
    p_run.add_argument("--genre", default="")
    p_run.add_argument("--output-dir", default="")
    p_run.add_argument("--continue-on-error", action="store_true")
    p_run.set_defaults(func=cmd_run)

    p_dr = sub.add_parser("deepread", help="LLM deep-read pairwise on artifacts")
    p_dr.add_argument("--run-dir", required=True)
    p_dr.add_argument("--from-chapter", type=int, default=1)
    p_dr.add_argument("--to-chapter", type=int, default=3)
    p_dr.add_argument("--model", default="qwen3:14b")
    p_dr.add_argument("--judge-model", default="")
    p_dr.add_argument("--ollama-url", default="http://127.0.0.1:11434")
    p_dr.set_defaults(func=cmd_deepread)

    p_rep = sub.add_parser("report", help="Aggregate offline + deepread report")
    p_rep.add_argument("--run-dir", required=True)
    p_rep.set_defaults(func=cmd_report)

    args = parser.parse_args()
    raise SystemExit(args.func(args))


if __name__ == "__main__":
    main()
