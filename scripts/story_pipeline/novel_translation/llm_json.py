"""Hardened JSON extraction from Ollama chat responses."""
from __future__ import annotations

import json
import re
from typing import Any

_THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
# All ASCII control chars (incl. raw \\n/\\r/\\t inside JSON strings) break json.loads.
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f]")
_BAD_ESCAPE_RE = re.compile(r'\\(?!["\\/bfnrtu])')
_TRAILING_COMMA_RE = re.compile(r",\s*([}\]])")


def strip_think(text: str) -> str:
    return _THINK_RE.sub("", text or "").strip()


def sanitize_json_fragment(fragment: str) -> str:
    """Remove control chars and fix common invalid backslash escapes from LLM output."""
    cleaned = _CONTROL_CHAR_RE.sub(" ", fragment)
    cleaned = _BAD_ESCAPE_RE.sub(r"\\\\", cleaned)
    cleaned = _TRAILING_COMMA_RE.sub(r"\1", cleaned)
    return cleaned


def _loads_json(fragment: str) -> dict[str, Any]:
    last_err: json.JSONDecodeError | None = None
    for candidate in (fragment, sanitize_json_fragment(fragment)):
        try:
            data = json.loads(candidate)
            if isinstance(data, dict):
                return data
        except json.JSONDecodeError as exc:
            last_err = exc
    if last_err is not None:
        raise last_err
    raise ValueError("Expected JSON object")


def extract_json_object(text: str) -> dict[str, Any]:
    """Parse outermost JSON object from LLM text; retry after sanitize on decode errors."""
    text = strip_think(text)
    start = text.find("{")
    end = text.rfind("}") + 1
    if start == -1 or end <= start:
        raise ValueError("No JSON object found in LLM output")
    return _loads_json(text[start:end])
