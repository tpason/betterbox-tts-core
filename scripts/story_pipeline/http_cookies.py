#!/usr/bin/env python3
"""Load browser cookies for authenticated crawl probes (Fanqie, etc.)."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from requests import Session


def parse_cookie_header(header: str) -> dict[str, str]:
    cookies: dict[str, str] = {}
    for part in (header or "").split(";"):
        part = part.strip()
        if not part or "=" not in part:
            continue
        name, value = part.split("=", 1)
        cookies[name.strip()] = value.strip()
    return cookies


def _cookies_from_json_payload(payload: Any) -> dict[str, str]:
    cookies: dict[str, str] = {}
    if isinstance(payload, list):
        items = payload
    elif isinstance(payload, dict):
        items = payload.get("cookies") or payload.get("data") or []
    else:
        return cookies
    for item in items:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        value = str(item.get("value") or "")
        if name:
            cookies[name] = value
    return cookies


def load_cookie_jar(path: str | Path) -> dict[str, str]:
    """Load cookies from JSON export or Netscape cookie file."""
    file_path = Path(path)
    text = file_path.read_text(encoding="utf-8", errors="replace").strip()
    if not text:
        return {}

    if text.startswith("{") or text.startswith("["):
        return _cookies_from_json_payload(json.loads(text))

    cookies: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if "\t" in line:
            parts = line.split("\t")
            if len(parts) >= 7:
                cookies[parts[5]] = parts[6]
            continue
        if "=" in line:
            name, value = line.split("=", 1)
            cookies[name.strip()] = value.strip()
    return cookies


def apply_cookies(session: Session, cookies: dict[str, str], *, domain: str = "") -> None:
    for name, value in cookies.items():
        if domain:
            session.cookies.set(name, value, domain=domain)
        else:
            session.cookies.set(name, value)


def cookie_names(cookies: dict[str, str], limit: int = 8) -> str:
    names = sorted(cookies)
    if len(names) <= limit:
        return ", ".join(names)
    return ", ".join(names[:limit]) + f", ... (+{len(names) - limit})"


def looks_like_fanqie_cookie(cookies: dict[str, str]) -> bool:
    joined = " ".join(f"{k}={v}" for k, v in cookies.items()).lower()
    return bool(re.search(r"session|passport|sid|token|ttwid|msToken|odin_tt", joined))
