#!/usr/bin/env python3
"""Durable soft-voice pack — code-owned surfaces that bypass glossary overbroad filter.

Single source of truth for:
  - EN office title → VI replacements
  - known stiff calques → soft VI
  - blocking / warning detectors for soft genres
  - compact prompt rules injected into FAST polish profile

Do NOT put Manager/Director into story glossary wrong_translations expecting
auto-replace — is_overbroad_glossary_surface strips ASCII EN→VI pairs.
Expand soft_voice_surfaces.json instead.
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

# Candidate-runner-only hook. None means normal production behavior and zero I/O.
_GOLDEN_STAGE_OBSERVER = None


def set_golden_stage_observer(observer):
    global _GOLDEN_STAGE_OBSERVER
    _GOLDEN_STAGE_OBSERVER = observer

_PACK_PATH = Path(__file__).resolve().parents[2] / "story_data" / "seed_glossaries" / "soft_voice_surfaces.json"
_DOCLN_REF_PATH = (
    Path(__file__).resolve().parents[2]
    / "story_data"
    / "seed_glossaries"
    / "regressor_docln_style_reference.json"
)

_EN_OFFICE_TITLE_RE = re.compile(
    r"\b(?:Deputy\s+Manager|Section\s+Chief|Phó\s+Manager|"
    r"Manager|Director|Chief)\b",
    re.IGNORECASE,
)

_DEFAULT_GENRES = frozenset({
    "korean_cultivation",
    "korean_cultivation_regressor",
    "western_fantasy",
    "xuyen_khong",
    "he_thong",
    "tien_hiep",
    "huyen_huyen",
    "do_thi",
})


def _compile_flags(flags: str) -> int:
    out = 0
    if "i" in (flags or "").lower():
        out |= re.IGNORECASE
    return out


@lru_cache(maxsize=1)
def load_docln_style_reference() -> dict[str, Any]:
    """Curated DocLN-style reference for Regressor (terms/arcs/prompt rules)."""
    if not _DOCLN_REF_PATH.is_file():
        return {}
    try:
        return json.loads(_DOCLN_REF_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


@lru_cache(maxsize=1)
def load_soft_voice_pack() -> dict[str, Any]:
    if not _PACK_PATH.is_file():
        return {
            "genres": list(_DEFAULT_GENRES),
            "title_fixes": [],
            "surface_fixes": [],
            "blocking_patterns": [],
            "style_warning_patterns": [],
            "prompt_rules_vi": [],
        }
    return json.loads(_PACK_PATH.read_text(encoding="utf-8"))


def soft_voice_genres() -> frozenset[str]:
    pack = load_soft_voice_pack()
    genres = pack.get("genres") or list(_DEFAULT_GENRES)
    return frozenset(str(g).strip() for g in genres if str(g).strip())


def genre_uses_soft_voice(genre: str) -> bool:
    parts = {p.strip() for p in (genre or "").strip().lower().split(",") if p.strip()}
    return bool(parts & soft_voice_genres())


def _iter_prompt_rule_items() -> list[Any]:
    """Soft-voice pack rules + DocLN reference rules (reference last = accent)."""
    items: list[Any] = list(load_soft_voice_pack().get("prompt_rules_vi") or [])
    ref = load_docln_style_reference()
    if ref:
        items.extend(ref.get("prompt_rules_vi") or [])
    return items


def soft_prompt_rules_block(genre: str = "") -> str:
    """Compact rules for FAST profile / novel polisher genre_note.

    Rules may be plain strings (all soft genres) or objects:
      {"text": "...", "genres": ["korean_cultivation", ...]}
    Genre-gated rules are omitted when genre does not match (or is empty).
    Also merges ``regressor_docln_style_reference.json`` prompt rules.
    """
    genre_parts = {p.strip() for p in (genre or "").strip().lower().split(",") if p.strip()}
    rules_out: list[str] = []
    seen: set[str] = set()
    for item in _iter_prompt_rule_items():
        if isinstance(item, str):
            text = item.strip()
            only_genres = None
        elif isinstance(item, dict):
            text = str(item.get("text") or item.get("rule") or "").strip()
            only_genres = item.get("genres")
        else:
            continue
        if not text or text in seen:
            continue
        if only_genres:
            allowed = {str(g).strip().lower() for g in only_genres if str(g).strip()}
            if allowed and not (genre_parts & allowed):
                continue
        seen.add(text)
        rules_out.append(text)
    if not rules_out:
        return ""
    return "Soft-voice (bắt buộc):\n" + "\n".join(f"- {r}" for r in rules_out)


def detect_en_office_titles(text: str) -> list[str]:
    if not text:
        return []
    found: list[str] = []
    seen: set[str] = set()
    for m in _EN_OFFICE_TITLE_RE.finditer(text):
        term = m.group(0)
        key = term.casefold()
        if key not in seen:
            seen.add(key)
            found.append(term)
    return found


def _pattern_labels(text: str, key: str, *, genre: str = "") -> list[str]:
    if not text:
        return []
    genre_parts = {p.strip() for p in (genre or "").strip().lower().split(",") if p.strip()}
    found: list[str] = []
    for item in load_soft_voice_pack().get(key) or []:
        pat = str(item.get("pattern") or "")
        label = str(item.get("label") or item.get("id") or pat)
        if not pat:
            continue
        only_genres = item.get("genres")
        if only_genres:
            allowed = {str(g).strip().lower() for g in only_genres if str(g).strip()}
            if allowed and not (genre_parts & allowed):
                continue
        if re.search(pat, text, flags=_compile_flags(str(item.get("flags") or ""))):
            found.append(label)
    return found


def detect_stiff_calques(text: str, genre: str = "") -> list[str]:
    return _pattern_labels(text, "blocking_patterns", genre=genre)


def detect_stiff_style(text: str, genre: str = "") -> list[str]:
    labels = _pattern_labels(text, "style_warning_patterns", genre=genre)
    # Rough-pronoun overuse is computed (not only regex pack) for korean cultivation.
    genre_parts = {p.strip() for p in (genre or "").strip().lower().split(",") if p.strip()}
    if genre_parts & {
        "korean_cultivation",
        "korean_cultivation_regressor",
    }:
        may_n, tao_n = count_rough_pronouns(text)
        # High density almost always means friend/mentor mis-register, not true street talk.
        if may_n + tao_n >= 12:
            labels.append(f"mày/tao overuse:{may_n + tao_n}")
        if re.search(r"\bMày\s+mày\b|\bmày\s+mày\b|\bTao\s+tao\b|\btao\s+tao\b", text or ""):
            labels.append("mày/tao duplicate artifact")
    return labels


# EN-shaped VI that reads dry even when glossary terms are correct.
# Note: do NOT blanket-flag natural VI ("không phải là", single "Đúng vậy") —
# overuse / stiff frames only (see detect_dung_vay_overuse + mop below).
#
# MLVP v1: duoc_thuc_hien / dung_cach are NOT bare \b matches — only frames the
# deterministic mop can safely fix (see apply_reading_voice_calque_fixes).
# Word-ish boundaries — do NOT use bare "pháp" (matches "Biện pháp" / legal prose).
_TECHNIQUE_WORD_RE = re.compile(
    r"(?<!\w)(?:võ|chiêu|đòn(?:\s+kiếm|\s+đánh)?|kiếm(?:\s*pháp)?|thức|"
    r"công\s*pháp|kiếm\s*pháp|tuyệt\s*kỹ|thuật|động\s*tác|chiêu\s*thức)(?!\w)",
    re.I,
)
_DUOC_THUC_HIEN_RE = re.compile(r"\bđược thực hiện\b", re.I)
_DUNG_CACH_FRAME_RES: list[re.Pattern[str]] = [
    re.compile(r"\blái xe đúng cách\b", re.I),
    re.compile(r"\btruyền đạt đúng cách\b", re.I),
    re.compile(r"không thể.{0,40}đúng cách", re.I),
]

_STIFF_PROSE_RES: list[tuple[str, re.Pattern[str]]] = [
    ("viec_x_khong_phai", re.compile(r"Việc\s+.{8,80}\s+không phải là (?:điều|việc)", re.I)),
    ("dieu_do_khong_phai", re.compile(r"Điều đó không phải là (?:điều|việc) dễ", re.I)),
    ("mot_cach_adj", re.compile(r"\bmột cách\s+(?:rõ ràng|an toàn|nhẹ nhàng|liên tục|kỳ lạ|chính xác|hoàn hảo)\b")),
    ("toi_tu_hoi_lieu", re.compile(r"Tôi tự hỏi liệu mình có thể", re.I)),
    ("khien_dau_oc", re.compile(r"khiến đầu óc choáng váng", re.I)),
    ("dac_biet_khi_ket_hop", re.compile(r"đặc biệt khi kết hợp với việc", re.I)),
    ("workshop_leak", re.compile(r"\bworkshop\b", re.I)),
    ("lai_xe_dung_cach", re.compile(r"\blái xe đúng cách\b", re.I)),
    ("quan_he_noi_bo", re.compile(r"\bquan hệ nội bộ\b", re.I)),
    ("vua_moi_dang", re.compile(r"vừa\s+mới\s+đang", re.I)),
]


def _split_sentences_vi(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?…。！？])\s+|\n+", text or "")
    return [p.strip() for p in parts if p and p.strip()]


def _has_technique_duoc_thuc_hien(text: str) -> bool:
    """True when 'được thực hiện' appears in a technique/combat sentence."""
    for sent in _split_sentences_vi(text):
        if _DUOC_THUC_HIEN_RE.search(sent) and _TECHNIQUE_WORD_RE.search(sent):
            return True
    return False


def _has_dung_cach_frame(text: str) -> bool:
    return any(pat.search(text or "") for pat in _DUNG_CACH_FRAME_RES)


def detect_dung_vay_overuse(text: str, genre: str = "", *, threshold: int = 4) -> list[str]:
    """Dry acknowledgement calque — 'Đúng vậy' overuse reads like EN 'That's right'."""
    if not text or not genre_uses_soft_voice(genre):
        return []
    n = len(re.findall(r"\bĐúng vậy\b", text))
    if n >= threshold:
        return [f"overuse:{n}"]
    return []


