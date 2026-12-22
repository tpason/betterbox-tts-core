#!/usr/bin/env python3
"""Per-source access policy for crawl / discovery / catalog inspection.

Read-only policy table. It records, per source and per operation, whether access
has been VERIFIED as permitted with an honestly-identified client. It never
authorises browser impersonation or any evasion of a bot restriction — a source
that denies an honest client is marked BLOCKED, not worked around.

Operations:
  - discovery          : fetching public ranking/listing pages
  - catalog_inspection : fetching a story's own catalog/TOC page (read-only)
  - chapter_download   : fetching chapter body text (writes raw into the pipeline)

Statuses (as agreed in the 2026-12-22 review):
  AVAILABLE    — verified accessible with an honest UA, operation permitted
  BLOCKED      — source refuses honest access (e.g. HTTP 403), do not retry/evade
  UNVERIFIED   — not yet checked for this operation
  MANUAL_ONLY  — only via a separately licensed / permitted method (not automated here)
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class AccessStatus(str, Enum):
    AVAILABLE = "AVAILABLE"
    BLOCKED = "BLOCKED"
    UNVERIFIED = "UNVERIFIED"
    MANUAL_ONLY = "MANUAL_ONLY"


@dataclass(frozen=True)
class SourcePolicy:
    source: str
    discovery: AccessStatus
    catalog_inspection: AccessStatus
    chapter_download: AccessStatus
    note: str = ""


# Baseline policy reflecting the 2026-12-22 read-only investigation.
# - royalroad: honest UA returns HTTP 403 on ranking + catalog + chapter paths; its
#   robots.txt also blocks AI agents from /fiction/*/chapter/. BLOCKED across the board;
#   DB records are preserved, the source is not removed.
# - docln: honest UA served HTTP 200 for discovery; robots `*` Allow:/ (honest UA not in
#   the blocked bot list). Content-Signal `ai-train=no` (respected: we do not train) and
#   `use=reference`, so chapter_download (full-text republish) stays MANUAL_ONLY pending a
#   policy decision. Catalog inspection (read-only) is AVAILABLE.
# - truyenfull: honest UA served HTTP 200 for discovery; robots blocks only /ajax,/api,
#   /cache_*,utm — no AI-specific block. Catalog inspection AVAILABLE; chapter_download
#   UNVERIFIED (source reuse/republish policy not yet confirmed).
SOURCE_ACCESS_POLICY: dict[str, SourcePolicy] = {
    "royalroad": SourcePolicy(
        "royalroad", AccessStatus.BLOCKED, AccessStatus.BLOCKED, AccessStatus.BLOCKED,
        "Honest UA -> HTTP 403; robots blocks AI agents from chapters. Deferred; records kept.",
    ),
    "docln": SourcePolicy(
        "docln", AccessStatus.AVAILABLE, AccessStatus.AVAILABLE, AccessStatus.MANUAL_ONLY,
        "robots Allow:/ for honest UA; Content-Signal ai-train=no (respected), use=reference.",
    ),
    "truyenfull_today": SourcePolicy(
        "truyenfull_today", AccessStatus.AVAILABLE, AccessStatus.AVAILABLE, AccessStatus.UNVERIFIED,
        "robots allows list/story pages for honest UA; chapter reuse policy unverified.",
    ),
}

_DEFAULT_POLICY = SourcePolicy(
    "default", AccessStatus.UNVERIFIED, AccessStatus.UNVERIFIED, AccessStatus.UNVERIFIED,
    "No verified policy yet; evaluate per source.",
)


def get_policy(source: str) -> SourcePolicy:
    return SOURCE_ACCESS_POLICY.get(source, _DEFAULT_POLICY)


def catalog_inspection_allowed(source: str) -> bool:
    return get_policy(source).catalog_inspection == AccessStatus.AVAILABLE


def chapter_download_allowed(source: str) -> bool:
    return get_policy(source).chapter_download == AccessStatus.AVAILABLE


def is_blocked_status_code(status_code: int | None) -> bool:
    """HTTP status codes that mean 'stop and mark BLOCKED' (access denied)."""
    return status_code in {401, 403, 451}


def mark_blocked_from_status(status_code: int | None) -> bool:
    """Whether an honest request that returned this status should flip a source to BLOCKED.

    Only true denial codes flip to BLOCKED. Transient throttling (429/5xx) does not —
    the caller should back off per Retry-After instead.
    """
    return is_blocked_status_code(status_code)
