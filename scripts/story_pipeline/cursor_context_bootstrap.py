#!/usr/bin/env python3
"""Bootstrap story context once (Cursor or Ollama) → persist for headless pipeline.

Cursor has no public API for polish_worker. This script:
  1. export  — pack raw samples + genre rules + current char-map into .agent/cursor-packs/
  2. import  — merge inbox/bootstrap_result.json → DB + story_memory (no Cursor at runtime)
  3. run     — export + optional Ollama fallback + poll inbox
  4. ollama  — generate bootstrap_result.json locally (when Cursor unavailable)

After import, polish_worker reads char_map_content, glossary.json, quality_catchup.json
from disk/DB — quality does not depend on Cursor for every chapter.

Usage:
  cursor_context_bootstrap.py export --story-id <uuid> --from-chapter 1 --to-chapter 20
  # In Cursor Composer: @.agent/cursor-packs/<id>/TASK.md → save JSON to inbox/
  cursor_context_bootstrap.py import --story-id <uuid>
  cursor_context_bootstrap.py run --story-id <uuid> --ollama-fallback
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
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

from genre_prompts import (
    genre_header_line,
    get_polish_genre_addendum,
    get_translate_genre_addendum,
    normalize_char_map_for_genre,
)
from novel_translation.llm_json import extract_json_object
from quality_catchup import load_catchup, save_catchup
from story_db.story_pipeline_db import repository as repo
from story_memory import (
    DEFAULT_MEMORY_ROOT,
    find_story_memory_dir,
    load_seed_glossary,
    load_story_memory,
    merge_priority_seed_glossary,
    persist_story_glossary,
    reconcile_story_glossary_on_disk,
)

PACK_VERSION = 1
PACK_ROOT = ROOT / ".agent" / "cursor-packs"
INBOX_FILENAME = "bootstrap_result.json"
SCHEMA_FILENAME = "bootstrap_schema.json"
RICH_CHAR_MAP_MIN_CHARS = 800

BOOTSTRAP_SYSTEM = """Bạn là biên tập truyện dịch EN→VI (tu tiên Hàn Quốc).
Nhiệm vụ: đọc mẫu chapter raw + quy tắc thể loại, tạo JSON bootstrap cho pipeline Ollama.
Trả về ĐÚNG MỘT object JSON (không markdown), khớp schema trong user message."""

BOOTSTRAP_CATCHUP_SYSTEM = """Bạn là biên tập QA cho pipeline dịch truyện.
Char-map đã có sẵn trong DB — KHÔNG viết lại char_map_content.
Chỉ trả JSON: glossary_additions, catchup (prompt_rules + replacements), story_bible (tuỳ chọn)."""


def char_map_is_rich(content: str, *, min_chars: int = RICH_CHAR_MAP_MIN_CHARS) -> bool:
    text = (content or "").strip()
    return len(text) >= min_chars and "### " in text


def _py() -> str:
    return sys.executable


def _story(story_id: str) -> dict[str, Any]:
    story = repo.get_story_by_id(story_id)
    if not story:
        raise SystemExit(f"story not found: {story_id}")
    return story


def _slug(story: dict[str, Any]) -> str:
    meta = story.get("metadata") or {}
    return str(meta.get("slug") or story.get("source_story_id") or story.get("slug") or "")


def _genre(story: dict[str, Any], override: str = "") -> str:
    if override:
        return override
    meta = story.get("metadata") or {}
    return str(meta.get("genre") or meta.get("prompt_genre") or "korean_cultivation")


def pack_dir(story_id: str, slug: str = "") -> Path:
    name = f"{story_id}-{slug}" if slug else story_id
    return PACK_ROOT / name


def bootstrap_schema() -> dict[str, Any]:
    return {
        "version": PACK_VERSION,
        "char_map_content": "Full char map text (## Thể loại + nhân vật + PRONOUN rules)",
        "glossary_additions": [
            {
                "canonical_vi": "Luyện Khí",
                "source_terms": ["Qi Refining"],
                "wrong_translations": ["Luyện Khí Nhất Tầng"],
                "kind": "realm",
                "priority": True,
            }
        ],
        "catchup": {
            "prompt_rules": ["Rule 1 — office pronoun matrix..."],
            "replacements": {"Thế Giới Võ Thuật": "Võ Lâm"},
        },
        "story_bible": "Optional arc summary, tone, key plot beats (markdown)",
        "style_guide": "Optional dialogue/register notes (markdown)",
        "gold_samples": [
            {
                "chapter_number": 1,
                "raw_excerpt": "EN excerpt...",
                "ideal_vi_excerpt": "VI gold translation...",
                "notes": "why this is good",
            }
        ],
    }


def catchup_only_schema() -> dict[str, Any]:
    base = bootstrap_schema()
    base.pop("char_map_content", None)
    base.pop("gold_samples", None)
    base["_note"] = "char_map_content đã có trong DB — không gửi field này"
    return base


def audit_context_override_risks(story_id: str) -> dict[str, Any]:
    """Report where pipeline can wipe context; helps before bootstrap/prepare."""
    story = _story(story_id)
    meta = story.get("metadata") or {}
    slug = _slug(story)
    cm = str(meta.get("char_map_content") or "")
    mem_dir = find_story_memory_dir(story_id=story_id, slug=slug)
    findings: list[dict[str, str]] = [
        {
            "area": "cursor_bootstrap.import",
            "risk": "char_map shorter than DB",
            "status": "mitigated",
            "detail": "merge-safe append_supplement unless --force-char-map",
        },
        {
            "area": "extract_char_map",
            "risk": "full rebuild drops manual ### blocks",
            "status": "mitigated",
            "detail": "auto append-only when rich map; use --force-rebuild to wipe",
        },
        {
            "area": "regressor.prepare",
            "risk": "NULL translated/polished in pilot range",
            "status": "intentional",
            "detail": "pilot reset; skipped if quality_status=passed unless --force-reset",
        },
        {
            "area": "build_char_map_from_story",
            "risk": "full char_map_content replace",
            "status": "open",
            "detail": "use --append-only; avoid on stories with manual char-map",
        },
        {
            "area": "bootstrap.import",
            "risk": "story_bible.md / style_guide.md replace",
            "status": "mitigated",
            "detail": "append section if file exists",
        },
        {
            "area": "quality_improvement_flow",
            "risk": "char_map voice rules append",
            "status": "safe",
            "detail": "append_char_map_voice_rules only adds sections",
        },
        {
            "area": "repair_context_quality",
            "risk": "normalize pronoun fields in-place",
            "status": "safe",
            "detail": "same structure, genre normalization only",
        },
    ]
    if not char_map_is_rich(cm):
        findings.append({
            "area": "char_map",
            "risk": "thin or missing per-character map",
            "status": "action_needed",
            "detail": f"len={len(cm)} — run bootstrap-auto --refresh-char-map",
        })
    return {
        "story_id": story_id,
        "title": story.get("title"),
        "char_map_len": len(cm),
        "char_map_rich": char_map_is_rich(cm),
        "story_memory_dir": mem_dir or "",
        "findings": findings,
    }


def _chapter_text(chapter: dict[str, Any], source: str) -> str:
    if source == "raw":
        return str(chapter.get("raw_text_content") or "")
    if source == "translated":
        return str(chapter.get("translated_text_content") or "")
    return str(chapter.get("polished_text_content") or "")


def _fetch_chapters(story_id: str, from_ch: int, to_ch: int) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for num in range(from_ch, to_ch + 1):
        ch = repo.get_chapter_by_story_number(story_id, num)
        if ch:
            rows.append(ch)
    return rows


def _write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def cmd_export(args: argparse.Namespace) -> int:
    story = _story(args.story_id)
    slug = _slug(story)
    genre = _genre(story, args.genre or "")
    meta = story.get("metadata") or {}
    out = pack_dir(args.story_id, slug)
    if out.exists() and args.clean:
        shutil.rmtree(out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "inbox").mkdir(exist_ok=True)
    (out / "samples").mkdir(exist_ok=True)
    (out / "context").mkdir(exist_ok=True)

    chapters = _fetch_chapters(args.story_id, args.from_chapter, args.to_chapter)
    sample_sources = [s.strip() for s in (args.text_source or "raw,translated").split(",") if s.strip()]
    exported = 0
    for ch in chapters:
        num = int(ch.get("chapter_number") or 0)
        for src in sample_sources:
            text = _chapter_text(ch, src)
            if not text.strip():
                continue
            cap = args.max_chars_per_chapter
            if cap > 0 and len(text) > cap:
                text = text[:cap] + "\n\n[... truncated for bootstrap pack ...]"
            _write_text(out / "samples" / f"ch{num:04d}_{src}.txt", text)
            exported += 1

    char_map = str(meta.get("char_map_content") or "")
    _write_text(out / "context" / "char_map_current.txt", char_map or "(empty)")

    seed_priority = [i for i in load_seed_glossary(genre) if i.get("priority")][: args.seed_limit]
    _write_text(
        out / "context" / "glossary_seed_priority.json",
        json.dumps(seed_priority, ensure_ascii=False, indent=2) + "\n",
    )

    genre_block = "\n\n".join(
        part for part in (
            genre_header_line(genre),
            get_translate_genre_addendum(genre),
            get_polish_genre_addendum(genre),
        ) if part
    )
    _write_text(out / "context" / "genre_rules.md", genre_block)

    schema_path = out / SCHEMA_FILENAME
    schema_path.write_text(json.dumps(bootstrap_schema(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    manifest = {
        "version": PACK_VERSION,
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "story_id": args.story_id,
        "story_title": story.get("title"),
        "slug": slug,
        "genre": genre,
        "from_chapter": args.from_chapter,
        "to_chapter": args.to_chapter,
        "sample_files": exported,
        "inbox_path": str(out / "inbox" / INBOX_FILENAME),
    }
    _write_text(out / "manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")

    task = f"""# Cursor bootstrap — {story.get('title')}