def detect_stiff_prose(text: str, genre: str = "") -> list[str]:
    """Reading-voice stiffness: EN calque syntax / dry exposition (not glossary terms)."""
    if not text or not genre_uses_soft_voice(genre):
        return []
    labels = _pattern_labels(text, "reading_voice_patterns", genre=genre)
    for label, pat in _STIFF_PROSE_RES:
        if pat.search(text) and label not in labels:
            labels.append(label)
    # Narrow frames only (detect↔mop aligned; safe bureaucratic VI not flagged).
    if _has_technique_duoc_thuc_hien(text) and "duoc_thuc_hien" not in labels:
        labels.append("duoc_thuc_hien")
    if _has_dung_cach_frame(text) and "dung_cach" not in labels:
        labels.append("dung_cach")
    return labels


def detect_dry_rhythm(text: str, genre: str = "") -> list[str]:
    """Low break density / long paragraphs — hard to read aloud."""
    if not text or not genre_uses_soft_voice(genre):
        return []
    body = text.strip()
    if len(body) < 1200:
        return []
    m = reading_voice_metrics(body)
    labels: list[str] = []
    if m["nl_per_1k"] < 12.0:
        labels.append(f"low_breaks:{m['nl_per_1k']:.1f}/1k")
    if m["para_count"] >= 4 and m["avg_para_len"] >= 280:
        labels.append(f"long_paras:{m['avg_para_len']:.0f}")
    # sparse_quotes is tuned for cultivation DocLN density; EN isekai / western
    # often has longer narrative stretches and must not block save.
    genre_parts = {p.strip() for p in (genre or "").lower().split(",") if p.strip()}
    if genre_parts & {"korean_cultivation", "korean_cultivation_regressor"}:
        if len(body) >= 4000 and m["quote_per_1k"] < 1.2:
            labels.append(f"sparse_quotes:{m['quote_hits']}")
    # EN isekai / western exposition often has long sentences by design — do not
    # SAVE-block (Soldier ch15 remake loop). Still mop breaks for low_breaks.
    if m["avg_sent_len"] >= 95 and m["chars"] >= 2000:
        if not (
            genre_parts
            & {"xuyen_khong", "western_fantasy", "do_thi", "lang_man", "he_thong"}
        ):
            labels.append(f"long_sentences:{m['avg_sent_len']:.0f}")
    return labels


