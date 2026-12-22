#!/usr/bin/env python3
"""Translate/polish non-Vietnamese story metadata via Ollama (qwen3:14b).

Targets (same spirit as chapter body pipeline — LLM VI, keep source):
  - stories.display_title  ← from title / original_title  (title columns kept)
  - chapters.title         ← VI; originals in stories.metadata.chapter_titles_source
  - stories.description    ← VI; original in stories.metadata.description_source

Usage:
  # Dry-run one story
  viterbox/venv/bin/python scripts/story_pipeline/translate_story_metadata_ollama.py \\
    --story-id a83931af-5b51-42bb-a2d0-08d64898898c --dry-run

  # Write title + chapters + description
  viterbox/venv/bin/python scripts/story_pipeline/translate_story_metadata_ollama.py \\
    --story-id 0f3e3695-cb82-4e51-bc60-9d766c206f4e --write

  # Fleet sample of EN stories missing display_title
  viterbox/venv/bin/python scripts/story_pipeline/translate_story_metadata_ollama.py \\
    --require-lang en --limit 20 --fields title,description --write
"""
from __future__ import annotations

import argparse
import json
import os
import re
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

DEFAULT_OLLAMA = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434")
DEFAULT_MODEL = os.environ.get("OLLAMA_MODEL", "qwen3:14b")

_VI_CHARS = re.compile(
    r"[àáạảãâầấậẩẫăằắặẳẵèéẹẻẽêềếệểễìíịỉĩòóọỏõôồốộổỗơờớợởỡùúụủũưừứựửữỳýỵỷỹđ]",
    re.I,
)
_CJK = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")
_CHAPTER_NUM_EN = re.compile(
    r"(?i)^\s*(?:chapter|ch\.?|ep\.?|episode)\s*[-:]?\s*(\d+)\s*(?:[-:–—]\s*)?(.*)$"
)


def looks_vietnamese(text: str, *, min_hits: int = 2) -> bool:
    """Heuristic: enough Vietnamese diacritics → treat as already VI."""
    t = (text or "").strip()
    if not t:
        return False
    # Explicit Chương / Tập often means localized chapter titles
    if re.search(r"(?i)\b(chương|tập|phần)\b", t) and _VI_CHARS.search(t):
        return True
    return len(_VI_CHARS.findall(t)) >= min_hits


def needs_localization(text: str, *, language: str = "") -> bool:
    """True when text should be sent to the LLM for VI."""
    t = (text or "").strip()
    if not t:
        return False
    lang = (language or "").strip().lower()
    if lang in {"vi", "vn", "vietnamese"} and looks_vietnamese(t, min_hits=1):
        return False
    if looks_vietnamese(t):
        return False
    # RR genre-tag noise descriptions still need rewrite even if short Latin
    if _CJK.search(t):
        return True
    # Pure "Chapter N" / English titles
    if _CHAPTER_NUM_EN.match(t):
        return True
    # Latin / ASCII-heavy
    letters = sum(1 for ch in t if ch.isalpha())
    if letters == 0:
        return False
    return True


def clean_one_line(value: str, *, max_len: int = 200) -> str:
    cleaned = re.sub(r"\s+", " ", value or "").strip().strip("\"'`“”‘’")
    cleaned = re.sub(r"\s+([,.:;!?])", r"\1", cleaned)
    return cleaned[:max_len]


