#!/usr/bin/env python3
"""Plain-text pipeline gotchas — search, append, and auto-record from QA failures.

Hermes-lite semantic memory for the story pipeline. Keyword search over
``story_data/pipeline_gotchas.md``; repeat blocking issues (≥ threshold hits)
are promoted automatically from regressor_auto_verify and similar callers.

Usage:
  pipeline_gotchas.py search --query "pronoun office"
  pipeline_gotchas.py append --title "..." --content "..." --tags polish,qa
  pipeline_gotchas.py record --issue "term drift: X → Y" --source regressor_auto_verify
  pipeline_gotchas.py consolidate-hints   # print top repeated patterns (no LLM)
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import date
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
GOTCHAS_PATH = ROOT / "story_data" / "pipeline_gotchas.md"
COUNTS_PATH = ROOT / "story_data" / ".pipeline_gotcha_counts.json"
DEFAULT_THRESHOLD = int(os.environ.get("PIPELINE_GOTCHAS_THRESHOLD", "3"))
_RECORD_ENABLED = os.environ.get("PIPELINE_GOTCHAS_RECORD", "1").strip().lower() not in (
    "0",
    "false",
    "no",
    "off",
)
_APPLY_ENABLED = os.environ.get("PIPELINE_GOTCHAS_APPLY", "1").strip().lower() not in (
    "0",
    "false",
    "no",
    "off",
)
_PROMPT_MAX_ENTRIES = int(os.environ.get("PIPELINE_GOTCHAS_PROMPT_MAX", "8"))
_META_RE = re.compile(r"Added:.*\| Source:\s*(?P<source>[^|]+)\|\s*Hits:\s*(?P<hits>\d+)", re.IGNORECASE)
_GUIDANCE_RE = re.compile(r"^Guidance:\s*(.+)$", re.MULTILINE)
_SECTION_RE = re.compile(r"^## \[(?P<tags>[^\]]+)\] (?P<title>.+)$", re.MULTILINE)
def _normalize_key(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip().lower())[:240]


def _load_counts() -> dict[str, Any]:
    if not COUNTS_PATH.exists():
        return {"patterns": {}}
    try:
        data = json.loads(COUNTS_PATH.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {"patterns": {}}
    if not isinstance(data.get("patterns"), dict):
        data["patterns"] = {}
    return data


def _save_counts(data: dict[str, Any]) -> None:
    COUNTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    COUNTS_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _tokenize(query: str) -> list[str]:
    return [t for t in re.split(r"[^\w\u00C0-\u024F\u1E00-\u1EFF]+", query.lower()) if len(t) >= 2]


def parse_gotcha_sections(text: str | None = None) -> list[dict[str, Any]]:
    """Parse gotcha sections from markdown text or default file."""
    raw = text if text is not None else (GOTCHAS_PATH.read_text(encoding="utf-8") if GOTCHAS_PATH.exists() else "")
    sections: list[dict[str, Any]] = []
    for part in re.split(r"\n(?=## \[)", raw):
        part = part.strip()
        if not part.startswith("## ["):
            continue
        m = _SECTION_RE.search(part)
        if not m:
            continue
        tags = [t.strip() for t in m.group("tags").split(",") if t.strip()]
        title = m.group("title").strip()
        meta = _META_RE.search(part)
        source = (meta.group("source") if meta else "").strip()
        hits = int(meta.group("hits")) if meta else 0
        gm = _GUIDANCE_RE.search(part)
        guidance = gm.group(1).strip() if gm else ""
        sections.append({
            "tags": tags,
            "title": title,
            "source": source,
            "hits": hits,
            "guidance": guidance,
            "body": part,
        })
    return sections


def _score_gotcha_section(
    sec: dict[str, Any],
    *,
    genre: str = "",
    workflow_tags: list[str] | None = None,
) -> int:
    score = int(sec.get("hits") or 0)
    tags = [str(t).lower() for t in (sec.get("tags") or [])]
    if str(sec.get("source") or "").strip() == "seed":
        score += 2
    if genre and genre.lower() in tags:
        score += 10
    for wt in workflow_tags or ("polish", "pipeline", "qa", "translate"):
        if wt.lower() in tags:
            score += 1
    return score


def build_gotchas_prompt_block(
    *,
    genre: str = "",
    workflow_tags: list[str] | None = None,
    max_entries: int = 0,
) -> str:
    """Build prompt block injected into translate/polish (auto-apply)."""
    if not _APPLY_ENABLED:
        return ""
    cap = max_entries or _PROMPT_MAX_ENTRIES
    sections = parse_gotcha_sections()
    if not sections:
        return ""

    ranked: list[tuple[int, dict[str, Any]]] = []
    for sec in sections:
        guidance = str(sec.get("guidance") or "").strip()
        if not guidance or guidance in ("...", "…") or len(guidance) < 12:
            continue
        # Skip generic auto-promoted stubs without actionable guidance.
        if guidance.startswith("Investigate and fix root cause"):
            continue
        ranked.append((_score_gotcha_section(sec, genre=genre, workflow_tags=workflow_tags), sec))
    ranked.sort(key=lambda x: (-x[0], str(x[1].get("title") or "")))

    lines: list[str] = []
    seen: set[str] = set()
    for _, sec in ranked:
        g = str(sec["guidance"]).strip()
        key = _normalize_key(g)
        if not g or key in seen:
            continue
        seen.add(key)
        lines.append(f"- {g}")
        if len(lines) >= cap:
            break
    if not lines:
        return ""
    return "PIPELINE GOTCHAS (đã học — không lặp lại):\n" + "\n".join(lines)


def search_gotchas(query: str, *, limit: int = 5) -> list[dict[str, str]]:
    """Return matching gotcha sections scored by keyword overlap."""
    if not GOTCHAS_PATH.exists():
        return []
    text = GOTCHAS_PATH.read_text(encoding="utf-8")
    tokens = _tokenize(query)
    if not tokens:
        return []

    sections: list[tuple[int, str, str]] = []
    parts = re.split(r"\n(?=## \[)", text)
    for part in parts:
        part = part.strip()
        if not part.startswith("## ["):
            continue
        body_lower = part.lower()
        score = sum(1 for t in tokens if t in body_lower)
        if score <= 0:
            continue
        m = _SECTION_RE.search(part)
        title = m.group("title") if m else part.split("\n", 1)[0]
        sections.append((score, title.strip(), part))

    sections.sort(key=lambda x: (-x[0], x[1]))
    return [{"score": str(s), "title": t, "body": b} for s, t, b in sections[:limit]]


def _section_exists(title_key: str) -> bool:
    if not GOTCHAS_PATH.exists():
        return False
    text = GOTCHAS_PATH.read_text(encoding="utf-8").lower()
    return title_key in text


def append_gotcha(
    *,
    title: str,
    content: str,
    tags: str = "pipeline",
    source: str = "manual",
    hits: int = 0,
) -> bool:
    """Append a gotcha section if title not already present. Returns True if written."""
    title = title.strip()
    if not title:
        return False
    title_key = _normalize_key(title)
    if _section_exists(title_key):
        return False

    tag_list = ",".join(t.strip() for t in tags.split(",") if t.strip()) or "pipeline"
    block = (
        f"\n---\n\n"
        f"## [{tag_list}] {title}\n"
        f"Added: {date.today().isoformat()} | Source: {source} | Hits: {hits}\n\n"
        f"{content.strip()}\n"
    )
    GOTCHAS_PATH.parent.mkdir(parents=True, exist_ok=True)
    if not GOTCHAS_PATH.exists():
        GOTCHAS_PATH.write_text("# Pipeline Gotchas\n", encoding="utf-8")
    with GOTCHAS_PATH.open("a", encoding="utf-8") as f:
        f.write(block)
    return True


def record_blocking_issue(
    issue: str,
    *,
    source: str = "unknown",
    threshold: int = DEFAULT_THRESHOLD,
    tags: str = "qa,auto",
    context: str = "",
) -> bool:
    """Increment hit count; promote to gotchas.md when count ≥ threshold."""
    issue = (issue or "").strip()
    if not issue:
        return False

    key = _normalize_key(issue)
    data = _load_counts()
    patterns: dict[str, Any] = data["patterns"]
    entry = patterns.get(key) or {"issue": issue, "count": 0, "sources": []}
    entry["count"] = int(entry.get("count") or 0) + 1
    sources = list(entry.get("sources") or [])
    if source and source not in sources:
        sources.append(source)
    entry["sources"] = sources[-5:]
    patterns[key] = entry
    _save_counts(data)

    if entry["count"] < threshold:
        return False

    short_title = issue[:100] + ("…" if len(issue) > 100 else "")
    body_lines = [
        f"Context: Auto-recorded after {entry['count']} occurrences ({', '.join(sources)}).",
        f"Guidance: Investigate and fix root cause; check quality_catchup / char map if term or register drift.",
    ]
    if context:
        body_lines.append(f"Evidence: {context}")
    else:
        body_lines.append(f"Evidence: repeated blocking issue — `{issue[:200]}`")

    return append_gotcha(
        title=short_title,
        content="\n".join(body_lines),
        tags=tags,
        source=source,
        hits=entry["count"],
    )


def record_blocking_issues(
    issues: list[str],
    *,
    source: str = "unknown",
    threshold: int = DEFAULT_THRESHOLD,
    tags: str = "qa,auto",
    context: str = "",
) -> int:
    """Record multiple issues; return count of newly promoted gotchas."""
    promoted = 0
    for issue in issues:
        if record_blocking_issue(
            issue,
            source=source,
            threshold=threshold,
            tags=tags,
            context=context,
        ):
            promoted += 1
    return promoted


def consolidate_hints(*, min_count: int = 2) -> list[dict[str, Any]]:
    """Return repeated patterns from counts file (for agent / consolidate script)."""
    data = _load_counts()
    patterns = data.get("patterns") or {}
    rows = [
        {"issue": v.get("issue", k), "count": int(v.get("count") or 0), "sources": v.get("sources") or []}
        for k, v in patterns.items()
        if isinstance(v, dict) and int(v.get("count") or 0) >= min_count
    ]
    rows.sort(key=lambda r: (-r["count"], r["issue"]))
    return rows


def maybe_record_pipeline_gotchas(
    issues: list[str],
    *,
    source: str = "unknown",
    context: str = "",
    threshold: int | None = None,
    tags: str = "qa,auto",
    log_fn: Any = None,
) -> int:
    """Safe wrapper for workers — never raises; respects PIPELINE_GOTCHAS_RECORD=0."""
    if not _RECORD_ENABLED or not issues:
        return 0
    try:
        promoted = record_blocking_issues(
            issues,
            source=source,
            threshold=threshold if threshold is not None else DEFAULT_THRESHOLD,
            tags=tags,
            context=context,
        )
        if promoted and log_fn:
            log_fn(f"[GOTCHA] promoted {promoted} pattern(s) to pipeline_gotchas.md")
        return promoted
    except Exception as exc:  # noqa: BLE001 — gotcha recording must not break workers
        if log_fn:
            log_fn(f"[GOTCHA WARN] record failed: {type(exc).__name__}: {exc}")
        return 0


def _cmd_search(args: argparse.Namespace) -> int:
    hits = search_gotchas(args.query, limit=args.limit)
    if not hits:
        print("No matching gotchas.", flush=True)
        return 0
    for h in hits:
        print(f"\n=== score={h['score']} | {h['title']} ===\n{h['body']}\n", flush=True)
    return 0


def _cmd_append(args: argparse.Namespace) -> int:
    ok = append_gotcha(
        title=args.title,
        content=args.content,
        tags=args.tags,
        source=args.source,
        hits=args.hits,
    )
    if ok:
        print(f"Appended gotcha: {args.title}", flush=True)
        return 0
    print(f"Skipped (duplicate or empty): {args.title}", flush=True)
    return 0


def _cmd_record(args: argparse.Namespace) -> int:
    promoted = record_blocking_issues(
        [args.issue],
        source=args.source,
        threshold=args.threshold,
        tags=args.tags,
        context=args.context,
    )
    if promoted:
        print(f"Promoted to gotchas.md (threshold={args.threshold})", flush=True)
    else:
        print("Counted; not yet promoted.", flush=True)
    return 0


def _cmd_consolidate_hints(args: argparse.Namespace) -> int:
    for row in consolidate_hints(min_count=args.min_count):
        print(f"[{row['count']}x] {row['issue']}  sources={row['sources']}", flush=True)
    return 0


def _cmd_prompt_block(args: argparse.Namespace) -> int:
    block = build_gotchas_prompt_block(genre=args.genre)
    print(block or "(empty)", flush=True)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Pipeline gotchas — search and record")
    sub = parser.add_subparsers(dest="command", required=True)

    p_search = sub.add_parser("search", help="Keyword search gotchas.md")
    p_search.add_argument("--query", "-q", required=True)
    p_search.add_argument("--limit", "-l", type=int, default=5)
    p_search.set_defaults(func=_cmd_search)

    p_append = sub.add_parser("append", help="Append gotcha (skip if duplicate title)")
    p_append.add_argument("--title", required=True)
    p_append.add_argument("--content", required=True)
    p_append.add_argument("--tags", default="pipeline")
    p_append.add_argument("--source", default="manual")
    p_append.add_argument("--hits", type=int, default=0)
    p_append.set_defaults(func=_cmd_append)

    p_record = sub.add_parser("record", help="Increment pattern count; promote at threshold")
    p_record.add_argument("--issue", required=True)
    p_record.add_argument("--source", default="cli")
    p_record.add_argument("--threshold", type=int, default=DEFAULT_THRESHOLD)
    p_record.add_argument("--tags", default="qa,auto")
    p_record.add_argument("--context", default="")
    p_record.set_defaults(func=_cmd_record)

    p_hints = sub.add_parser("consolidate-hints", help="List repeated patterns from counts file")
    p_hints.add_argument("--min-count", type=int, default=2)
    p_hints.set_defaults(func=_cmd_consolidate_hints)

    p_prompt = sub.add_parser("prompt-block", help="Print auto-apply prompt block (debug)")
    p_prompt.add_argument("--genre", default="")
    p_prompt.set_defaults(func=_cmd_prompt_block)

    args = parser.parse_args()
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