def reading_voice_metrics(text: str) -> dict[str, float | int]:
    """Measurable reading-voice / rhythm stats for polish QA."""
    body = (text or "").strip()
    chars = len(body)
    if not chars:
        return {
            "chars": 0,
            "nl_per_1k": 0.0,
            "avg_para_len": 0.0,
            "para_count": 0,
            "quote_hits": 0,
            "quote_per_1k": 0.0,
            "avg_sent_len": 0.0,
            "short_line_per_1k": 0.0,
        }
    paras = [p.strip() for p in re.split(r"\n{2,}", body) if p.strip()]
    lines = [ln.strip() for ln in body.splitlines() if ln.strip()]
    short_lines = sum(1 for ln in lines if 1 <= len(ln) <= 48)
    quote_hits = len(re.findall(r'[\"“‘\'].{4,120}[\"”’\']', body))
    # Sentence-ish splits on .!?… while keeping Vietnamese ellipsis as pause
    sents = [s.strip() for s in re.split(r"(?<=[.!?…])\s+", body) if s.strip()]
    avg_sent = (sum(len(s) for s in sents) / len(sents)) if sents else float(chars)
    avg_para = (sum(len(p) for p in paras) / len(paras)) if paras else float(chars)
    return {
        "chars": chars,
        "nl_per_1k": round(body.count("\n") * 1000 / chars, 2),
        "avg_para_len": round(avg_para, 1),
        "para_count": len(paras),
        "quote_hits": quote_hits,
        "quote_per_1k": round(quote_hits * 1000 / chars, 2),
        "avg_sent_len": round(avg_sent, 1),
        "short_line_per_1k": round(short_lines * 1000 / chars, 2),
    }


# Paired speech quotes (straight or curly). Used to un-glue multi-turn lines.
_DIALOGUE_SPAN_RE = re.compile(r'[“"]([^”"]{1,}?)[”"]')


