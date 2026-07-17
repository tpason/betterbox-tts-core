#!/usr/bin/env python3
"""DocLN curriculum — OPTIONAL reference plugin for Regressor when a DocLN mirror exists.

Prefer the generic ratchet for all stories:
  scripts/story_pipeline/quality_ratchet.py
  bash scripts/run_quality_ratchet.sh <story_id> N

DocLN is one example of an external reference. Most stories have none —
quality still improves via measure → catchup learnings → mop → backfill early chapters.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = Path(__file__).resolve().parent
for path in (ROOT, SCRIPT_DIR, ROOT / "story_db"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from compare_docln_regressor_style import (  # noqa: E402
    REGRESSOR_STORY_ID,
    chapter_metrics,
    fetch_docln_chapter,
    load_bb_chapter,
    load_docln_chapter_url_map,
    pairwise_judge_chapter,
)
from soft_voice import (  # noqa: E402
    apply_post_polish_deterministic_fixes,
    load_soft_voice_pack,
    soft_voice_quality_issues,
)

SURFACES_PATH = ROOT / "story_data" / "seed_glossaries" / "soft_voice_surfaces.json"
CALQUE_PATH = ROOT / "story_data" / "seed_glossaries" / "en_vi_calque_corpus.json"
LOG_PATH = Path(os.environ.get("LOG_DIR", "/tmp/betterbox-regressor")) / "docln_curriculum.jsonl"
_KC_GENRES = ["korean_cultivation", "korean_cultivation_regressor"]

_EXTRACT_PROMPT = """\
/no_think
Bạn so sánh 2 đoạn VI cùng cảnh (BetterBox vs DocLN reference).
Trích tối đa {max_n} cặp surface ngắn để mop deterministic sau này.

Quy tắc:
- "from" = cụm BB cứng/calque (3–40 ký tự, đủ để regex exact)
- "to" = cụm DocLN (hoặc tương đương) tự nhiên hơn
- KHÔNG copy cả đoạn DocLN; chỉ cụm lặp lại được
- Bỏ qua tên riêng / thuật ngữ tu luyện đúng
- Nếu BB đã tốt hơn → pairs rỗng

Trả DUY NHẤT JSON:
{{"pairs":[{{"from":"...","to":"...","note":"≤12 từ"}}],"bb_ok":true|false,"summary":"≤20 từ"}}

BB:
{bb}

