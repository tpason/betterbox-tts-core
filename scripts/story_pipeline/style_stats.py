#!/usr/bin/env python3
"""Deterministic cross-chapter style statistics (ainovel-cli stylestat port).

Code computes facts; LLM/editor or quality warnings interpret them.
ponytail: no LLM — regex + counters only.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

_MIN_CHAPTERS = 5
_PHRASE_WINDOW = 20
_SHORT_ENDING_CHARS = 30

_SENTENCE_SPLIT = re.compile(r"[.!?…\n]+")
_OPENING_TIME = re.compile(
    r"\b(đêm|sáng sớm|bình minh|trời sáng|thức dậy|ánh sáng ban mai|một đêm)\b",
    re.IGNORECASE,
)

# Vietnamese AI-ish patterns common in polished output
_PATTERN_DEFS: list[tuple[str, re.Pattern[str]]] = [
    ("nhu_the", re.compile(r"\bnhư thế\b", re.IGNORECASE)),
    ("khong_the_khong", re.compile(r"\bkhông thể không\b", re.IGNORECASE)),
    ("dot_nhien", re.compile(r"\bđột nhiên\b", re.IGNORECASE)),
    ("trong_long", re.compile(r"\btrong lòng\b", re.IGNORECASE)),
    ("mat_sang", re.compile(r"\bánh mắt\b", re.IGNORECASE)),
    ("khong_khoi", re.compile(r"\bkhông khỏi\b", re.IGNORECASE)),
]

_GRAM_EDGE_STOP = set("的了着是在和与就也都还又把被他她它我你这那")  # unused for VI; kept for parity
_VI_EDGE_STOP = set("của và là có không được trong với cho từ về khi như mà thì hay hoặc đây đó này")


@dataclass
class StyleStats:
    chapters: int = 0
    patterns: list[dict[str, Any]] = field(default_factory=list)
    top_phrases: list[dict[str, Any]] = field(default_factory=list)
    repeated_sentences: list[dict[str, Any]] = field(default_factory=list)
    ending_short_ratio: float = 0.0
    opening_time_rate: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "chapters": self.chapters,
            "patterns": self.patterns,
            "top_phrases": self.top_phrases,
            "repeated_sentences": self.repeated_sentences,
            "ending_short_ratio": round(self.ending_short_ratio, 3),
            "opening_time_rate": round(self.opening_time_rate, 3),
        }

    def to_quality_warnings(self, *, per_chapter_threshold: float = 8.0) -> list[str]:
        """Map stats → issue codes for run_full_quality_check."""
        out: list[str] = []
        for p in self.patterns:
            avg = float(p.get("per_chapter") or 0)
            if avg >= per_chapter_threshold:
                out.append(f"style:fatigue_pattern:{p.get('name')}:{avg:.1f}/ch")
        for rs in self.repeated_sentences[:3]:
            ch = int(rs.get("chapters") or 0)
            if ch >= 3:
                snippet = str(rs.get("text") or "")[:40]
                out.append(f"style:repeated_sentence:{ch}ch:{snippet}")
        if self.ending_short_ratio >= 0.85 and self.chapters >= 8:
            out.append(f"style:short_ending_ratio:{self.ending_short_ratio:.2f}")
        return out


def _recent_window(chapters: list[str]) -> list[str]:
    if len(chapters) <= _PHRASE_WINDOW:
        return chapters
    return chapters[-_PHRASE_WINDOW:]


def _mine_phrases(chapters: list[str], stopwords: set[str] | None = None) -> list[dict[str, Any]]:
    text = "\n".join(chapters)
    words = re.findall(r"[\wÀ-ỹ]+", text.lower(), flags=re.UNICODE)
    stop = stopwords or set()
    threshold = max(8, len(chapters) // 2)
    counts: dict[str, int] = {}
    for i in range(len(words) - 2):
        gram = " ".join(words[i : i + 3])
        if any(w in stop for w in words[i : i + 3]):
            continue
        if len(gram) < 8:
            continue
        counts[gram] = counts.get(gram, 0) + 1
    ranked = sorted(counts.items(), key=lambda x: (-x[1], -len(x[0]), x[0]))
    out: list[dict[str, Any]] = []
    for gram, count in ranked:
        if count < threshold:
            break
        if any(gram in p["text"] or p["text"] in gram for p in out):
            continue
        out.append({"text": gram, "count": count})
        if len(out) >= 8:
            break
    return out


def _repeated_sentences(chapters: list[str], *, min_len: int = 24) -> list[dict[str, Any]]:
    index: dict[str, list[int]] = {}
    for i, ch in enumerate(chapters, start=1):
        for sent in _SENTENCE_SPLIT.split(ch or ""):
            s = sent.strip()
            if len(s) < min_len:
                continue
            key = re.sub(r"\s+", " ", s)
            index.setdefault(key, []).append(i)
    out: list[dict[str, Any]] = []
    for text, ch_nums in index.items():
        if len(ch_nums) < 2:
            continue
        out.append({"text": text[:120], "chapters": len(set(ch_nums)), "count": len(ch_nums)})
    out.sort(key=lambda x: (-x["chapters"], -x["count"], x["text"]))
    return out[:10]


def _ending_short_ratio(chapters: list[str]) -> float:
    if not chapters:
        return 0.0
    short = 0
    for ch in chapters:
        lines = [ln.strip() for ln in (ch or "").splitlines() if ln.strip()]
        if not lines:
            continue
        last = lines[-1]
        if len(last) <= _SHORT_ENDING_CHARS:
            short += 1
    return short / max(len(chapters), 1)


def _opening_time_rate(chapters: list[str]) -> float:
    if not chapters:
        return 0.0
    hits = sum(1 for ch in chapters if _OPENING_TIME.search((ch or "")[:400]))
    return hits / len(chapters)


def compute_style_stats(
    chapters: list[str],
    *,
    stopwords: set[str] | None = None,
) -> StyleStats | None:
    """Return None if fewer than _MIN_CHAPTERS texts."""
    texts = [t for t in chapters if (t or "").strip()]
    if len(texts) < _MIN_CHAPTERS:
        return None
    n = len(texts)
    joined = "\n".join(texts)
    stats = StyleStats(chapters=n)
    for name, pat in _PATTERN_DEFS:
        total = len(pat.findall(joined))
        if total:
            stats.patterns.append({
                "name": name,
                "total": total,
                "per_chapter": round(total / n, 1),
            })
    stats.top_phrases = _mine_phrases(_recent_window(texts), stopwords)
    stats.repeated_sentences = _repeated_sentences(texts)
    stats.ending_short_ratio = _ending_short_ratio(texts)
    stats.opening_time_rate = _opening_time_rate(texts)
    return stats


def style_warnings_for_chapter(
    chapter_text: str,
    recent_chapters: list[str],
    *,
    stopwords: set[str] | None = None,
) -> list[str]:
    """Warnings for one chapter given prior chapters in reading order."""
    if not recent_chapters:
        return []
    window = list(recent_chapters) + [chapter_text]
    stats = compute_style_stats(window, stopwords=stopwords)
    if stats is None:
        return []
    return stats.to_quality_warnings()