def split_adjacent_dialogue_turns(text: str) -> tuple[str, int]:
    """Split consecutive dialogue turns that the model glued onto one line.

    Line-based ``structure_drift:dialogue_lines`` under-counts when VI puts
    ``"A," anh nói. "B," …`` on a single line while EN had two dialogue lines.
    """
    if not text:
        return text or "", 0
    n = 0
    out_lines: list[str] = []
    for line in text.splitlines(keepends=True):
        eol = "\n" if line.endswith("\n") else ""
        body = line[:-1] if eol else line
        spans = list(_DIALOGUE_SPAN_RE.finditer(body))
        if len(spans) < 2:
            out_lines.append(line)
            continue
        parts: list[str] = []
        last = 0
        for i, m in enumerate(spans):
            if i == 0:
                parts.append(body[last : m.end()])
                last = m.end()
                continue
            between = body[last : m.start()]
            parts.append(between.rstrip())
            parts.append("\n")
            parts.append(body[m.start() : m.end()])
            last = m.end()
            n += 1
        parts.append(body[last:])
        out_lines.append("".join(parts) + eol)
    return "".join(out_lines), n


def apply_reading_rhythm_breaks(
    text: str,
    *,
    genre: str = "",
    min_para: int = 180,
    max_splits: int = 24,
    target_nl_per_1k: float = 12.0,
) -> tuple[str, dict[str, str]]:
    """Deterministic paragraph breaks to soften dry reading rhythm (soft genres only)."""
    if not text or not genre_uses_soft_voice(genre):
        return text or "", {}
    if not detect_dry_rhythm(text, genre=genre):
        return text, {}

    def _split_once(src: str, floor: int) -> tuple[str, int]:
        parts = re.split(r"(\n{2,})", src)
        out: list[str] = []
        splits = 0
        for i, p in enumerate(parts):
            if i % 2 == 1 or len(p) < floor or splits >= max_splits:
                out.append(p)
                continue
            mid = len(p) // 2
            window = p[max(0, mid - 160) : mid + 160]
            m = re.search(r'[.!?]["”\']?\s+|;\s+|,\s+(?=và |nhưng |nhưng mà |nên |vì )', window)
            if not m:
                out.append(p)
                continue
            cut = max(0, mid - 160) + m.end()
            left, right = p[:cut].rstrip(), p[cut:].lstrip()
            if len(left) < 60 or len(right) < 60:
                out.append(p)
                continue
            out.append(left + "\n\n" + right)
            splits += 1
        return "".join(out), splits

    out = text
    total = 0
    floor = min_para
    for _ in range(10):
        m = reading_voice_metrics(out)
        if float(m["nl_per_1k"]) >= target_nl_per_1k and not detect_dry_rhythm(out, genre=genre):
            break
        out2, n = _split_once(out, floor)
        if n == 0:
            floor = max(120, floor - 30)
            out2, n = _split_once(out, floor)
            if n == 0:
                break
        out = out2
        total += n
    if total == 0 or out == text:
        return text, {}
    return out, {"reading_rhythm_breaks": f"×{total}"}


_EYEBROW_MAY_RE = re.compile(
    r"(?:nhíu|cau|nhướng|chu|nhăn|đan|lông|đôi|hai)\s+mày|mày\s+(?:mắt|liễu)",
    re.IGNORECASE,
)
_ROUGH_MAY_RE = re.compile(r"(?<!\w)mày(?!\w)", re.IGNORECASE)
_ROUGH_TAO_RE = re.compile(r"(?<!\w)tao(?!\w)", re.IGNORECASE)


def count_rough_pronouns(text: str) -> tuple[int, int]:
    """Count pronoun mày/tao, excluding eyebrow compounds (nhíu mày, …)."""
    if not text:
        return 0, 0
    masked = _EYEBROW_MAY_RE.sub("〈EYE〉", text)
    return len(_ROUGH_MAY_RE.findall(masked)), len(_ROUGH_TAO_RE.findall(masked))


_ROUGH_DUP_FIXES: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\bMày\s+mày\b"), "Mày"),
    (re.compile(r"\bmày\s+mày\b"), "mày"),
    (re.compile(r"\bTao\s+tao\b"), "Tao"),
    (re.compile(r"\btao\s+tao\b"), "tao"),
]


def apply_rough_pronoun_artifact_fixes(text: str) -> tuple[str, dict[str, str]]:
    """Deterministic mop for duplicated mày/tao artifacts only."""
    if not text:
        return text, {}
    out = text
    corr: dict[str, str] = {}
    for pat, repl in _ROUGH_DUP_FIXES:
        if pat.search(out):
            out2, n = pat.subn(repl, out)
            if n:
                corr[pat.pattern] = f"{repl}×{n}"
                out = out2
    return out, corr