DOCLN:
{docln}
"""


def _excerpt(text: str, *, rel: float, width: int = 700) -> str:
    text = (text or "").strip()
    if len(text) <= width:
        return text
    start = int(max(0.0, min(0.95, rel)) * max(len(text) - width, 0))
    chunk = text[start : start + width]
    cut = chunk.find("\n\n")
    if 40 < cut < width - 40:
        chunk = chunk[cut + 2 :]
    return chunk.strip()


def _ollama_extract(
    bb: str,
    docln: str,
    *,
    model: str,
    ollama_url: str,
    timeout: int,
    max_n: int,
) -> dict[str, Any]:
    import requests
    from ollama_context import with_think

    prompt = _EXTRACT_PROMPT.format(max_n=max_n, bb=bb[:900], docln=docln[:900])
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
        resp = requests.post(
            f"{ollama_url.rstrip('/')}/api/chat", json=payload, timeout=timeout
        )
        resp.raise_for_status()
        content = ((resp.json().get("message") or {}).get("content") or "").strip()
    except Exception as exc:  # noqa: BLE001
        return {"pairs": [], "error": f"{type(exc).__name__}:{exc}"[:120]}
    content = re.sub(r"<think>.*?</think>\s*", "", content, flags=re.DOTALL | re.I)
    m = re.search(r"\{.*\}", content, flags=re.DOTALL)
    if not m:
        return {"pairs": [], "error": "parse_fail", "raw": content[:160]}
    try:
        data = json.loads(m.group(0))
    except json.JSONDecodeError:
        return {"pairs": [], "error": "json_fail", "raw": content[:160]}
    pairs = []
    for p in data.get("pairs") or []:
        frm = str(p.get("from") or "").strip()
        to = str(p.get("to") or "").strip()
        if not frm or not to or frm == to:
            continue
        if len(frm) < 3 or len(frm) > 48 or len(to) > 60:
            continue
        # Refuse huge DocLN dumps
        if len(to) > len(frm) * 4:
            continue
        pairs.append(
            {
                "from": frm,
                "to": to,
                "note": str(p.get("note") or "")[:80],
            }
        )
    return {
        "pairs": pairs[:max_n],
        "bb_ok": bool(data.get("bb_ok")),
        "summary": str(data.get("summary") or "")[:120],
    }


def _append_surfaces(pairs: list[dict[str, str]], *, write: bool) -> int:
    if not pairs:
        return 0
    pack = json.loads(SURFACES_PATH.read_text(encoding="utf-8"))
    items = pack.setdefault("surface_fixes", [])
    existing = {
        str(it.get("from") or "").casefold()
        for it in items
        if isinstance(it, dict)
    }
    added = 0
    for p in pairs:
        key = p["from"].casefold()
        if key in existing:
            continue
        items.append(
            {
                "from": p["from"],
                "to": p["to"],
                "genres": list(_KC_GENRES),
                "source": "docln_curriculum",
                "note": p.get("note") or "",
            }
        )
        existing.add(key)
        added += 1
    if added and write:
        pack["version"] = int(pack.get("version") or 0) + 1
        SURFACES_PATH.write_text(
            json.dumps(pack, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        load_soft_voice_pack.cache_clear()
    return added


def _append_calque_corpus(pairs: list[dict[str, str]], *, write: bool) -> int:
    if not pairs or not CALQUE_PATH.exists():
        return 0
    data = json.loads(CALQUE_PATH.read_text(encoding="utf-8"))
    patterns = data.setdefault("patterns", [])
    existing = {
        str(p.get("bad_vi") or "").casefold()
        for p in patterns
        if isinstance(p, dict)
    }
    added = 0
    for p in pairs:
        if p["from"].casefold() in existing:
            continue
        patterns.append(
            {
                "id": re.sub(r"[^a-z0-9]+", "_", p["from"].casefold())[:40].strip("_"),
                "en": "",
                "bad_vi": p["from"],
                "good_vi": p["to"],
                "context": p.get("note") or "docln_curriculum",
            }
        )
        existing.add(p["from"].casefold())
        added += 1
    if added and write:
        data["updated_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        CALQUE_PATH.write_text(
            json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    return added


def _apply_mop_to_db(story_id: str, chapter: int, genre: str) -> dict[str, Any]:
    from chapter_save_guard import SaveGateError, commit_guarded_chapter_outputs
    from check_translation_quality import dedupe_polished_repeats
    from polish_chapter_texts_ollama import clean_for_audiobook_tts
    from soft_voice import apply_monologue_quote_fixes
    from story_db.story_pipeline_db import repository as repo
    from story_db.story_pipeline_db.db import connect

    with connect() as c:
        row = c.execute(
            "SELECT id, polished_text_content, raw_text_content FROM chapters "
            "WHERE story_id=%s::uuid AND chapter_number=%s",
            (story_id, chapter),
        ).fetchone()
    if not row or not (row["polished_text_content"] or "").strip():
        return {"ok": False, "error": "no_polished"}
    before = row["polished_text_content"]
    text = clean_for_audiobook_tts(before).strip()
    text, corr = apply_post_polish_deterministic_fixes(text, genre=genre)
    text, mono = apply_monologue_quote_fixes(text, genre=genre)
    text, nd = dedupe_polished_repeats(text)
    if text == before:
        return {"ok": True, "changed": False, "corr": corr}
    story = repo.get_story_by_id(story_id) or {}
    slug = str((story.get("metadata") or {}).get("slug") or "")
    import argparse

    gate = argparse.Namespace(
        ollama_url=os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434"),
        llm_judge=os.environ.get("NOVEL_SAVE_LLM_JUDGE", "warn"),
        pilot_soft_save=True,
        story_memory_dir="",
    )
    try:
        commit_guarded_chapter_outputs(
            str(row["id"]),
            polished_text=text,
            verify_kwargs={
                "source_text": row["raw_text_content"] or "",
                "genre": genre,
                "story_id": story_id,
                "slug": slug,
                "char_map": "",
                "source_language": "en",
                "story_memory_dir": "",
                "args": gate,
                "novel_engine": True,
            },
        )
    except SaveGateError as exc:
        return {"ok": False, "error": "save_blocked", "blocking": list(exc.blocking)}
    after_issues = soft_voice_quality_issues(text, genre=genre)
    return {
        "ok": True,
        "changed": True,
        "corr": corr,
        "mono": mono,
        "dedupe": nd,
        "soft_issues": after_issues[:8],
        "chars": len(text),
    }


def learn_chapter(
    chapter: int,
    *,
    story_id: str,
    genre: str,
    write: bool,
    apply_mop: bool,
    pairwise_quick: bool,
    model: str,
    ollama_url: str,
    timeout: int,
    refresh_docln: bool,
    max_pairs: int,
) -> dict[str, Any]:
    url_map = load_docln_chapter_url_map(force=refresh_docln)
    bb = load_bb_chapter(story_id, chapter)
    doc = fetch_docln_chapter(chapter, url_map=url_map)
    bb_m = chapter_metrics(bb["polished"], genre=genre, raw=bb["raw"])
    dn_m = chapter_metrics(doc, genre=genre, raw=bb["raw"])

    record: dict[str, Any] = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "chapter": chapter,
        "bb": {
            "chars": bb_m["chars"],
            "stiff": bb_m["stiff_calque_count"],
            "mono": bb_m["monologue_misquote_count"],
            "soft": bb_m["soft_issues"][:12],
        },
        "docln": {
            "chars": dn_m["chars"],
            "stiff": dn_m["stiff_calque_count"],
            "mono": dn_m["monologue_misquote_count"],
        },
        "pairs": [],
        "surfaces_added": 0,
        "calques_added": 0,
    }

    if pairwise_quick:
        os.environ["PAIRWISE_QUICK"] = "1"
        pw = pairwise_judge_chapter(
            bb["polished"],
            doc,
            model=model,
            ollama_url=ollama_url,
            timeout=timeout,
            seed=chapter * 97,
        )
        record["pairwise"] = {
            "bb_wins": pw["bb_wins"],
            "docln_wins": pw["docln_wins"],
            "ties": pw["ties"],
            "reasons": [r.get("reason") for r in (pw.get("rounds") or [])[:3]],
        }

    # Learn from opener + mid if BB still has soft issues or DocLN pairwise win
    need_learn = bool(bb_m["soft_issues"]) or (
        int(record.get("pairwise", {}).get("docln_wins") or 0)
        > int(record.get("pairwise", {}).get("bb_wins") or 0)
    )
    pairs: list[dict[str, str]] = []
    if need_learn:
        for rel in (0.02, 0.4):
            extracted = _ollama_extract(
                _excerpt(bb["polished"], rel=rel),
                _excerpt(doc, rel=rel),
                model=model,
                ollama_url=ollama_url,
                timeout=timeout,
                max_n=max_pairs,
            )
            for p in extracted.get("pairs") or []:
                pairs.append(p)
            if extracted.get("summary"):
                record.setdefault("extract_notes", []).append(extracted["summary"])
            if extracted.get("error"):
                record.setdefault("extract_errors", []).append(extracted["error"])

    # Dedupe pairs
    seen: set[str] = set()
    uniq: list[dict[str, str]] = []
    for p in pairs:
        k = p["from"].casefold()
        if k in seen:
            continue
        seen.add(k)
        uniq.append(p)
    record["pairs"] = uniq[:max_pairs]
    record["surfaces_added"] = _append_surfaces(uniq, write=write)
    record["calques_added"] = _append_calque_corpus(uniq, write=write)

    if apply_mop:
        record["mop"] = _apply_mop_to_db(story_id, chapter, genre)

    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    with LOG_PATH.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")

    status = "LEARN"
    if not uniq and not bb_m["soft_issues"]:
        status = "OK"
    print(
        f"[ch{chapter}] {status} stiff={bb_m['stiff_calque_count']} "
        f"pairs={len(uniq)} surfaces+={record['surfaces_added']} "
        f"calques+={record['calques_added']} "
        f"mop={record.get('mop', {}).get('ok', '-')}",
        flush=True,
    )
    return record


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--story-id", default=REGRESSOR_STORY_ID)
    p.add_argument("--chapter", type=int, default=0)
    p.add_argument("--from-chapter", type=int, default=0)
    p.add_argument("--to-chapter", type=int, default=0)
    p.add_argument("--genre", default="korean_cultivation")
    p.add_argument("--write", action="store_true", help="Persist surfaces + calque corpus")
    p.add_argument("--apply-mop", action="store_true", help="Mop+save polished after learn")
    p.add_argument("--pairwise-quick", action="store_true", help="1-anchor pairwise judge")
    p.add_argument("--refresh-docln", action="store_true")
    p.add_argument("--max-pairs", type=int, default=6)
    p.add_argument(
        "--model",
        default=os.environ.get("SOFT_EDIT_MODEL")
        or os.environ.get("POLISH_VI_MODEL")
        or "qwen3:14b",
    )
    p.add_argument("--ollama-url", default=os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434"))
    p.add_argument("--timeout", type=int, default=180)
    args = p.parse_args(argv)

    chapters: list[int] = []
    if args.chapter:
        chapters = [args.chapter]
    elif args.from_chapter and args.to_chapter:
        chapters = list(range(args.from_chapter, args.to_chapter + 1))
    else:
        p.error("Need --chapter N or --from-chapter/--to-chapter")

    # Curriculum must not fight an active full novel translate on same GPU hard —
    # caller should pause or run after chapter save.
    results = []
    for ch in chapters:
        try:
            results.append(
                learn_chapter(
                    ch,
                    story_id=args.story_id,
                    genre=args.genre,
                    write=bool(args.write),
                    apply_mop=bool(args.apply_mop),
                    pairwise_quick=bool(args.pairwise_quick),
                    model=args.model,
                    ollama_url=args.ollama_url,
                    timeout=args.timeout,
                    refresh_docln=bool(args.refresh_docln),
                    max_pairs=args.max_pairs,
                )
            )
        except Exception as exc:  # noqa: BLE001
            print(f"[ch{ch}] ERROR {type(exc).__name__}: {exc}", flush=True)
            results.append({"chapter": ch, "error": str(exc)})

    n_ok = sum(1 for r in results if not r.get("error"))
    print(f"[DONE] {n_ok}/{len(chapters)} chapters → {LOG_PATH}", flush=True)
    return 0 if n_ok == len(chapters) else 1


if __name__ == "__main__":
    raise SystemExit(main())
