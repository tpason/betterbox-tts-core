#!/usr/bin/env python3
"""Compare BetterBox Regressor polished text vs DocLN AI-dịch (reference only).

DocLN text is fetched to /tmp only — never written to DB/git.

Usage:
  viterbox/venv/bin/python scripts/story_pipeline/compare_docln_regressor_style.py \\
    --from-chapter 1 --to-chapter 5
  viterbox/venv/bin/python scripts/story_pipeline/compare_docln_regressor_style.py \\
    --from-chapter 1 --to-chapter 20 --pairwise --require-win-rate 0.55
"""
from __future__ import annotations

import argparse
import json
import os
import random
import re
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

import requests

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = Path(__file__).resolve().parent
for path in (ROOT, SCRIPT_DIR, ROOT / "story_db"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from soft_voice import (  # noqa: E402
    apply_post_polish_deterministic_fixes,
    detect_monologue_misquotes,
    soft_voice_quality_issues,
)

REGRESSOR_STORY_ID = "1a1af87a-e85e-476f-87b7-1aeac2dadb1d"
DOCLN_STORY_URL = "https://docln.net/ai-dich/23471-hoi-quy-tu-tien-truyen"
_CHUONG_RE = re.compile(r"(?i)chương\s*0*(\d+)")
# DocLN TOC may list glossary/extras as bare "Chương N" before real prose chapters.
_GLOSSARY_TITLE_RE = re.compile(r"(?i)^chương\s*\d+\s*$")


def _is_prose_chapter_entry(title: str, url: str) -> bool:
    """Skip glossary/ARC-only TOC rows that are not story prose."""
    title = (title or "").strip()
    url_l = (url or "").lower()
    if not title and not url:
        return False
    if not (_CHUONG_RE.search(title) or _CHUONG_RE.search(url)):
        return False
    if _GLOSSARY_TITLE_RE.match(title):
        return False
    if "thuật ngữ" in title.lower() or "thuat-ngu" in url_l:
        return False
    if re.search(r"(?i)\bthuật ngữ\b", title):
        return False
    return True

PAIRWISE_PROMPT = """/no_think
Bạn là biên tập LN Việt. Hai bản (A/B) dịch CÙNG một đoạn từ raw EN của truyện hồi quy tu chân.
Chọn bản nghe tự nhiên hơn cho độc giả LN Việt (nhịp, thành ngữ, nội tâm vs thoại, TTS).
KHÔNG ưu tiên bản dài hơn. KHÔNG ưu tiên giữ chức danh văn phòng kiểu nào.
Trả DUY NHẤT JSON: {{"winner":"A"|"B"|"tie","reason":"<≤20 từ>"}}

ĐOẠN A:
{text_a}

ĐOẠN B:
{text_b}
"""


def _cache_dir() -> Path:
    d = Path(tempfile.gettempdir()) / "betterbox_docln_compare"
    d.mkdir(parents=True, exist_ok=True)
    return d


def load_docln_chapter_url_map(
    story_url: str = DOCLN_STORY_URL,
    *,
    force: bool = False,
) -> dict[int, str]:
    """Map BB chapter index → DocLN URL.

    DocLN title numbers skip (e.g. 11→13). Prefer 1-based order among TOC
    entries whose title/URL looks like ``Chương N`` (excludes glossary extras).
    """
    cache = _cache_dir() / "docln_23471_url_map_v2.json"
    if cache.is_file() and not force:
        try:
            data = json.loads(cache.read_text(encoding="utf-8"))
            return {int(k): str(v) for k, v in (data or {}).items()}
        except Exception:
            pass

    from crawl_docln_chapters import parse_catalog

    catalog = parse_catalog(story_url)
    ordered: list[str] = []
    for ch in catalog.get("chapters") or []:
        title = str(ch.get("title") or "")
        url = str(ch.get("url") or "")
        if not url:
            continue
        if not _is_prose_chapter_entry(title, url):
            continue
        # Skip duplicate re-uploads of same path.
        if ordered and ordered[-1] == url:
            continue
        ordered.append(url)
    mapping = {i + 1: url for i, url in enumerate(ordered)}
    cache.write_text(
        json.dumps({str(k): v for k, v in sorted(mapping.items())}, ensure_ascii=False, indent=2) + "\n"
    )
    return mapping


def fetch_docln_chapter(
    chapter_number: int,
    *,
    url_map: dict[int, str] | None = None,
    sleep_s: float = 1.5,
) -> str:
    from crawl_docln_chapters import fetch_chapter_text

    url_map = url_map or load_docln_chapter_url_map()
    url = url_map.get(chapter_number)
    if not url:
        raise KeyError(f"No DocLN URL for chapter {chapter_number}")
    import hashlib

    url_key = hashlib.sha256(url.encode("utf-8")).hexdigest()[:16]
    cache = _cache_dir() / f"docln_url_{url_key}.txt"
    if cache.is_file() and cache.stat().st_size > 80:
        cached = cache.read_text(encoding="utf-8")
        # Invalidate stale glossary pages cached before prose-map fix (2026-07-16).
        if "Các thuật ngữ" not in cached[:1200] and "Tu Tiên (수선" not in cached[:1200]:
            return cached
    if sleep_s > 0:
        time.sleep(sleep_s)
    text = fetch_chapter_text(url)
    cache.write_text(text, encoding="utf-8")
    return text


def load_bb_chapter(story_id: str, chapter_number: int) -> dict[str, str]:
    from story_db.story_pipeline_db import repository as repo

    ch = repo.get_chapter_by_story_number(story_id, chapter_number)
    if not ch:
        raise KeyError(f"BB chapter {chapter_number} missing")
    return {
        "raw": str(ch.get("raw_text_content") or ""),
        "polished": str(ch.get("polished_text_content") or ""),
        "chapter_id": str(ch.get("id") or ""),
    }


def _excerpt(text: str, *, rel: float, width: int = 520) -> str:
    text = (text or "").strip()
    if len(text) <= width:
        return text
    start = int(max(0.0, min(0.95, rel)) * max(len(text) - width, 0))
    chunk = text[start : start + width]
    # Prefer paragraph boundary
    cut = chunk.find("\n\n")
    if 40 < cut < width - 40:
        chunk = chunk[cut + 2 :]
    return chunk.strip()


def chapter_metrics(text: str, *, genre: str, raw: str = "") -> dict[str, Any]:
    mopped, corr = apply_post_polish_deterministic_fixes(text, genre=genre)
    issues = soft_voice_quality_issues(text, genre=genre)
    mop_issues = soft_voice_quality_issues(mopped, genre=genre)
    stiff = [i for i in issues if i.startswith("stiff_calque:")]
    mono = detect_monologue_misquotes(text)
    lr = None
    if raw:
        rb = len(re.sub(r"\s+", "", raw))
        tb = len(re.sub(r"\s+", "", text))
        lr = round(tb / rb, 3) if rb else None
    golden_fail = 0
    try:
        from golden_term_checklist import run_golden_checklist

        findings = run_golden_checklist({"ch": text}, profile="korean_cultivation")
        golden_fail = sum(1 for f in findings if getattr(f, "severity", "") == "blocking")
    except Exception as exc:  # noqa: BLE001
        golden_fail = -1
        corr = {**corr, "golden_error": str(exc)[:80]}
    return {
        "chars": len(text or ""),
        "soft_issues": issues,
        "stiff_calque_count": len(stiff),
        "monologue_misquote_count": len(mono),
        "mop_soft_issues": mop_issues,
        "mop_corr": corr,
        "length_ratio_vs_raw": lr,
        "golden_blocking": golden_fail,
    }


def _ollama_json(prompt: str, *, model: str, ollama_url: str, timeout: int) -> dict[str, Any]:
    from ollama_context import with_think

    payload = with_think(
        {
            "model": model,
            "stream": False,
            "messages": [{"role": "user", "content": prompt}],
            "options": {"temperature": 0.1, "num_ctx": 4096},
        },
        False,
    )
    try:
        resp = requests.post(f"{ollama_url.rstrip('/')}/api/chat", json=payload, timeout=timeout)
        resp.raise_for_status()
        content = ((resp.json().get("message") or {}).get("content") or "").strip()
    except Exception as exc:  # noqa: BLE001
        return {"winner": "tie", "reason": f"ollama_error:{type(exc).__name__}", "raw": str(exc)[:120]}
    content = re.sub(r"<think>.*?</think>\s*", "", content, flags=re.DOTALL | re.IGNORECASE)
    m = re.search(r"\{.*\}", content, flags=re.DOTALL)
    if not m:
        return {"winner": "tie", "reason": "parse_fail", "raw": content[:200]}
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError:
        return {"winner": "tie", "reason": "json_fail", "raw": content[:200]}


def pairwise_judge_chapter(
    bb_text: str,
    docln_text: str,
    *,
    model: str,
    ollama_url: str,
    timeout: int,
    seed: int,
) -> dict[str, Any]:
    """Blind A/B on opener + 2 mid anchors. Returns bb_wins / docln_wins / ties."""
    anchors = [0.02, 0.35, 0.7]
    quick = os.environ.get("PAIRWISE_QUICK", "").strip() in ("1", "true", "yes")
    if quick:
        anchors = [0.02]
    rng = random.Random(seed)
    bb_wins = docln_wins = ties = 0
    rounds: list[dict[str, Any]] = []
    for rel in anchors:
        a_bb = _excerpt(bb_text, rel=rel)
        a_dn = _excerpt(docln_text, rel=rel)
        if len(a_bb) < 40 or len(a_dn) < 40:
            continue
        bb_is_a = rng.random() < 0.5
        text_a = a_bb if bb_is_a else a_dn
        text_b = a_dn if bb_is_a else a_bb
        verdict = _ollama_json(
            PAIRWISE_PROMPT.format(text_a=text_a[:900], text_b=text_b[:900]),
            model=model,
            ollama_url=ollama_url,
            timeout=timeout,
        )
        winner = str(verdict.get("winner") or "tie").strip().upper()
        if winner == "A":
            if bb_is_a:
                bb_wins += 1
                side = "bb"
            else:
                docln_wins += 1
                side = "docln"
        elif winner == "B":
            if bb_is_a:
                docln_wins += 1
                side = "docln"
            else:
                bb_wins += 1
                side = "bb"
        else:
            ties += 1
            side = "tie"
        rounds.append(
            {
                "rel": rel,
                "bb_is_a": bb_is_a,
                "winner_label": winner,
                "prefer": side,
                "reason": str(verdict.get("reason") or "")[:80],
            }
        )
    decided = bb_wins + docln_wins
    return {
        "bb_wins": bb_wins,
        "docln_wins": docln_wins,
        "ties": ties,
        "bb_win_rate": round(bb_wins / decided, 3) if decided else 0.0,
        "rounds": rounds,
    }


def compare_range(
    *,
    story_id: str,
    from_chapter: int,
    to_chapter: int,
    genre: str,
    pairwise: bool,
    model: str,
    ollama_url: str,
    timeout: int,
    refresh_docln: bool,
) -> dict[str, Any]:
    url_map = load_docln_chapter_url_map(force=refresh_docln)
    chapters: list[dict[str, Any]] = []
    bb_chapter_wins = 0
    decided_chapters = 0
    for n in range(from_chapter, to_chapter + 1):
        row: dict[str, Any] = {"chapter": n}
        try:
            bb = load_bb_chapter(story_id, n)
            doc = fetch_docln_chapter(n, url_map=url_map)
        except Exception as exc:  # noqa: BLE001
            row["error"] = f"{type(exc).__name__}: {exc}"
            chapters.append(row)
            continue
        row["bb"] = chapter_metrics(bb["polished"], genre=genre, raw=bb["raw"])
        row["docln"] = chapter_metrics(doc, genre=genre, raw=bb["raw"])
        if pairwise:
            pw = pairwise_judge_chapter(
                bb["polished"],
                doc,
                model=model,
                ollama_url=ollama_url,
                timeout=timeout,
                seed=n * 97 + from_chapter,
            )
            row["pairwise"] = pw
            if pw["bb_wins"] + pw["docln_wins"] > 0:
                decided_chapters += 1
                if pw["bb_wins"] > pw["docln_wins"]:
                    bb_chapter_wins += 1
        chapters.append(row)
        stiff = row.get("bb", {}).get("stiff_calque_count")
        mono = row.get("bb", {}).get("monologue_misquote_count")
        pw_s = ""
        if "pairwise" in row:
            pw = row["pairwise"]
            pw_s = f" pw={pw['bb_wins']}:{pw['docln_wins']}(bb:docln)"
        print(f"[ch{n}] bb_stiff={stiff} bb_mono={mono} docln_stiff={row.get('docln', {}).get('stiff_calque_count')}{pw_s}")

    summary = {
        "story_id": story_id,
        "from_chapter": from_chapter,
        "to_chapter": to_chapter,
        "chapters": chapters,
        "bb_chapter_wins": bb_chapter_wins,
        "decided_chapters": decided_chapters,
        "chapter_win_rate": round(bb_chapter_wins / decided_chapters, 3) if decided_chapters else 0.0,
    }
    return summary


def metrics_gate_ok(summary: dict[str, Any]) -> tuple[bool, list[str]]:
    fails: list[str] = []
    for row in summary.get("chapters") or []:
        n = row.get("chapter")
        if row.get("error"):
            fails.append(f"ch{n}:{row['error']}")
            continue
        bb = row.get("bb") or {}
        if int(bb.get("stiff_calque_count") or 0) > 0:
            fails.append(f"ch{n}:stiff_calque")
        if int(bb.get("monologue_misquote_count") or 0) > 0:
            fails.append(f"ch{n}:monologue_misquote")
        golden = bb.get("golden_blocking")
        if isinstance(golden, int) and golden > 0:
            fails.append(f"ch{n}:golden_blocking:{golden}")
    return (not fails), fails


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--story-id", default=REGRESSOR_STORY_ID)
    parser.add_argument("--from-chapter", type=int, default=1)
    parser.add_argument("--to-chapter", type=int, default=5)
    parser.add_argument("--genre", default="korean_cultivation")
    parser.add_argument("--pairwise", action="store_true", help="Run blind A/B LLM judge.")
    parser.add_argument(
        "--require-win-rate",
        type=float,
        default=0.0,
        help="Fail if chapter win-rate < this (needs --pairwise). 0.55 = beat DocLN bar.",
    )
    parser.add_argument("--require-metrics", action="store_true", help="Fail on BB stiff/monologue/golden.")
    parser.add_argument("--refresh-docln", action="store_true")
    parser.add_argument(
        "--model",
        default=os.environ.get("SOFT_EDIT_MODEL") or os.environ.get("POLISH_VI_MODEL") or "qwen3:14b",
    )
    parser.add_argument("--ollama-url", default=os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434"))
    parser.add_argument("--timeout", type=int, default=180)
    parser.add_argument("--json-out", default="", help="Write summary JSON path (default: /tmp).")
    args = parser.parse_args(argv)

    summary = compare_range(
        story_id=args.story_id,
        from_chapter=args.from_chapter,
        to_chapter=args.to_chapter,
        genre=args.genre,
        pairwise=bool(args.pairwise),
        model=args.model,
        ollama_url=args.ollama_url,
        timeout=args.timeout,
        refresh_docln=bool(args.refresh_docln),
    )
    out_path = Path(args.json_out) if args.json_out else _cache_dir() / f"compare_{args.from_chapter}_{args.to_chapter}.json"
    out_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"[WRITE] {out_path}")

    ok = True
    if args.require_metrics:
        m_ok, fails = metrics_gate_ok(summary)
        if not m_ok:
            ok = False
            print(f"[FAIL] metrics: {fails[:12]}")
        else:
            print("[PASS] metrics")
    if args.pairwise and args.require_win_rate > 0:
        rate = float(summary.get("chapter_win_rate") or 0)
        abs_wins = int(summary.get("bb_chapter_wins") or 0)
        n_ch = args.to_chapter - args.from_chapter + 1
        # Plan: win-rate ≥ 55% OR absolute wins ≥ 11/20 for full window.
        abs_bar = max(1, (n_ch + 1) // 2) if n_ch >= 20 else 0
        if rate + 1e-9 < args.require_win_rate and abs_wins < abs_bar:
            ok = False
            print(
                f"[FAIL] pairwise chapter_win_rate={rate} "
                f"(need ≥{args.require_win_rate} or abs_wins≥{abs_bar}; got abs={abs_wins})"
            )
        else:
            print(f"[PASS] pairwise chapter_win_rate={rate} abs_wins={abs_wins}/{summary.get('decided_chapters')}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