def apply_en_office_title_fixes(text: str) -> tuple[str, dict[str, str]]:
    if not text:
        return text, {}
    corrections: dict[str, str] = {}
    out = text
    items = list(load_soft_voice_pack().get("title_fixes") or [])
    # Longest-first so "Section Chief" / "Chief Oh" win over bare "Chief".
    items.sort(key=lambda x: len(str(x.get("from") or "")), reverse=True)
    for item in items:
        surface = str(item.get("from") or "").strip()
        replacement = str(item.get("to") or "").strip()
        if not surface or not replacement:
            continue
        pat = re.compile(rf"(?<![A-Za-z0-9_]){re.escape(surface)}(?![A-Za-z0-9_])", re.IGNORECASE)
        if pat.search(out):
            out = pat.sub(replacement, out)
            corrections[surface] = replacement
    return out, corrections


def _merged_surface_fix_items(genre: str = "") -> list[dict[str, Any]]:
    """Pack surface_fixes + DocLN stiff_openers (cultivation genres only)."""
    items: list[dict[str, Any]] = list(load_soft_voice_pack().get("surface_fixes") or [])
    genre_parts = {p.strip() for p in (genre or "").strip().lower().split(",") if p.strip()}
    if genre_parts & {"korean_cultivation", "korean_cultivation_regressor"}:
        seen = {str(i.get("from") or "").casefold() for i in items}
        for row in load_docln_style_reference().get("stiff_openers") or []:
            if not isinstance(row, dict):
                continue
            fr = str(row.get("from") or "").strip()
            to = str(row.get("to") or "").strip()
            if not fr or not to or fr.casefold() in seen:
                continue
            items.append(
                {
                    "from": fr,
                    "to": to,
                    "genres": ["korean_cultivation", "korean_cultivation_regressor"],
                }
            )
            seen.add(fr.casefold())
    return items


def apply_soft_surface_fixes(
    text: str,
    *,
    genre: str = "",
    story_id: str = "",
) -> tuple[str, dict[str, str]]:
    """Apply surface fixes. Items may set ``genres`` and/or ``story_ids``.

    ``story_ids`` (Codex): story-specific mop must not run on other stories.
    When an item lists ``story_ids``, it applies only if ``story_id`` matches.
    """
    if not text:
        return text, {}
    genre_parts = {p.strip() for p in (genre or "").strip().lower().split(",") if p.strip()}
    sid = (story_id or "").strip().lower()
    corrections: dict[str, str] = {}
    out = text
    items = _merged_surface_fix_items(genre)
    items.sort(key=lambda x: len(str(x.get("from") or "")), reverse=True)
    for item in items:
        surface = str(item.get("from") or "").strip()
        replacement = str(item.get("to") or "").strip()
        if not surface or not replacement or surface == replacement:
            continue
        only_stories = item.get("story_ids")
        if only_stories:
            allowed_ids = {str(s).strip().lower() for s in only_stories if str(s).strip()}
            if not sid or sid not in allowed_ids:
                continue
        only_genres = item.get("genres")
        if only_genres:
            allowed = {str(g).strip().lower() for g in only_genres if str(g).strip()}
            if allowed and not (genre_parts & allowed):
                continue
        # Avoid "Hưởng Có"→"Hưởng Cốc" rewriting existing "Hưởng Cốc" into "Hưởng Cốcc…"
        if replacement.casefold().startswith(surface.casefold()) and len(replacement) > len(surface):
            rest = re.escape(replacement[len(surface) :])
            pat = re.compile(re.escape(surface) + rf"(?!{rest})", re.IGNORECASE)
        else:
            pat = re.compile(re.escape(surface), re.IGNORECASE)
        if pat.search(out):
            out2, n = pat.subn(replacement, out)
            if n:
                out = out2
                corrections[surface] = replacement
    return out, corrections


# Double-quoted paragraph that reads as first-person inner monologue (not dialogue).
_DQ_PARA_RE = re.compile(
    r'^[ \t]*["“](.+?)["”][ \t]*$',
    re.MULTILINE | re.DOTALL,
)
_INNER_FIRST_RE = re.compile(r"(?<!\w)(tôi|mình)(?!\w)", re.IGNORECASE)
_DIALOGUE_ADDRESS_RE = re.compile(
    r"^\s*(?:này|ê|ôi|ủa|ạ|ơi)|"
    r"\b(?:anh|em|cậu|chị|ông|bà|ngài)\s+[A-ZÀ-Ỵ]"
    r"|\b(?:Phó quản lý|Trưởng phòng|Giám đốc|Trợ lý)\b",
    re.IGNORECASE,
)
_INNER_MARKERS_RE = re.compile(
    r"\b(?:nên|phải|đã|sẽ|không thể|không khỏi|thường thì|"
    r"bây giờ khi|đã hồi quy|kiếp trước|trong các tiểu thuyết)\b",
    re.IGNORECASE,
)


def _looks_like_inner_monologue(body: str) -> bool:
    body = (body or "").strip()
    if len(body) < 12 or len(body) > 420:
        return False
    if not _INNER_FIRST_RE.search(body):
        return False
    if _DIALOGUE_ADDRESS_RE.search(body):
        return False
    # Prefer thought/planning markers; also allow rhetorical first-person alone.
    if _INNER_MARKERS_RE.search(body):
        return True
    return body.endswith("?") or body.endswith("？")


