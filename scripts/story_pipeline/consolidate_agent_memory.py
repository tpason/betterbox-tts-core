#!/usr/bin/env python3
"""Consolidate agent session artifacts into durable project context (Hermes-lite).

Reads local handoff files and pipeline hints, emits a markdown block suitable for
``.agent/PROJECT_CONTEXT.md`` or stdout. No LLM required — deterministic merge.

Usage:
  consolidate_agent_memory.py                    # print block to stdout
  consolidate_agent_memory.py --write            # append/update PROJECT_CONTEXT section
  consolidate_agent_memory.py --sync-gotchas     # promote repeated QA patterns first
"""
from __future__ import annotations

import argparse
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
AGENT_DIR = ROOT / ".agent"
PROJECT_CONTEXT = AGENT_DIR / "PROJECT_CONTEXT.md"
REGRESSOR_SUMMARY = Path("/tmp/betterbox-regressor/quality-summary.md")

MARKER_START = "<!-- hermes-lite:consolidated:start -->"
MARKER_END = "<!-- hermes-lite:consolidated:end -->"


def _read_tail(path: Path, max_chars: int = 4000) -> str:
    if not path.exists():
        return ""
    text = path.read_text(encoding="utf-8", errors="replace").strip()
    if len(text) <= max_chars:
        return text
    return "…\n" + text[-max_chars:]


def _extract_section(text: str, heading: str) -> str:
    pattern = re.compile(
        rf"^#{{1,3}}\s+{re.escape(heading)}\s*$",
        re.MULTILINE | re.IGNORECASE,
    )
    m = pattern.search(text)
    if not m:
        return ""
    start = m.end()
    nxt = re.search(r"^#{1,3}\s+", text[start:], re.MULTILINE)
    end = start + nxt.start() if nxt else len(text)
    return text[start:end].strip()


def _collect_sources() -> dict[str, str]:
    sources: dict[str, str] = {}
    for name in ("STATUS.md", "CLAUDE_IMPLEMENTATION.md", "CODEX_REVIEW.md", "PLAN.md"):
        p = AGENT_DIR / name
        if p.exists():
            sources[name] = _read_tail(p)
    if REGRESSOR_SUMMARY.exists():
        sources["quality-summary.md"] = _read_tail(REGRESSOR_SUMMARY, 2500)
    return sources


def build_consolidated_block(*, include_gotchas: bool = True) -> str:
    from pipeline_gotchas import consolidate_hints, search_gotchas

    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    lines = [
        MARKER_START,
        f"## Consolidated agent memory",
        f"Updated: {now}",
        "",
        "Auto-merged from `.agent/` handoff files and pipeline repeat patterns.",
        "",
    ]

    sources = _collect_sources()
    if not sources:
        lines.append("_No `.agent/` handoff files found._")
    else:
        for name, body in sources.items():
            summary = _extract_section(body, "Summary") or _extract_section(body, "Scope")
            if not summary:
                # First non-empty paragraph
                paras = [p.strip() for p in body.split("\n\n") if p.strip() and not p.startswith("#")]
                summary = paras[0][:500] if paras else body[:400]
            lines.append(f"### From `{name}`")
            lines.append(summary[:800])
            lines.append("")

    if include_gotchas:
        hints = consolidate_hints(min_count=2)
        if hints:
            lines.append("### Repeated QA patterns (not yet in gotchas)")
            for row in hints[:8]:
                lines.append(f"- [{row['count']}x] {row['issue'][:200]}")
            lines.append("")

        # Surface top gotcha if any agent searched recently — skip; just list search for pipeline
        for q in ("polish worker", "regressor verify", "char map"):
            hits = search_gotchas(q, limit=1)
            if hits:
                title = hits[0]["title"]
                lines.append(f"- Gotcha ref ({q}): **{title}**")

    lines.append(MARKER_END)
    return "\n".join(lines)


def write_project_context(block: str) -> bool:
    AGENT_DIR.mkdir(parents=True, exist_ok=True)
    if PROJECT_CONTEXT.exists():
        text = PROJECT_CONTEXT.read_text(encoding="utf-8")
        if MARKER_START in text and MARKER_END in text:
            pattern = re.compile(
                re.escape(MARKER_START) + r".*?" + re.escape(MARKER_END),
                re.DOTALL,
            )
            text = pattern.sub(block, text)
        else:
            text = text.rstrip() + "\n\n" + block + "\n"
        PROJECT_CONTEXT.write_text(text, encoding="utf-8")
    else:
        header = "# Project Context\n\n"
        PROJECT_CONTEXT.write_text(header + block + "\n", encoding="utf-8")
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description="Consolidate .agent/ memory into PROJECT_CONTEXT")
    parser.add_argument("--write", action="store_true", help="Update .agent/PROJECT_CONTEXT.md")
    parser.add_argument(
        "--sync-gotchas",
        action="store_true",
        help="Run consolidate-hints only (no PROJECT_CONTEXT write)",
    )
    parser.add_argument("--no-gotchas", action="store_true", help="Omit gotcha sections from block")
    args = parser.parse_args()

    if args.sync_gotchas:
        from pipeline_gotchas import consolidate_hints

        for row in consolidate_hints(min_count=2):
            print(f"[{row['count']}x] {row['issue']}", flush=True)
        return 0

    block = build_consolidated_block(include_gotchas=not args.no_gotchas)
    if args.write:
        write_project_context(block)
        print(f"Updated {PROJECT_CONTEXT}", flush=True)
    else:
        print(block, flush=True)
    return 0


if __name__ == "__main__":
    import sys

    SCRIPT_DIR = Path(__file__).resolve().parent
    if str(SCRIPT_DIR) not in sys.path:
        sys.path.insert(0, str(SCRIPT_DIR))
    raise SystemExit(main())
