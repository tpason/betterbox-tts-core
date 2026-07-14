#!/usr/bin/env python3
"""Editor-guided polish-only pass (ainovel editor → writer polish loop)."""
from __future__ import annotations

import tempfile
from argparse import Namespace
from pathlib import Path
from typing import Any, Callable

from editor_review import EditorReviewResult, build_editor_repair_hints


def merge_repair_hints(*parts: str) -> str:
    lines: list[str] = []
    seen: set[str] = set()
    for block in parts:
        for line in (block or "").splitlines():
            line = line.strip()
            if line and line not in seen:
                seen.add(line)
                lines.append(line)
    return "\n".join(lines)


def run_editor_polish_pass(
    polished_text: str,
    *,
    output_path: Path,
    polish_fn: Callable[[Path, Path, Namespace], None],
    build_polish_args: Callable[[str], Namespace],
    existing_hints: str = "",
    review: EditorReviewResult | dict[str, Any] | None = None,
    repair_hints: str = "",
) -> str:
    """Re-polish existing VI text using editor repair hints only (no retranslate).

    Writes `polished_text` to a temp input file, runs `polish_fn`, returns output path text.
    """
    hints = repair_hints or (build_editor_repair_hints(review) if review else "")
    merged = merge_repair_hints(existing_hints, hints)
    if not merged.strip():
        return polished_text

    with tempfile.NamedTemporaryFile(
        mode="w",
        suffix=".txt",
        encoding="utf-8",
        delete=False,
        prefix="editor_polish_in_",
    ) as tmp:
        tmp.write(polished_text)
        input_path = Path(tmp.name)

    try:
        polish_fn(input_path, output_path, build_polish_args(merged))
        return output_path.read_text(encoding="utf-8")
    finally:
        input_path.unlink(missing_ok=True)