def clean_description(value: str, *, max_len: int = 2000) -> str:
    text = (value or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    text = re.sub(r"\n{3,}", "\n\n", text)
    # Drop leftover English RR tag salad lines if model echoed them
    lines = []
    for line in text.split("\n"):
        s = line.strip()
        if not s:
            lines.append("")
            continue
        if re.fullmatch(
            r"(?i)(original|ongoing|stub|completed|hiatus|dropped|"
            r"litrpg|progression|action|adventure|fantasy|cultivation|"
            r"male lead|female lead|portal fantasy|isekai|comedy|"
            r"romance|wuxia|xianxia)(\s+[A-Za-z/]+)*",
            s,
        ):
            continue
        lines.append(s)
    text = "\n".join(lines).strip()
    return text[:max_len]


def strip_json_response(value: str) -> str:
    cleaned = (value or "").strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    object_start = cleaned.find("{")
    object_end = cleaned.rfind("}")
    if object_start >= 0 and object_end > object_start:
        return cleaned[object_start : object_end + 1]
    return cleaned


def call_ollama_json(
    *,
    ollama_url: str,
    model: str,
    prompt: str,
    timeout: int,
    num_ctx: int = 8192,
    temperature: float = 0.2,
) -> dict[str, Any]:
    payload = {
        "model": model,
        "prompt": prompt,
        "stream": False,
        "format": "json",
        "options": {"temperature": temperature, "num_ctx": num_ctx},
    }
    r = requests.post(
        f"{ollama_url.rstrip('/')}/api/generate",
        json=payload,
        timeout=timeout,
    )
    r.raise_for_status()
    raw = str(r.json().get("response") or "")
    try:
        parsed = json.loads(strip_json_response(raw))
    except json.JSONDecodeError:
        # Retry without format=json
        payload.pop("format", None)
        r2 = requests.post(
            f"{ollama_url.rstrip('/')}/api/generate",
            json={
                **payload,
                "prompt": prompt
                + "\n\nTrả về ĐÚNG một JSON object hợp lệ, không markdown.",
            },
            timeout=timeout,
        )
        r2.raise_for_status()
        parsed = json.loads(strip_json_response(str(r2.json().get("response") or "")))
    if not isinstance(parsed, dict):
        raise ValueError(f"expected JSON object, got {type(parsed)}")
    return parsed


def translate_story_title(
    source_title: str,
    *,
    ollama_url: str,
    model: str,
    timeout: int,
) -> str:
    prompt = f"""Bạn là biên tập viên tên truyện tiếng Việt cho web đọc truyện.

Dịch/chỉnh tên sau thành tiếng Việt tự nhiên, giữ nghĩa, không bịa thể loại.
Bỏ tag marketing kiểu [OP MC], Book 1 Complete, LitRPG trong ngoặc nếu làm rối tên.
Chỉ trả JSON: {{"display_title":"..."}}

Tên nguồn: {source_title}
"""
    data = call_ollama_json(
        ollama_url=ollama_url,
        model=model,
        prompt=prompt,
        timeout=timeout,
        num_ctx=4096,
        temperature=0.15,
    )
    return clean_one_line(
        str(data.get("display_title") or data.get("title") or ""), max_len=180
    )


def translate_description(
    source_desc: str,
    *,
    story_title_vi: str,
    ollama_url: str,
    model: str,
    timeout: int,
) -> str:
    prompt = f"""Bạn là biên tập viết blurb tiếng Việt cho trang đọc truyện.

Dịch/viết lại mô tả sau thành tiếng Việt tự nhiên (1–3 đoạn ngắn).
Yêu cầu:
- Giữ spoiler nhẹ như bản gốc; không bịa plot mới.
- Bỏ chuỗi tag tiếng Anh kiểu "Original ONGOING LitRPG Portal Fantasy…".
- Không markdown, không tiêu đề phụ.
- Trả JSON: {{"description":"..."}}

Tên truyện (VI): {story_title_vi or "(chưa có)"}
Mô tả nguồn:
{source_desc[:2500]}
"""
    data = call_ollama_json(
        ollama_url=ollama_url,
        model=model,
        prompt=prompt,
        timeout=timeout,
        num_ctx=8192,
        temperature=0.25,
    )
    return clean_description(str(data.get("description") or ""))


def translate_chapter_titles_batch(
    items: list[dict[str, Any]],
    *,
    story_title_vi: str,
    ollama_url: str,
    model: str,
    timeout: int,
) -> dict[str, str]:
    """items: [{id, chapter_number, title}] → {id: title_vi}."""
    if not items:
        return {}
    payload_items = [
        {
            "id": str(it["id"]),
            "n": int(it["chapter_number"]),
            "title": str(it.get("title") or ""),
        }
        for it in items
    ]
    expected = {str(it["id"]) for it in payload_items}
    prompt = f"""Bạn dịch tiêu đề chương sang tiếng Việt cho web đọc truyện.

Story: {story_title_vi or "(không rõ)"}
Quy tắc:
- Giữ số chương; ưu tiên dạng "Chương N: …" nếu nguồn có phụ đề, hoặc "Chương N" nếu chỉ có Chapter N.
- Không bỏ id nào; không thêm id.
- Trả JSON: {{"items":[{{"id":"...","title":"..."}}]}}

Input:
{json.dumps(payload_items, ensure_ascii=False)}
"""
    data = call_ollama_json(
        ollama_url=ollama_url,
        model=model,
        prompt=prompt,
        timeout=timeout,
        num_ctx=8192,
        temperature=0.15,
    )
    raw_items = data.get("items") or data.get("chapters") or []
    out: dict[str, str] = {}
    if isinstance(raw_items, list):
        for row in raw_items:
            if not isinstance(row, dict):
                continue
            cid = str(row.get("id") or "").strip()
            title = clean_one_line(str(row.get("title") or ""), max_len=200)
            if cid in expected and title:
                out[cid] = title
    missing = expected - set(out)
    if missing:
        raise ValueError(f"missing chapter ids in LLM response: {sorted(missing)[:8]}")
    return out


def chunked(items: list[Any], size: int) -> list[list[Any]]:
    n = max(1, size)
    return [items[i : i + n] for i in range(0, len(items), n)]


def list_stories(args: argparse.Namespace) -> list[dict[str, Any]]:
    from story_db.story_pipeline_db.db import connect

    where = ["s.is_active = TRUE"]
    params: list[Any] = []
    if args.story_id:
        where.append("s.id = %s::uuid")
        params.append(args.story_id)
    if args.story_title:
        where.append(
            "(s.title ILIKE %s OR s.display_title ILIKE %s OR s.original_title ILIKE %s)"
        )
        needle = f"%{args.story_title}%"
        params.extend([needle, needle, needle])
    if args.require_lang:
        langs = [x.strip().lower() for x in args.require_lang.split(",") if x.strip()]
        if langs:
            where.append("lower(coalesce(s.language,'')) = ANY(%s)")
            params.append(langs)
    elif not args.include_vi:
        where.append(
            "lower(coalesce(s.language,'')) NOT IN ('vi','vn','vietnamese')"
        )
    if args.source_code:
        where.append("src.code = %s")
        params.append(args.source_code)
    # Pending-title filter only for fleet scans (not single-story targeting).
    if (
        "title" in args.fields
        and not args.overwrite
        and not args.story_id
        and not args.story_title
    ):
        where.append("(s.display_title IS NULL OR btrim(s.display_title) = '')")

    limit_sql = ""
    if args.limit > 0:
        limit_sql = "LIMIT %s"
        params.append(args.limit)

    sql = f"""
        SELECT s.id::text AS id, s.title, s.original_title, s.display_title,
               s.description, s.language, s.metadata, src.code AS source_code,
               s.reader_rank
        FROM stories s
        LEFT JOIN sources src ON src.id = s.source_id
        WHERE {' AND '.join(where)}
        ORDER BY s.reader_rank ASC NULLS LAST, s.updated_at DESC
        {limit_sql}
    """
    with connect() as conn:
        return [dict(r) for r in conn.execute(sql, params).fetchall()]


def fetch_chapters(story_id: str) -> list[dict[str, Any]]:
    from story_db.story_pipeline_db.db import connect

    with connect() as conn:
        rows = conn.execute(
            """
            SELECT id::text AS id, chapter_number, title
            FROM chapters
            WHERE story_id = %s::uuid
            ORDER BY chapter_number
            """,
            (story_id,),
        ).fetchall()
        return [dict(r) for r in rows]


def persist_story_title(story_id: str, display_title: str, model: str) -> None:
    from story_db.story_pipeline_db import repository as repo

    repo.update_story_display_title(story_id, display_title, model=model)


def persist_description(
    story_id: str,
    description: str,
    *,
    model: str,
    source_description: str,
) -> None:
    from story_db.story_pipeline_db.db import connect

    meta: dict[str, Any] = {
        "description_localized_at": datetime.now(timezone.utc).isoformat(),
        "description_localized_model": model,
    }
    with connect() as conn:
        row = conn.execute(
            "SELECT metadata FROM stories WHERE id=%s::uuid",
            (story_id,),
        ).fetchone()
        existing = dict(row["metadata"] or {}) if row else {}
        if not existing.get("description_source") and source_description.strip():
            meta["description_source"] = source_description.strip()[:4000]
        conn.execute(
            """
            UPDATE stories
            SET description = %s,
                metadata = coalesce(metadata, '{}'::jsonb) || %s::jsonb,
                updated_at = now()
            WHERE id = %s::uuid
            """,
            (description, json.dumps(meta, ensure_ascii=False), story_id),
        )
        conn.commit()


def persist_chapter_titles(
    story_id: str,
    updates: list[tuple[str, str, int, str]],
) -> None:
    """updates: (chapter_id, title_vi, chapter_number, title_source)."""
    from story_db.story_pipeline_db import repository as repo
    from story_db.story_pipeline_db.db import connect

    source_map: dict[str, str] = {}
    with connect() as conn:
        row = conn.execute(
            "SELECT metadata FROM stories WHERE id=%s::uuid", (story_id,)
        ).fetchone()
        existing = dict(row["metadata"] or {}) if row else {}
        prev = existing.get("chapter_titles_source") or {}
        if isinstance(prev, dict):
            source_map = {str(k): str(v) for k, v in prev.items()}

    for chapter_id, title_vi, n, title_src in updates:
        key = str(n)
        if key not in source_map and title_src.strip():
            source_map[key] = title_src.strip()[:300]
        repo.update_chapter_title(chapter_id, title_vi)

    repo.update_story_metadata(
        story_id,
        {
            "chapter_titles_source": source_map,
            "chapter_titles_localized_at": datetime.now(timezone.utc).isoformat(),
        },
    )


def process_story(story: dict[str, Any], args: argparse.Namespace) -> dict[str, Any]:
    sid = str(story["id"])
    lang = str(story.get("language") or "")
    title_src = clean_one_line(
        str(story.get("original_title") or story.get("title") or ""), max_len=220
    )
    display = clean_one_line(str(story.get("display_title") or ""), max_len=180)
    desc_src = (story.get("description") or "").strip()
    summary: dict[str, Any] = {"id": sid, "title": title_src, "changes": []}

    title_vi = display
    if "title" in args.fields:
        need = args.overwrite or not display or needs_localization(
            display or title_src, language=lang
        )
        if need and needs_localization(title_src, language=lang):
            title_vi = translate_story_title(
                title_src,
                ollama_url=args.ollama_url,
                model=args.model,
                timeout=args.timeout,
            )
            if title_vi:
                summary["changes"].append({"field": "display_title", "to": title_vi})
                print(f"[TITLE] {title_src[:60]} → {title_vi}")
                if args.write:
                    persist_story_title(sid, title_vi, args.model)
            else:
                print(f"[TITLE] empty LLM output for {sid}")
        else:
            print(f"[TITLE] skip (already VI or empty): {display or title_src[:50]}")

    if "description" in args.fields and desc_src:
        need = args.overwrite or needs_localization(desc_src, language=lang)
        if need:
            desc_vi = translate_description(
                desc_src,
                story_title_vi=title_vi or display or title_src,
                ollama_url=args.ollama_url,
                model=args.model,
                timeout=args.timeout,
            )
            if len(desc_vi) >= 40:
                summary["changes"].append(
                    {"field": "description", "chars": len(desc_vi)}
                )
                print(f"[DESC] {len(desc_src)}→{len(desc_vi)} chars")
                print(f"       {desc_vi[:120]}…")
                if args.write:
                    persist_description(
                        sid,
                        desc_vi,
                        model=args.model,
                        source_description=desc_src,
                    )
            else:
                print(f"[DESC] too short output ({len(desc_vi)}), skip write")
        else:
            print("[DESC] skip (already VI)")

    if "chapters" in args.fields:
        chapters = fetch_chapters(sid)
        todo = []
        for ch in chapters:
            t = str(ch.get("title") or "")
            if args.overwrite or needs_localization(t, language=lang):
                todo.append(ch)
        print(f"[CHAPTERS] total={len(chapters)} need={len(todo)}")
        for batch in chunked(todo, max(1, args.chapter_batch_size)):
            try:
                mapped = translate_chapter_titles_batch(
                    batch,
                    story_title_vi=title_vi or display or title_src,
                    ollama_url=args.ollama_url,
                    model=args.model,
                    timeout=args.timeout,
                )
            except Exception as exc:
                print(f"[CHAPTERS] batch failed: {exc}")
                continue
            updates: list[tuple[str, str, int, str]] = []
            for ch in batch:
                cid = str(ch["id"])
                new_t = mapped.get(cid, "")
                old_t = str(ch.get("title") or "")
                if not new_t or new_t == old_t:
                    continue
                print(f"  ch{int(ch['chapter_number']):04d}: {old_t[:50]} → {new_t}")
                updates.append(
                    (cid, new_t, int(ch["chapter_number"]), old_t)
                )
            if updates:
                summary["changes"].append(
                    {"field": "chapters", "count": len(updates)}
                )
                if args.write:
                    persist_chapter_titles(sid, updates)
            time.sleep(0.05)
    return summary


def parse_fields(raw: str) -> set[str]:
    allowed = {"title", "chapters", "description"}
    parts = {p.strip().lower() for p in (raw or "").split(",") if p.strip()}
    if not parts or "all" in parts:
        return set(allowed)
    unknown = parts - allowed
    if unknown:
        raise SystemExit(f"unknown --fields: {sorted(unknown)}; use {sorted(allowed)}")
    return parts


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--story-id", default="")
    p.add_argument("--story-title", default="")
    p.add_argument("--source-code", default="")
    p.add_argument(
        "--require-lang",
        default="",
        help="Only stories with this language (e.g. en). Default: all non-VI.",
    )
    p.add_argument(
        "--include-vi",
        action="store_true",
        help="Do not exclude language=vi (still skips text that already looks VI).",
    )
    p.add_argument("--limit", type=int, default=20)
    p.add_argument(
        "--fields",
        default="title,chapters,description",
        help="Comma list: title,chapters,description or all",
    )
    p.add_argument("--chapter-batch-size", type=int, default=40)
    p.add_argument("--ollama-url", default=DEFAULT_OLLAMA)
    p.add_argument("--model", default=DEFAULT_MODEL)
    p.add_argument("--timeout", type=int, default=180)
    p.add_argument("--overwrite", action="store_true")
    p.add_argument(
        "--write",
        action="store_true",
        help="Persist to DB (default is dry-run)",
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="Force dry-run even if --write set",
    )
    args = p.parse_args()
    args.fields = parse_fields(args.fields)
    if args.dry_run:
        args.write = False
    if not args.write:
        print("[MODE] dry-run (pass --write to persist)")

    stories = list_stories(args)
    if not stories:
        print("No stories matched.")
        return 0
    print(f"[START] stories={len(stories)} fields={sorted(args.fields)} model={args.model}")
    results = []
    for story in stories:
        print(
            f"\n=== {story.get('source_code')} lang={story.get('language')} "
            f"rank={story.get('reader_rank')} {(story.get('title') or '')[:50]} ==="
        )
        try:
            results.append(process_story(story, args))
        except Exception as exc:  # noqa: BLE001
            print(f"[ERROR] story={story.get('id')}: {exc}")
            results.append({"id": story.get("id"), "error": str(exc)})
    changed = sum(1 for r in results if r.get("changes"))
    print(f"\n[DONE] stories={len(results)} with_changes={changed} write={args.write}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
