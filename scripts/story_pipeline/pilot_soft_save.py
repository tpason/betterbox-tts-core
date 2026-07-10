"""Pilot soft-save: allow DB persist when FINAL_QA passes chapter-level checks."""
from __future__ import annotations

import os
from typing import Any


def pilot_soft_save_enabled(args: Any | None = None) -> bool:
    if args is not None and getattr(args, "pilot_soft_save", False):
        return True
    return os.environ.get("REGRESSOR_PILOT_SOFT_SAVE", "").strip().lower() in ("1", "true", "yes")


def chapter_passes_pilot_save(
    polished_text: str,
    *,
    source_text: str = "",
    source_language: str = "",
    final_quality_blocking: list[str] | None = None,
    final_qa_verdict: str | None = None,
) -> bool:
    """Chapter-level gate for pilot soft-save (ignores per-chunk length_ratio)."""
    if not (polished_text or "").strip():
        return False
    if final_quality_blocking:
        return False
    if final_qa_verdict == "fail":
        return False
    from check_translation_quality import _CJK_RE, _length_ratio_floor, _strip_len

    src = (source_text or "").strip()
    if src and _strip_len(src) >= 200:
        ratio = _strip_len(polished_text) / max(_strip_len(src), 1)
        if ratio < _length_ratio_floor(source_language):
            return False
    if len(_CJK_RE.findall(polished_text)) >= 8:
        return False
    return True