def detect_monologue_misquotes(text: str) -> list[str]:
    """Paragraphs wrapped in dialogue quotes that are likely inner thoughts."""
    if not text:
        return []
    hits: list[str] = []
    for m in _DQ_PARA_RE.finditer(text):
        body = m.group(1).strip()
        if _looks_like_inner_monologue(body):
            preview = body[:48] + ("…" if len(body) > 48 else "")
            hits.append(preview)
    return hits


def apply_monologue_quote_fixes(text: str, *, genre: str = "") -> tuple[str, dict[str, str]]:
    """Convert misquoted inner thoughts \"…\" → '…' (cultivation genres only).

    EN isekai / western dialogue uses first-person + \"…\" heavily; applying this
    mop there breaks quote pairs and can trip dry_rhythm / save gate.
    """
    if not text:
        return text or "", {}
    genre_parts = {p.strip() for p in (genre or "").lower().split(",") if p.strip()}
    if not (genre_parts & {"korean_cultivation", "korean_cultivation_regressor"}):
        return text, {}
    n_fix = 0

    def _repl(m: re.Match[str]) -> str:
        nonlocal n_fix
        body = m.group(1).strip()
        if not _looks_like_inner_monologue(body):
            return m.group(0)
        n_fix += 1
        return f"'{body}'"

    out = _DQ_PARA_RE.sub(_repl, text)
    if not n_fix:
        return text, {}
    return out, {"monologue_quotes": f"×{n_fix}"}


def _mop_soft_voice_universal_calques(text: str, genre: str) -> tuple[str, dict[str, str]]:
    """Calques the detector flags on every soft-voice genre.

    ``detect_stiff_prose`` runs for western_fantasy / LitRPG too. Leaving the
    mop korean-only burned a full remake (Blessed ch37 ``viec_x_khong_phai``,
    Sky ch3 ``dung_cach``) after the stiff-retry LLM rewrote the same frame.
    """
    if not text or not genre_uses_soft_voice(genre):
        return text or "", {}
    out = text
    corr: dict[str, str] = {}

    if re.search(r"\blái xe đúng cách\b", out, flags=re.I):
        out, n = re.subn(r"\blái xe đúng cách\b", "lái xe kiểu gì", out, flags=re.I)
        if n:
            corr["lái xe đúng cách"] = "lái xe kiểu gì"
    if re.search(r"\btruyền đạt đúng cách\b", out, flags=re.I):
        out, n = re.subn(r"\btruyền đạt đúng cách\b", "truyền đạt rõ", out, flags=re.I)
        if n:
            corr["truyền đạt đúng cách"] = "truyền đạt rõ"
    # "properly" frame. "cho đúng" keeps the verb (tu luyện / làm) intact;
    # "cho rõ" was only right for truyền đạt, which is already rewritten above.
    if re.search(r"không thể(.{0,40})đúng cách", out, flags=re.I):
        out2, n = re.subn(
            r"không thể(.{0,40})đúng cách",
            r"không thể\1cho đúng",
            out,
            flags=re.I,
        )
        if n and out2 != out:
            corr["không thể … đúng cách"] = "không thể … cho đúng"
            out = out2
    if re.search(r"\bkhông phải là (?:điều|việc)\b", out, flags=re.I):
        out, n = re.subn(
            r"\bkhông phải là (điều|việc)\b", r"không phải \1", out, flags=re.I
        )
        if n:
            corr["không phải là điều/việc"] = "không phải …"
    return out, corr


