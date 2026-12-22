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
    salvaged = salvage_translator_response(fragment)
    if salvaged is not None:
        return salvaged
    if last_err is not None:
        raise last_err
    raise ValueError("Expected JSON object")


def _decode_json_string_body(raw: str) -> str:
    try:
        return json.loads(f'"{raw}"')
    except json.JSONDecodeError:
        return raw.replace('\\"', '"').replace("\\n", "\n").replace("\\t", "\t")


def _read_loose_string_value(text: str, start: int) -> tuple[str | None, int]:
    """Read a JSON string value allowing unescaped interior quotes (LLM quirk)."""
    i = start
    chars: list[str] = []
    while i < len(text):
        ch = text[i]
        if ch == "\\" and i + 1 < len(text):
            chars.append(ch)
            chars.append(text[i + 1])
            i += 2
            continue
        if ch == '"':
            j = i + 1
            while j < len(text) and text[j] in " \n\r\t":
                j += 1
            if j < len(text) and text[j] in ",}]":
                return _decode_json_string_body("".join(chars)), j
            chars.append(ch)
            i += 1
            continue
        chars.append(ch)
        i += 1
    return None, start


def salvage_translator_response(text: str) -> dict[str, Any] | None:
    """Best-effort parse of translator JSON when strict json.loads fails."""
    text = strip_think(text)
    chunk_id_m = re.search(r'"chunk_id"\s*:\s*"([^"\\]+)"', text)
    lines: list[dict[str, str]] = []
    for m in re.finditer(r'"line_id"\s*:\s*"([^"\\]+)"\s*,\s*"text_vi"\s*:\s*"', text):
        body, _end = _read_loose_string_value(text, m.end())
        if body is not None:
            lines.append({"line_id": m.group(1), "text_vi": body})
    if not lines:
        return None
    out: dict[str, Any] = {
        "chunk_id": chunk_id_m.group(1) if chunk_id_m else "",
        "lines": lines,
        "translator_flags": [{"issue": "json_salvaged"}],
    }
    return out


def extract_json_object(text: str) -> dict[str, Any]:
    """Parse outermost JSON object from LLM text; retry after sanitize on decode errors."""
    text = strip_think(text)
    start = text.find("{")
    end = text.rfind("}") + 1
    if start == -1 or end <= start:
        raise ValueError("No JSON object found in LLM output")
    return _loads_json(text[start:end])
