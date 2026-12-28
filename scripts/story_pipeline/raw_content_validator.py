#!/usr/bin/env python3
"""Multi-signal raw chapter content validator (P1-A, re-scoped).

Classifies extracted raw chapter TEXT into three tiers:
  VALID       — enough evidence it is real chapter content.
  INVALID     — strong evidence it is a challenge / interstitial / error page.
  SUSPICIOUS  — weak / ambiguous signals; keep but flag for review (never auto-reject).

Design principles (GPT P1-A approval + baseline verification finding):
- Do NOT reject legitimate chapters on a single phrase (e.g. "just a moment") or on
  length alone. Those are LOW-confidence signals. Real Cloudflare interstitials are
  SHORT and carry several co-occurring boilerplate phrases.
- Baseline reality: the 2,497 "suspicious" chapters are long prose containing the
  weak markers → they must classify VALID (0 false-reject).
- Pure / side-effect free / idempotent. No network, no DB.
- Forward-compatible: callers at the fetch site may pass `html` / `http_status` for
  stronger signals; text-only classification is the P1-A default.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

VALID = "valid"
INVALID = "invalid"
SUSPICIOUS = "suspicious"

# Length (meaningful chars) under which a single challenge phrase is decisive.
# Baseline finding: real challenge pages are < ~800 chars; legit chapters are longer.
SHORT_THRESHOLD = 800
# Length under which a lone weak marker (+ low prose) is worth flagging.
WEAK_SHORT_THRESHOLD = 300

# Strong challenge/interstitial fingerprints. These are specific enough that a single
# hit in a SHORT body is decisive, and 3+ hits are decisive at any length. A legitimate
# novel is extremely unlikely to contain several of these verbatim.
_STRONG_PATTERNS = [
    r"enable javascript and cookies to continue",
    r"performance\s*&\s*security by cloudflare",
    r"ddos protection by cloudflare",
    r"checking your (?:browser|connection) before",
    r"verify(?:ing)? you are human",
    r"completing the action below",
    r"\bray id:\s*[0-9a-f]{6,}",
    r"cf[-_]browser[-_]verification",
    r"attention required!?\s*\|?\s*cloudflare",
    r"please (?:enable cookies|turn javascript on)",
    r"one moment[\s—–-]+.{0,60}checking your connection",
    r"your browser will redirect to your requested content shortly",
    r"needs to review the security of your connection",
]

# Weak markers — can appear verbatim in legitimate prose/dialogue. Never decisive alone.
_WEAK_PATTERNS = [
    r"just a moment",
    r"checking your",
    r"enable javascript",
    r"attention required",
    r"access denied",
    r"\berror\s*4\d\d\b",
]

_STRONG_RE = [re.compile(p, re.IGNORECASE) for p in _STRONG_PATTERNS]
_WEAK_RE = [re.compile(p, re.IGNORECASE) for p in _WEAK_PATTERNS]
_ALPHA_RE = re.compile(r"[^\W\d_]", re.UNICODE)


@dataclass
class RawValidation:
    status: str
    reason: str = ""
    signals: list[str] = field(default_factory=list)

    @property
    def is_invalid(self) -> bool:
        return self.status == INVALID

    @property
    def should_store_downloaded(self) -> bool:
        """VALID and SUSPICIOUS content may be stored/downloaded; INVALID must not."""
        return self.status != INVALID


def _meaningful_length(text: str) -> int:
    return len(re.sub(r"\s+", " ", text).strip())


def _alpha_ratio(text: str) -> float:
    stripped = text.strip()
    if not stripped:
        return 0.0
    return sum(1 for ch in stripped if _ALPHA_RE.match(ch)) / len(stripped)


def validate_raw_content(
    text: str | None,
    *,
    source_code: str = "",
    min_chars: int = 80,
    html: str | None = None,
    http_status: int | None = None,
) -> RawValidation:
    """Classify raw chapter text. See module docstring for the tier semantics."""
    raw = text or ""
    length = _meaningful_length(raw)

    if length == 0:
        return RawValidation(INVALID, reason="empty", signals=["empty"])

    hay = re.sub(r"\s+", " ", raw).lower()
    strong_hits = [p.pattern for p in _STRONG_RE if p.search(hay)]
    weak_hits = [p.pattern for p in _WEAK_RE if p.search(hay)]
    signals: list[str] = []
    if strong_hits:
        signals.append(f"strong={len(strong_hits)}")
    if weak_hits:
        signals.append(f"weak={len(weak_hits)}")
    signals.append(f"len={length}")

    # Optional strong signals from the fetch site (forward-compatible).
    if http_status in (403, 429, 503):
        signals.append(f"http={http_status}")
        if strong_hits or length < SHORT_THRESHOLD:
            return RawValidation(
                INVALID,
                reason=f"http_{http_status}_challenge",
                signals=signals,
            )

    n_strong = len(strong_hits)

    # Overwhelming co-occurrence of challenge boilerplate — decisive at any length.
    if n_strong >= 3:
        return RawValidation(INVALID, reason="challenge_boilerplate", signals=signals)

    # A strong challenge phrase in a short body — decisive (challenge stub).
    if n_strong >= 1 and length < SHORT_THRESHOLD:
        return RawValidation(INVALID, reason="short_challenge", signals=signals)

    # 1–2 strong phrases but long prose — ambiguous; flag, do not reject.
    if n_strong >= 1:
        return RawValidation(
            SUSPICIOUS, reason="strong_marker_in_longform", signals=signals
        )

    # No strong signals. Weak markers never reject on their own.
    if weak_hits:
        if length < WEAK_SHORT_THRESHOLD and _alpha_ratio(raw) < 0.55:
            return RawValidation(
                SUSPICIOUS, reason="weak_marker_short_lowprose", signals=signals
            )
        return RawValidation(VALID, reason="weak_marker_longform", signals=signals)

    # No markers at all. Length alone (even < min_chars) is NOT a challenge signal.
    if length < min_chars:
        signals.append(f"below_min_chars={min_chars}")
        return RawValidation(VALID, reason="short_but_no_challenge", signals=signals)

    return RawValidation(VALID, reason="ok", signals=signals)


def is_valid_raw(text: str | None, **kwargs) -> bool:
    """Convenience: True when content may be stored as downloaded (VALID or SUSPICIOUS)."""
    return validate_raw_content(text, **kwargs).should_store_downloaded


# --- Challenge-TITLE detection (discovery admission) ---------------------------
# A story title captured from a challenge/interstitial page. Used to (a) skip creating
# a new story from a contaminated observation and (b) refuse to overwrite an existing
# good title. Deliberately HIGH-precision: only unambiguous challenge-page titles, NOT
# short titles or missing-author (CJK titles are legitimately short). "Just a moment"
# matches only as a near-exact standalone title (the Cloudflare page title), never as a
# substring of a real novel title like "Just a Moment, My Lord".
_CHALLENGE_TITLE_RE = [
    re.compile(p, re.IGNORECASE)
    for p in [
        r"checking your (?:browser|connection)",
        r"^\s*just a moment\s*(?:\.{2,}|…)?\s*$",
        r"attention required.*cloudflare",
        r"\benable javascript\b",
        r"one moment[\s—–-]+.{0,80}checking your connection",
        r"\bcf[-_]?ray\b",
        r"\bray id:\s*[0-9a-f]{6,}",
        r"verify(?:ing)? you are human",
        r"access denied",
        r"ddos protection by cloudflare",
        r"please (?:enable cookies|turn javascript on|wait)",
    ]
]


def looks_like_challenge_title(title: str | None) -> bool:
    """True when a story title was almost certainly captured from a challenge page."""
    t = re.sub(r"\s+", " ", (title or "")).strip()
    if not t:
        return False
    return any(p.search(t) for p in _CHALLENGE_TITLE_RE)


# --- Download policy (enforcement gate for the chapter-write chokepoint) --------

MODE_OFF = "off"
MODE_SHADOW = "shadow"
MODE_ENFORCE = "enforce"


@dataclass
class DownloadPolicy:
    """Outcome of applying the raw-validation policy to a pending chapter write.

    raw_text_content / is_downloaded are the values the caller should persist.
    When an INVALID result is enforced, raw_text_content is set to None so the
    repository's COALESCE keeps the previous good raw (last-good preservation) and
    is_downloaded is forced False so translate/polish never claims it.
    """

    raw_text_content: str | None
    is_downloaded: bool
    status: str
    reason: str
    enforced: bool
    log_line: str = ""


def _parse_sources(raw: str | None) -> set[str]:
    return {s.strip().lower() for s in (raw or "").replace(",", " ").split() if s.strip()}


def decide_download_policy(
    *,
    raw_text_content: str | None,
    is_downloaded: bool,
    source_code: str = "",
    mode: str = MODE_OFF,
    canary_sources: str | None = None,
    min_chars: int = 80,
) -> DownloadPolicy:
    """Apply the shadow/enforce validation policy to a pending chapter write.

    - mode=off      : no-op (returns inputs unchanged, no validation run).
    - mode=shadow   : validate + produce a log line, but DO NOT change the write.
    - mode=enforce  : block INVALID content (only for canary sources when a non-empty
                      canary list is configured and the source is known).

    Pure / side-effect free. The repository layer logs `log_line` and persists the
    returned raw_text_content / is_downloaded.
    """
    mode = (mode or MODE_OFF).strip().lower()
    if mode not in (MODE_SHADOW, MODE_ENFORCE):
        return DownloadPolicy(raw_text_content, is_downloaded, VALID, "disabled", False)

    # Only meaningful when there is new content and the write would mark it downloaded.
    if not raw_text_content or not is_downloaded:
        return DownloadPolicy(raw_text_content, is_downloaded, VALID, "no_new_download", False)

    v = validate_raw_content(raw_text_content, source_code=source_code, min_chars=min_chars)
    src = (source_code or "").lower()
    canary = _parse_sources(canary_sources)
    # In enforce mode, a non-empty canary list limits blocking to listed, KNOWN sources.
    # Unknown source (not passed) is never blocked — only shadow-logged.
    enforce_here = mode == MODE_ENFORCE and (not canary or (src and src in canary))

    log_line = (
        f"[RAW_VALIDATION] mode={mode} source={src or '?'} status={v.status} "
        f"reason={v.reason} signals={','.join(v.signals)} enforce={enforce_here}"
    )

    if v.status == INVALID and enforce_here:
        # Block: drop new content (COALESCE keeps last-good) and do not mark downloaded.
        return DownloadPolicy(None, False, v.status, v.reason, True, log_line)

    # Shadow, or non-blocking status: persist unchanged, just report.
    return DownloadPolicy(raw_text_content, is_downloaded, v.status, v.reason, False, log_line)