def apply_reading_voice_calque_fixes(
    text: str,
    *,
    genre: str = "",
) -> tuple[str, dict[str, str]]:
    """Deterministic mop for reading-voice calques that detectors block.

    Keeps detect↔fix aligned so QUALITY_BLOCK_READING_VOICE does not fail
    on surfaces we already know how to rewrite without an LLM.

    Universal soft-voice frames run for every soft genre. Cultivation-only
    frames (workshop, technique, vừa mới đang) stay on korean_cultivation*.
    """
    if not text:
        return text or "", {}
    out, corr = _mop_soft_voice_universal_calques(text, genre)
    genre_parts = {p.strip() for p in (genre or "").strip().lower().split(",") if p.strip()}
    if not (
        genre_parts
        & {
            "korean_cultivation",
            "korean_cultivation_regressor",
        }
    ):
        return out, corr

    # "were just on our way" / progressive calque
    if re.search(r"vừa\s+mới\s+đang", out, flags=re.I):
        out, n = re.subn(r"vừa\s+mới\s+đang", "đang", out, flags=re.I)
        if n:
            corr["vừa mới đang"] = "đang"

    # EN office loanword — keep meaning, drop English token (avoid "buổi buổi …")
    if re.search(r"\bworkshop\b", out, flags=re.I):
        out2 = re.sub(r"\bbuổi\s+workshop\b", "buổi tập huấn", out, flags=re.I)
        out2 = re.sub(r"\bđi\s+workshop\b", "đi tập huấn", out2, flags=re.I)
        out2 = re.sub(r"\bworkshop\b", "buổi tập huấn", out2, flags=re.I)
        out2 = re.sub(r"buổi\s+buổi tập huấn", "buổi tập huấn", out2, flags=re.I)
        if out2 != out:
            corr["workshop"] = "buổi tập huấn / đi tập huấn"
            out = out2

    # Technique-frame "được thực hiện" → luyện/thi triển (must clear duoc_thuc_hien)
    # Only rewrite hits with a technique word in the preceding ~40 chars (safe
    # bureaucratic "đã được thực hiện" left untouched).
    if _DUOC_THUC_HIEN_RE.search(out):
        pieces: list[str] = []
        last = 0
        n_tech = 0
        for m in _DUOC_THUC_HIEN_RE.finditer(out):
            window = out[max(0, m.start() - 48) : m.start()]
            pieces.append(out[last : m.start()])
            if _TECHNIQUE_WORD_RE.search(window) or _TECHNIQUE_WORD_RE.search(
                out[m.end() : m.end() + 24]
            ):
                # Prefer "đã luyện" when preceded by "đã "
                prefix = out[max(0, m.start() - 4) : m.start()]
                if re.search(r"đã\s*$", prefix, flags=re.I):
                    # drop the "đã " already in text before match? match is "được thực hiện"
                    # so "đã được thực hiện" → keep "đã" + "luyện"
                    pieces.append("luyện")
                else:
                    pieces.append("được thi triển")
                n_tech += 1
            else:
                pieces.append(m.group(0))
            last = m.end()
        pieces.append(out[last:])
        if n_tech:
            out = "".join(pieces)
            # Normalize "đã đã luyện" / "đã luyện" from "đã được thực hiện"
            out = re.sub(r"đã\s+luyện", "đã luyện", out, flags=re.I)
            corr["được thực hiện (technique)"] = "đã luyện / được thi triển"

    # Nepotism calque
    if re.search(r"\bquan hệ nội bộ\b", out, flags=re.I):
        out, n = re.subn(r"\bquan hệ nội bộ\b", "quan hệ", out, flags=re.I)
        if n:
            corr["quan hệ nội bộ"] = "quan hệ"

    return out, corr


_QUOTE_ONLY_RE = re.compile(r'^\s*["“”]\s*$')
_LEAD_QUOTE_RE = re.compile(r'^(\s*)(["“”])(\s+)(.*)$')
# Adverbs the style warning already names, plus the Blessed ch86/114 leftovers.
_MOT_CACH_DROP_RE = re.compile(
    r"\bmột cách\s+(?:rõ ràng|an toàn|nhẹ nhàng|trống rỗng|liên tục|kỳ lạ|"
    r"vô cớ|đặc biệt|hoàn hảo|chính xác|hợp lý|thô bạo|dữ dội|vô tội|vô thức|"
    r"bạo lực|sắc sảo|sâu sắc|đánh giá)\b",
    re.I,
)


def repair_split_quote_lines(text: str) -> tuple[str, int]:
    """Pull a wrapped closing quote back onto the previous line.

    A line that is only ``"`` or that starts with ``" `` is the format-drift
    warning (Blessed ch83/115/121), not a new speech turn.
    """
    if not text:
        return text or "", 0
    lines = text.splitlines()
    out: list[str] = []
    n = 0
    for line in lines:
        if _QUOTE_ONLY_RE.match(line):
            n += 1
            continue
        m = _LEAD_QUOTE_RE.match(line)
        if m and out:
            idx = len(out) - 1
            while idx >= 0 and not out[idx].strip():
                idx -= 1
            if idx >= 0:
                out[idx] = out[idx].rstrip() + m.group(2)
                rest = m.group(4)
                n += 1
                if rest:
                    out.append(rest)
                continue
        out.append(line)
    return "\n".join(out), n


def apply_audiobook_surface_mops(text: str, *, genre: str = "") -> tuple[str, dict[str, str]]:
    """Drop stiff 'một cách' frames. Game slang (MP, Dungeon, Boss, loot) stays."""
    if not text:
        return text or "", {}
    out = text
    corr: dict[str, str] = {}
    if genre_uses_soft_voice(genre):
        # split max 2 keeps two-word tails: "một cách sâu sắc" → "sâu sắc".
        out2, n = _MOT_CACH_DROP_RE.subn(lambda m: m.group(0).split(None, 2)[-1], out)
        if n and out2 != out:
            corr["một cách + tính từ"] = f"×{n}"
            out = out2
    return out, corr