## Mục tiêu
Tạo **một lần** context chất lượng cao để pipeline **Ollama** chạy headless sau này.
Không cần Cursor mỗi chapter — chỉ cần file `inbox/bootstrap_result.json`.

## Cách làm (Composer)
1. Đọc `context/genre_rules.md`, `context/glossary_seed_priority.json`, `samples/ch*.txt`
2. Đọc schema: `{SCHEMA_FILENAME}`
3. Viết char-map đầy đủ (tên Hàn, xưng hô, giọng văn phòng ch1)
4. Bổ sung glossary + catchup replacements (đặc biệt: Hồi Quy ≠ Trọng Sinh)
5. (Tuỳ chọn) `gold_samples` — 1–2 đoạn dịch mẫu chuẩn
6. Lưu JSON vào: `inbox/bootstrap_result.json`

## Sau khi xong
```bash
viterbox/venv/bin/python scripts/story_pipeline/cursor_context_bootstrap.py import \\
  --story-id {args.story_id}
```

Hoặc: `regressor_quality_pilot.py cursor-prep import`
"""
    _write_text(out / "TASK.md", task)

    prompt = f"""Đọc pack bootstrap tại `{out.relative_to(ROOT)}`.
Tạo JSON theo schema trong `{SCHEMA_FILENAME}`.
Story: {story.get('title')} | genre: {genre} | chapters {args.from_chapter}-{args.to_chapter}.
Ưu tiên: char-map pronoun matrix văn phòng Hàn, thuật ngữ tu tiên Hán Việt, canonical Hồi Quy.
Lưu kết quả vào `inbox/bootstrap_result.json`."""
    _write_text(out / "PROMPT.md", prompt)

    print(f"[export] pack → {out}")
    print(f"  samples={exported} genre={genre}")
    print(f"  Cursor: mở TASK.md hoặc @PROMPT.md trong Composer")
    print(f"  import: cursor_context_bootstrap.py import --story-id {args.story_id}")
    return 0


def _merge_glossary(memory: Any, additions: list[dict[str, Any]]) -> int:
    if not additions:
        return 0
    by_key: dict[str, dict[str, Any]] = {}
    for item in memory.glossary:
        key = str(item.get("canonical_vi") or item.get("vi") or "").strip().lower()
        if key:
            by_key[key] = item
    merged = 0
    for raw in additions:
        if not isinstance(raw, dict):
            continue
        entry = dict(raw)
        key = str(entry.get("canonical_vi") or entry.get("vi") or "").strip().lower()
        if not key:
            continue
        existing = by_key.get(key)
        if existing:
            wrong = set(existing.get("wrong_translations") or [])
            wrong.update(entry.get("wrong_translations") or [])
            existing["wrong_translations"] = sorted(wrong)
            for field in ("source_terms", "variants", "meaning", "kind", "priority"):
                if entry.get(field) and not existing.get(field):
                    existing[field] = entry[field]
        else:
            by_key[key] = entry
            memory.glossary.append(entry)
            merged += 1
    return merged


def _ensure_memory_dir(story_id: str, slug: str) -> str:
    found = find_story_memory_dir(story_id=story_id, slug=slug)
    if found:
        return found
    base = DEFAULT_MEMORY_ROOT / (f"{story_id}-{slug}" if slug else story_id)
    base.mkdir(parents=True, exist_ok=True)
    return str(base)


def _merge_char_map_content(
    existing: str,
    incoming: str,
    *,
    force_replace: bool = False,
) -> tuple[str, str]:
    """Merge bootstrap char-map without wiping a richer extract_char_map result.

    Returns (merged_text, mode) where mode is replace | append_supplement | kept_existing.
    """
    existing = (existing or "").strip()
    incoming = (incoming or "").strip()
    if not incoming:
        return existing, "kept_existing"
    if not existing or force_replace:
        return incoming, "replace"
    if incoming in existing:
        return existing, "kept_existing"
    has_existing_chars = "### " in existing
    has_incoming_chars = "### " in incoming
    # Ollama often returns a short pronoun matrix — never replace per-character blocks.
    if has_existing_chars and not has_incoming_chars:
        merged = f"{existing.rstrip()}\n\n## Bootstrap supplement\n{incoming}\n"
        return merged, "append_supplement"
    if len(incoming) < int(len(existing) * 0.6):
        merged = f"{existing.rstrip()}\n\n## Bootstrap supplement\n{incoming}\n"
        return merged, "append_supplement"
    return incoming, "replace"


def _append_markdown_file(path: Path, new_content: str, *, section: str) -> str:
    """Append markdown block; never wipe existing story bible / style guide."""
    new_content = (new_content or "").strip()
    if not new_content:
        return "skip"
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    block = f"\n\n## {section} ({stamp})\n{new_content}\n"
    if path.exists():
        existing = path.read_text(encoding="utf-8")
        if new_content in existing:
            return "kept"
        path.write_text(existing.rstrip() + block, encoding="utf-8")
        return "appended"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(new_content + "\n", encoding="utf-8")
    return "created"


def _merge_gold_samples(path: Path, incoming: list[Any]) -> int:
    if not incoming:
        return 0
    existing: list[dict[str, Any]] = []
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, list):
                existing = [x for x in data if isinstance(x, dict)]
        except (OSError, json.JSONDecodeError):
            existing = []
    by_ch: dict[int, dict[str, Any]] = {}
    for item in existing + [x for x in incoming if isinstance(x, dict)]:
        ch = int(item.get("chapter_number") or 0)
        if ch:
            by_ch[ch] = item
    merged = list(by_ch.values())
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(merged, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return len(merged) - len(existing)


def import_bootstrap_payload(
    *,
    story_id: str,
    payload: dict[str, Any],
    slug: str = "",
    genre: str = "korean_cultivation",
    dry_run: bool = False,
    source: str = "cursor_bootstrap",
    force_char_map: bool = False,
) -> dict[str, Any]:
    """Merge bootstrap JSON into DB + story_memory. Safe to re-run (upsert)."""
    story = _story(story_id)
    slug = slug or _slug(story)
    genre = genre or _genre(story)
    result: dict[str, Any] = {
        "ok": True,
        "story_id": story_id,
        "source": source,
        "char_map_updated": False,
        "glossary_added": 0,
        "catchup_rules": 0,
        "catchup_replacements": 0,
        "story_bible_written": False,
        "style_guide_written": False,
        "dry_run": dry_run,
    }

    char_map = str(payload.get("char_map_content") or "").strip()
    if char_map:
        char_map, _cm_changes = normalize_char_map_for_genre(char_map, genre)
        if not char_map.lstrip().startswith("##"):
            header = genre_header_line(genre)
            if header:
                char_map = f"{header}\n\n{char_map}"
        existing_cm = str((story.get("metadata") or {}).get("char_map_content") or "")
        char_map, cm_mode = _merge_char_map_content(existing_cm, char_map, force_replace=force_char_map)
        result["char_map_chars"] = len(char_map)
        result["char_map_mode"] = cm_mode
        if not dry_run:
            repo.update_story_metadata(story_id, {
                "char_map_content": char_map,
                "char_map_updated_at": datetime.now(timezone.utc).isoformat(),
                "char_map_bootstrap_source": source,
            })
        result["char_map_updated"] = True

    mem_dir = _ensure_memory_dir(story_id, slug)
    memory = load_story_memory(story_id=story_id, slug=slug, story_memory_dir=mem_dir)
    if not memory.directory:
        memory.directory = Path(mem_dir)
    memory.story_id = story_id
    memory.slug = slug

    glossary_additions = payload.get("glossary_additions") or []
    if isinstance(glossary_additions, list):
        result["glossary_added"] = _merge_glossary(memory, glossary_additions)

    _, seed_added = merge_priority_seed_glossary(memory, genre)
    result["seed_merged"] = seed_added

    catchup_blob = payload.get("catchup") or {}
    if isinstance(catchup_blob, dict):
        store = load_catchup(story_id=story_id, slug=slug, story_memory_dir=mem_dir)
        for rule in catchup_blob.get("prompt_rules") or []:
            if isinstance(rule, str) and rule.strip():
                before = len(store.prompt_rules)
                store.bump_rule(rule.strip(), f"{source}:rule", 0)
                if len(store.prompt_rules) >= before:
                    result["catchup_rules"] += 1
        repl = catchup_blob.get("replacements") or {}
        if isinstance(repl, dict):
            for wrong, correct in repl.items():
                if isinstance(wrong, str) and isinstance(correct, str):
                    before = len(store.replacements)
                    store.add_replacement(wrong, correct)
                    if len(store.replacements) > before:
                        result["catchup_replacements"] += 1
        if not dry_run:
            save_catchup(store)

    if not dry_run:
        if memory.glossary:
            persist_story_glossary(memory)
        bible = str(payload.get("story_bible") or "").strip()
        if bible and memory.directory:
            result["story_bible_mode"] = _append_markdown_file(
                memory.directory / "story_bible.md", bible, section="Bootstrap",
            )
            result["story_bible_written"] = result["story_bible_mode"] != "skip"
        style = str(payload.get("style_guide") or "").strip()
        if style and memory.directory:
            result["style_guide_mode"] = _append_markdown_file(
                memory.directory / "style_guide.md", style, section="Bootstrap",
            )
            result["style_guide_written"] = result["style_guide_mode"] != "skip"
        gold = payload.get("gold_samples") or []
        if gold and memory.directory:
            gold_path = memory.directory / "gold_samples.json"
            added = _merge_gold_samples(gold_path, gold if isinstance(gold, list) else [])
            result["gold_samples"] = added
        repo.update_story_metadata(story_id, {
            "context_bootstrap_at": datetime.now(timezone.utc).isoformat(),
            "context_bootstrap_source": source,
        })
    return result


def _resolve_inbox_path(args: argparse.Namespace, story: dict[str, Any]) -> Path:
    if args.inbox:
        return Path(args.inbox)
    slug = _slug(story)
    return pack_dir(args.story_id, slug) / "inbox" / INBOX_FILENAME


def cmd_import(args: argparse.Namespace) -> int:
    story = _story(args.story_id)
    inbox = _resolve_inbox_path(args, story)
    if not inbox.exists():
        raise SystemExit(f"inbox missing: {inbox}\nRun export first or pass --inbox")
    payload = json.loads(inbox.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise SystemExit("bootstrap_result must be a JSON object")
    result = import_bootstrap_payload(
        story_id=args.story_id,
        payload=payload,
        slug=_slug(story),
        genre=_genre(story, args.genre or ""),
        dry_run=args.dry_run,
        source=args.source or "cursor_bootstrap",
        force_char_map=getattr(args, "force_char_map", False),
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok") else 1


def _ollama_chat(url: str, model: str, system: str, user: str, num_ctx: int, timeout: int) -> str:
    resp = requests.post(
        f"{url.rstrip('/')}/api/chat",
        json={
            "model": model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "stream": False,
            "options": {"num_ctx": num_ctx, "temperature": 0.2},
        },
        timeout=timeout,
    )
    resp.raise_for_status()
    return str(resp.json().get("message", {}).get("content") or "")


def _build_ollama_user_message(
    pack: Path,
    genre: str,
    max_sample_chars: int,
    *,
    catchup_only: bool = False,
    char_map_excerpt: str = "",
) -> str:
    schema = catchup_only_schema() if catchup_only else bootstrap_schema()
    parts = [f"Genre: {genre}", f"Schema:\n{json.dumps(schema, ensure_ascii=False, indent=2)}"]
    if catchup_only:
        parts.append(
            "Char-map đã có trong DB (per-character ###). "
            "KHÔNG trả char_map_content. Chỉ glossary_additions + catchup + story_bible."
        )
        if char_map_excerpt:
            parts.append(f"Char-map excerpt (read-only):\n{char_map_excerpt[:4000]}")
    genre_rules = pack / "context" / "genre_rules.md"
    if genre_rules.exists():
        parts.append(f"Genre rules:\n{genre_rules.read_text(encoding='utf-8')[:8000]}")
    seed = pack / "context" / "glossary_seed_priority.json"
    if seed.exists():
        parts.append(f"Seed glossary (priority):\n{seed.read_text(encoding='utf-8')[:6000]}")
    samples = sorted((pack / "samples").glob("ch*_raw.txt"))[:8]
    for path in samples:
        text = path.read_text(encoding="utf-8")
        if max_sample_chars > 0 and len(text) > max_sample_chars:
            text = text[:max_sample_chars] + "\n[...]"
        parts.append(f"--- {path.name} ---\n{text}")
    if catchup_only:
        parts.append("Trả về JSON (glossary_additions + catchup + story_bible).")
    else:
        parts.append("Trả về JSON bootstrap đầy đủ (char_map_content + glossary_additions + catchup).")
    return "\n\n".join(parts)


def _ollama_generate_bootstrap(args: argparse.Namespace, *, catchup_only: bool) -> dict[str, Any]:
    story = _story(args.story_id)
    slug = _slug(story)
    genre = _genre(story, getattr(args, "genre", "") or "")
    meta = story.get("metadata") or {}
    pack = pack_dir(args.story_id, slug)
    if not pack.exists():
        cmd_export(argparse.Namespace(
            story_id=args.story_id,
            from_chapter=args.from_chapter,
            to_chapter=args.to_chapter,
            genre=genre,
            text_source=getattr(args, "text_source", "raw,translated"),
            max_chars_per_chapter=getattr(args, "max_chars_per_chapter", 12000),
            seed_limit=getattr(args, "seed_limit", 40),
            clean=False,
        ))
    cm_excerpt = str(meta.get("char_map_content") or "")
    user_msg = _build_ollama_user_message(
        pack, genre, getattr(args, "max_sample_chars", 6000),
        catchup_only=catchup_only,
        char_map_excerpt=cm_excerpt,
    )
    system = BOOTSTRAP_CATCHUP_SYSTEM if catchup_only else BOOTSTRAP_SYSTEM
    mode = "catchup-only" if catchup_only else "full"
    print(f"[ollama] {mode} {args.model} ctx={args.num_ctx} …")
    raw = _ollama_chat(
        args.ollama_url, args.model, system, user_msg, args.num_ctx, getattr(args, "timeout", 900),
    )
    payload = extract_json_object(raw)
    if catchup_only:
        payload.pop("char_map_content", None)
    inbox = pack / "inbox" / INBOX_FILENAME
    inbox.parent.mkdir(parents=True, exist_ok=True)
    inbox.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"[ollama] wrote {inbox}")
    return payload


def cmd_ollama(args: argparse.Namespace) -> int:
    story = _story(args.story_id)
    genre = _genre(story, args.genre or "")
    meta = story.get("metadata") or {}
    catchup_only = bool(getattr(args, "catchup_only", False))
    if not catchup_only and not getattr(args, "force_full", False):
        catchup_only = char_map_is_rich(str(meta.get("char_map_content") or ""))
        if catchup_only:
            print("[ollama] rich char-map in DB → catchup-only mode (skip char_map generation)")
    _ollama_generate_bootstrap(args, catchup_only=catchup_only)
    if args.import_after:
        return cmd_import(argparse.Namespace(
            story_id=args.story_id,
            inbox="",
            genre=genre,
            dry_run=args.dry_run,
            source="ollama_catchup" if catchup_only else "ollama_bootstrap",
            force_char_map=False,
        ))
    return 0


def _try_open_cursor(task_path: Path) -> bool:
    cursor_bin = shutil.which("cursor") or shutil.which("code")
    if not cursor_bin:
        return False
    try:
        subprocess.Popen([cursor_bin, "-r", str(task_path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except OSError:
        return False


def cmd_run(args: argparse.Namespace) -> int:
    story = _story(args.story_id)
    slug = _slug(story)
    genre = _genre(story, args.genre or "")

    export_args = argparse.Namespace(
        story_id=args.story_id,
        from_chapter=args.from_chapter,
        to_chapter=args.to_chapter,
        genre=genre,
        text_source=args.text_source,
        max_chars_per_chapter=args.max_chars_per_chapter,
        seed_limit=args.seed_limit,
        clean=args.clean,
    )
    cmd_export(export_args)
    pack = pack_dir(args.story_id, slug)
    inbox = pack / "inbox" / INBOX_FILENAME

    if args.open_cursor:
        opened = _try_open_cursor(pack / "TASK.md")
        print(f"[run] cursor open={'ok' if opened else 'skip (no cursor CLI)'}")

    if args.ollama_fallback and not inbox.exists():
        print("[run] ollama-fallback: generating bootstrap_result.json …")
        meta = story.get("metadata") or {}
        catchup_only = char_map_is_rich(str(meta.get("char_map_content") or ""))
        _ollama_generate_bootstrap(argparse.Namespace(
            story_id=args.story_id,
            from_chapter=args.from_chapter,
            to_chapter=args.to_chapter,
            genre=genre,
            text_source=args.text_source,
            max_chars_per_chapter=args.max_chars_per_chapter,
            seed_limit=args.seed_limit,
            max_sample_chars=args.max_sample_chars,
            ollama_url=args.ollama_url,
            model=args.model,
            num_ctx=args.num_ctx,
            timeout=args.timeout,
            catchup_only=catchup_only,
        ), catchup_only=catchup_only)

    if args.wait > 0:
        deadline = time.time() + args.wait
        while time.time() < deadline:
            if inbox.exists():
                print(f"[run] inbox ready: {inbox}")
                break
            time.sleep(args.poll_interval)
        else:
            print(f"[run] timeout {args.wait}s — inbox still missing")
            if not args.ollama_fallback:
                print("  Tip: --ollama-fallback or paste Cursor JSON then: import")
                return 1

    if inbox.exists() and args.import_after:
        return cmd_import(argparse.Namespace(
            story_id=args.story_id,
            inbox=str(inbox),
            genre=genre,
            dry_run=args.dry_run,
            source=args.source or "cursor_bootstrap",
        ))

    if inbox.exists():
        print(f"[run] ready to import:\n  {_py()} {SCRIPT_DIR / 'cursor_context_bootstrap.py'} import --story-id {args.story_id}")
        return 0
    return 1


def run_bootstrap_auto(args: argparse.Namespace) -> dict[str, Any]:
    """Fully automated prep: repair + seed + catchup + optional char-map extract (no Cursor)."""
    from quality_catchup import load_catchup, prune_contradictory_replacements, prune_noise_prompt_rules, save_catchup
    from regressor_office_context import seed_regressor_office_learnings
    from repair_context_quality import repair_char_map

    story_id = args.story_id
    story = _story(story_id)
    slug = _slug(story)
    genre = _genre(story, getattr(args, "genre", "") or "")
    from_ch = int(getattr(args, "from_chapter", 1))
    to_ch = int(getattr(args, "to_chapter", 20))
    dry_run = bool(getattr(args, "dry_run", False))
    out: dict[str, Any] = {"story_id": story_id, "dry_run": dry_run}

    out["audit_before"] = audit_context_override_risks(story_id)
    out["char_map_repair"] = repair_char_map(story_id, dry_run=dry_run)

    if dry_run:
        mem = load_story_memory(story_id=story_id, slug=slug)
        out["glossary"] = {"ok": bool(mem.directory), "dry_run": True}
    else:
        out["glossary"] = reconcile_story_glossary_on_disk(story_id=story_id, slug=slug, genre=genre)

    mem_dir = str(out["glossary"].get("directory") or _ensure_memory_dir(story_id, slug))
    if not dry_run:
        out["office_seed"] = seed_regressor_office_learnings(
            story_id=story_id, slug=slug, story_memory_dir=mem_dir, chapter_number=from_ch,
        )
        catchup = load_catchup(story_id=story_id, slug=slug, story_memory_dir=mem_dir)
        pruned = prune_contradictory_replacements(catchup)
        noise = prune_noise_prompt_rules(catchup)
        if pruned or noise:
            save_catchup(catchup)
        out["catchup_pruned"] = {"contradictory": pruned, "noise": noise}

    pack = pack_dir(story_id, slug)
    inbox = pack / "inbox" / INBOX_FILENAME
    if inbox.exists() and not getattr(args, "skip_inbox", False):
        out["import"] = import_bootstrap_payload(
            story_id=story_id,
            payload=json.loads(inbox.read_text(encoding="utf-8")),
            slug=slug,
            genre=genre,
            dry_run=dry_run,
            source="inbox_bootstrap",
        )
    elif not getattr(args, "no_ollama_catchup", False) and not dry_run:
        try:
            payload = _ollama_generate_bootstrap(argparse.Namespace(
                story_id=story_id,
                from_chapter=from_ch,
                to_chapter=to_ch,
                genre=genre,
                text_source=getattr(args, "text_source", "raw,translated"),
                max_chars_per_chapter=getattr(args, "max_chars_per_chapter", 12000),
                seed_limit=getattr(args, "seed_limit", 40),
                max_sample_chars=getattr(args, "max_sample_chars", 6000),
                ollama_url=getattr(args, "ollama_url", "http://127.0.0.1:11434"),
                model=getattr(args, "model", "qwen3:14b"),
                num_ctx=getattr(args, "num_ctx", 16384),
                timeout=getattr(args, "timeout", 900),
            ), catchup_only=True)
            out["import"] = import_bootstrap_payload(
                story_id=story_id,
                payload=payload,
                slug=slug,
                genre=genre,
                dry_run=False,
                source="ollama_catchup",
            )
        except Exception as exc:  # noqa: BLE001 — catchup optional; office seed still applies
            out["ollama_catchup_error"] = str(exc)
            print(f"[bootstrap-auto] ollama catchup skipped: {exc}")

    refresh = not getattr(args, "no_refresh_char_map", False)
    meta = story.get("metadata") or {}
    if refresh and not dry_run:
        if char_map_is_rich(str(meta.get("char_map_content") or "")) and not getattr(
            args, "force_char_map_refresh", False
        ):
            out["char_map_extract"] = {"skipped": "rich_char_map_in_db"}
        else:
            cmd = [
                _py(),
                str(SCRIPT_DIR / "extract_char_map.py"),
                "--story-id", story_id,
                "--from-chapter", "1",
                "--to-chapter", str(getattr(args, "char_map_to", to_ch)),
                "--text-source", "translated",
                "--sample-chapters", str(getattr(args, "char_map_sample", 25)),
                "--genre", genre,
                "--append-only",
                "--num-ctx", str(getattr(args, "num_ctx", 16384)),
                "--ollama-url", getattr(args, "ollama_url", "http://127.0.0.1:11434"),
            ]
            print(f"[bootstrap-auto] extract_char_map append-only ch1-{getattr(args, 'char_map_to', to_ch)} …")
            rc = subprocess.run(cmd, cwd=ROOT).returncode
            out["char_map_extract"] = {"exit_code": rc}

    if not dry_run:
        repo.update_story_metadata(story_id, {
            "context_bootstrap_auto_at": datetime.now(timezone.utc).isoformat(),
        })
    out["audit_after"] = audit_context_override_risks(story_id)
    return out


def cmd_audit(args: argparse.Namespace) -> int:
    report = audit_context_override_risks(args.story_id)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


def cmd_bootstrap_auto(args: argparse.Namespace) -> int:
    result = run_bootstrap_auto(args)
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Bootstrap story context for headless Ollama pipeline")
    parser.add_argument("--story-id", required=True)
    sub = parser.add_subparsers(dest="command", required=True)

    def _range(p: argparse.ArgumentParser) -> None:
        p.add_argument("--from-chapter", type=int, default=1)
        p.add_argument("--to-chapter", type=int, default=20)
        p.add_argument("--genre", default="")
        p.add_argument("--text-source", default="raw,translated")
        p.add_argument("--max-chars-per-chapter", type=int, default=12000)
        p.add_argument("--seed-limit", type=int, default=40)

    exp = sub.add_parser("export", help="Write Cursor pack under .agent/cursor-packs/")
    _range(exp)
    exp.add_argument("--clean", action="store_true", help="Remove existing pack dir first")

    imp = sub.add_parser("import", help="Merge inbox/bootstrap_result.json → DB + story_memory")
    imp.add_argument("--inbox", default="", help="Path to bootstrap_result.json")
    imp.add_argument("--genre", default="")
    imp.add_argument("--dry-run", action="store_true")
    imp.add_argument("--source", default="cursor_bootstrap")
    imp.add_argument(
        "--force-char-map",
        action="store_true",
        help="Replace DB char_map even if bootstrap is shorter (default: merge-safe)",
    )

    oll = sub.add_parser("ollama", help="Generate bootstrap via Ollama (no Cursor)")
    _range(oll)
    oll.add_argument("--ollama-url", default=os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434"))
    oll.add_argument("--model", default=os.environ.get("POLISH_VI_MODEL", "qwen3:14b"))
    oll.add_argument("--num-ctx", type=int, default=int(os.environ.get("POLISH_NUM_CTX", "16384")))
    oll.add_argument("--timeout", type=int, default=900)
    oll.add_argument("--max-sample-chars", type=int, default=6000)
    oll.add_argument("--import-after", action="store_true")
    oll.add_argument("--dry-run", action="store_true")
    oll.add_argument("--catchup-only", action="store_true", help="Never ask Ollama for char_map")
    oll.add_argument("--force-full", action="store_true", help="Include char_map even when DB map is rich")

    aud = sub.add_parser("audit", help="List context override risks for this story")
    aud.add_argument("--genre", default="")

    auto = sub.add_parser("bootstrap-auto", help="Full auto prep (repair + seed + catchup + char-map extract)")
    _range(auto)
    auto.add_argument("--ollama-url", default=os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434"))
    auto.add_argument("--model", default=os.environ.get("POLISH_VI_MODEL", "qwen3:14b"))
    auto.add_argument("--num-ctx", type=int, default=int(os.environ.get("POLISH_NUM_CTX", "16384")))
    auto.add_argument("--timeout", type=int, default=900)
    auto.add_argument("--max-sample-chars", type=int, default=6000)
    auto.add_argument("--char-map-to", type=int, default=100)
    auto.add_argument("--char-map-sample", type=int, default=25)
    auto.add_argument("--no-ollama-catchup", action="store_true")
    auto.add_argument("--no-refresh-char-map", action="store_true")
    auto.add_argument("--skip-inbox", action="store_true")
    auto.add_argument("--dry-run", action="store_true")

    run = sub.add_parser("run", help="export + optional Cursor open / Ollama / wait / import")
    _range(run)
    run.add_argument("--clean", action="store_true")
    run.add_argument("--open-cursor", action="store_true")
    run.add_argument("--ollama-fallback", action="store_true")
    run.add_argument("--wait", type=int, default=0, help="Seconds to poll inbox (0=skip)")
    run.add_argument("--poll-interval", type=int, default=5)
    run.add_argument("--import-after", action="store_true")
    run.add_argument("--dry-run", action="store_true")
    run.add_argument("--source", default="cursor_bootstrap")
    run.add_argument("--ollama-url", default=os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434"))
    run.add_argument("--model", default=os.environ.get("POLISH_VI_MODEL", "qwen3:14b"))
    run.add_argument("--num-ctx", type=int, default=int(os.environ.get("POLISH_NUM_CTX", "16384")))
    run.add_argument("--timeout", type=int, default=900)
    run.add_argument("--max-sample-chars", type=int, default=6000)

    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    cmds = {
        "export": cmd_export,
        "import": cmd_import,
        "ollama": cmd_ollama,
        "run": cmd_run,
        "audit": cmd_audit,
        "bootstrap-auto": cmd_bootstrap_auto,
    }
    return cmds[args.command](args)


if __name__ == "__main__":
    raise SystemExit(main())