def apply_post_polish_deterministic_fixes(
    text: str,
    *,
    genre: str = "",
    profile: str = "",
    story_id: str = "",
) -> tuple[str, dict[str, str]]:
    """Mandatory post-LLM soft + golden layer. Returns (text, corrections).

    Golden auto-fixes only run for korean_cultivation / korean_cultivation_regressor
    (or an explicit profile in that set) — never rewrite unrelated stories.
    Story-scoped soft surfaces require ``story_id`` (Codex).
    """
    out, corr = apply_en_office_title_fixes(text)
    out2, corr2 = apply_soft_surface_fixes(out, genre=genre, story_id=story_id)
    corr.update(corr2)
    out_c, corr_c = apply_reading_voice_calque_fixes(out2, genre=genre)
    corr.update(corr_c)
    out3, corr3 = apply_rough_pronoun_artifact_fixes(out_c)
    corr.update(corr3)
    out4, corr4 = apply_monologue_quote_fixes(out3, genre=genre)
    corr.update(corr4)
    out4b, n_dlg = split_adjacent_dialogue_turns(out4)
    if n_dlg:
        corr["adjacent_dialogue_splits"] = f"×{n_dlg}"
    out5, corr5 = apply_reading_rhythm_breaks(out4b, genre=genre)
    corr.update(corr5)
    out2 = out5
    # "That's right" / Đúng vậy overuse — all soft genres (Soldier ch35 SAVE block)
    if genre_uses_soft_voice(genre):
        matches = list(re.finditer(r"\bĐúng vậy\b", out2, flags=re.IGNORECASE))
        if len(matches) >= 3:
            alts = ("Ừ", "Đúng", "Phải", "Ừ nhỉ")
            parts: list[str] = []
            last = 0
            for i, m in enumerate(matches):
                parts.append(out2[last : m.start()])
                parts.append(m.group(0) if i == 0 else alts[(i - 1) % len(alts)])
                last = m.end()
            parts.append(out2[last:])
            out2 = "".join(parts)
            corr["Đúng vậy overuse"] = f"mopped {len(matches) - 1}"
    prof = (profile or "").strip()
    if not prof:
        # Genre may be comma-joined; pick first matching cultivation tag.
        parts = {p.strip() for p in (genre or "").lower().split(",") if p.strip()}
        if "korean_cultivation_regressor" in parts:
            prof = "korean_cultivation_regressor"
        elif "korean_cultivation" in parts:
            prof = "korean_cultivation"
        else:
            prof = ""
    if prof in ("korean_cultivation_regressor", "korean_cultivation"):
        try:
            from golden_term_checklist import apply_golden_auto_fixes

            golden_input = out2
            out3, n_golden = apply_golden_auto_fixes(golden_input, profile=prof)
            if _GOLDEN_STAGE_OBSERVER is not None:
                from golden_term_checklist import safe_terminology_mop_enabled
                _GOLDEN_STAGE_OBSERVER(
                    "soft_voice.post_polish", golden_input, out3, n_golden,
                    safe_terminology_mop_enabled())
            if n_golden:
                corr["golden_auto_fixes"] = str(n_golden)
                out2 = out3
        except Exception:
            pass
    out_q, n_q = repair_split_quote_lines(out2)
    if n_q:
        corr["split_quotes"] = f"×{n_q}"
        out2 = out_q
    out_s, corr_s = apply_audiobook_surface_mops(out2, genre=genre)
    corr.update(corr_s)
    return out_s, corr


def soft_voice_quality_issues(text: str, genre: str = "") -> list[str]:
    """Issue codes for Tier 0 — empty if genre not in soft set."""
    if not genre_uses_soft_voice(genre):
        return []
    issues: list[str] = []
    genre_parts = {p.strip() for p in (genre or "").lower().split(",") if p.strip()}
    titles = detect_en_office_titles(text)
    if titles:
        issues.append(f"en_title_leak:{','.join(titles[:8])}")
    for label in detect_stiff_calques(text, genre=genre):
        issues.append(f"stiff_calque:{label}")
    for label in detect_stiff_style(text, genre=genre):
        issues.append(f"stiff_style:{label}")
    for label in detect_stiff_prose(text, genre=genre):
        issues.append(f"stiff_prose:{label}")
    for label in detect_dung_vay_overuse(text, genre=genre):
        issues.append(f"stiff_prose:dung_vay_{label}")
    for label in detect_dry_rhythm(text, genre=genre):
        # EN isekai / western: rhythm mop runs in apply_reading_rhythm_breaks;
        # do not SAVE-block (Soldier ch15 remake loop on low_breaks/long_sentences).
        if genre_parts & {
            "xuyen_khong",
            "western_fantasy",
            "do_thi",
            "lang_man",
            "he_thong",
        }:
            continue
        issues.append(f"dry_rhythm:{label}")
    if genre_parts & {"korean_cultivation", "korean_cultivation_regressor"}:
        mono = detect_monologue_misquotes(text)
        if mono:
            issues.append(f"monologue_misquote:{len(mono)}")
    return issues
