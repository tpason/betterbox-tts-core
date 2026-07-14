#!/usr/bin/env python3
"""Per-story author voice pack — from this story's raw only (pattern from YOOS/wenyi).

Stored in stories.metadata.author_voice. Compact prompt block for polish/soft-edit.
Does not copy style from other novels.
"""
from __future__ import annotations

import hashlib
import re
from collections import Counter
from datetime import datetime, timezone
from typing import Any

AUTHOR_VOICE_VERSION = 1
DEFAULT_PROMPT_CAP = 700
# Confidence: 1 chapter ≈ sketch only; gate must stay warn-only on low.
CONFIDENCE_LOW_MAX_CHAPTERS = 1
CONFIDENCE_MEDIUM_MAX_CHAPTERS = 4
CONFIDENCE_MIN_RAW_CHARS_MEDIUM = 8000
VOICE_MATCH_REGRESS_DELTA = 0.08  # after_dist - before_dist beyond this → warn/block candidate
_SENTENCE_SPLIT = re.compile(r"[.!?…\n]+")
_DIALOGUE = re.compile(r'["""「」].+?["""「」]|“.+?”|‘.+?’')
_WORD = re.compile(r"[\w']+", re.UNICODE)
_CJK = re.compile(r"[\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]")
_STOP = frozenset(
    {
        "the",
        "a",
        "an",
        "and",
        "or",
        "of",
        "to",
        "in",
        "is",
        "was",
        "were",
        "be",
        "been",
        "for",
        "on",
        "at",
        "as",
        "by",
        "with",
        "that",
        "this",
        "it",
        "he",
        "she",
        "they",
        "we",
        "you",
        "i",
        "my",
        "his",
        "her",
        "their",
        "from",
        "not",
        "but",
        "so",
        "if",
        "then",
        "into",
        "had",
        "have",
        "has",
        "are",
        "am",
        "me",
        "him",
        "them",
        "our",
        "your",
        "its",
        "there",
        "here",
        "what",
        "when",
        "where",
        "who",
        "how",
        "which",
        "than",
        "too",
        "very",
        "just",
        "about",
        "out",
        "up",
        "down",
        "over",
        "after",
        "before",
        "because",
        "while",
        "through",
        "can",
        "could",
        "would",
        "should",
        "will",
        "do",
        "did",
        "does",
        "no",
        "yes",
        "all",
        "any",
        "some",
        "one",
        "two",
        "also",
        "only",
        "even",
        "back",
        "like",
        "said",
        "says",
    }
)


def _avg_sentence_len(text: str) -> float:
    parts = [p.strip() for p in _SENTENCE_SPLIT.split(text) if p.strip()]
    if not parts:
        return 0.0
    return sum(len(p) for p in parts) / len(parts)


def _sentence_lengths(text: str) -> list[int]:
    return [len(p.strip()) for p in _SENTENCE_SPLIT.split(text) if p.strip()]


def _dialogue_ratio(text: str) -> float:
    if not text.strip():
        return 0.0
    dial = sum(len(m.group(0)) for m in _DIALOGUE.finditer(text))
    return dial / max(len(text), 1)


def _first_person_hits(text: str) -> int:
    return len(re.findall(r"\b(I|me|my|I'm|I've|I'd)\b", text, flags=re.IGNORECASE))


def _tokens(text: str) -> list[str]:
    return [t.lower() for t in _WORD.findall(text or "") if len(t) > 1]


def _ngram_useful(gram: str) -> bool:
    parts = gram.split()
    if not parts:
        return False
    if all(p in _STOP for p in parts):
        return False
    if len(parts) == 1 and parts[0] in _STOP:
        return False
    return True


def signature_ngrams(text: str, *, limit: int = 12) -> list[str]:
    """Language-agnostic signature n-grams from raw (word or CJK char)."""
    cjk_chars = _CJK.findall(text or "")
    counts: Counter[str] = Counter()
    if len(cjk_chars) >= 40:
        stream = "".join(cjk_chars)
        for n in (2, 3):
            for i in range(max(0, len(stream) - n + 1)):
                gram = stream[i : i + n]
                if gram.strip():
                    counts[gram] += 1
    else:
        toks = [t for t in _tokens(text) if t not in _STOP]
        for n in (2, 3):
            for i in range(max(0, len(toks) - n + 1)):
                gram = " ".join(toks[i : i + n])
                if _ngram_useful(gram):
                    counts[gram] += 1
    return [g for g, _ in counts.most_common(limit * 2) if counts[g] >= 2][:limit]


def sample_anchors(
    raw_by_chapter: dict[int, str],
    *,
    count: int = 3,
    window: int = 120,
    max_chars_per_chapter: int = 3500,
) -> list[dict[str, Any]]:
    """Short raw windows for prompt grounding — not style to copy verbatim."""
    anchors: list[dict[str, Any]] = []
    for n in sorted(raw_by_chapter):
        chunk = (raw_by_chapter[n] or "").strip()[:max_chars_per_chapter]
        if len(chunk) < 40:
            continue
        start = max(0, int(len(chunk) * 0.2))
        excerpt = re.sub(r"\s+", " ", chunk[start : start + window]).strip()
        if excerpt:
            anchors.append({"chapter": n, "text": excerpt})
        if len(anchors) >= count:
            break
    return anchors


def infer_voice_confidence(
    *,
    chapter_count: int,
    raw_chars: int,
) -> str:
    """How reliable is the pack as an 'author voice' fingerprint?

    1 chapter → low (scene sample, not stable style). Need several early chapters
    before treating rhythm/POV/dialogue as story-level voice.
    """
    if chapter_count <= 0 or raw_chars < 500:
        return "none"
    if chapter_count <= CONFIDENCE_LOW_MAX_CHAPTERS:
        return "low"
    if chapter_count <= CONFIDENCE_MEDIUM_MAX_CHAPTERS or raw_chars < CONFIDENCE_MIN_RAW_CHARS_MEDIUM:
        return "medium"
    return "high"


def vi_rhythm_stats(text: str) -> dict[str, float]:
    """Rhythm proxies on VI (or any script) for match scoring."""
    avg = _avg_sentence_len(text)
    dial = _dialogue_ratio(text)
    lengths = _sentence_lengths(text)
    short = (sum(1 for L in lengths if L < 60) / len(lengths)) if lengths else 0.0
    long = (sum(1 for L in lengths if L > 160) / len(lengths)) if lengths else 0.0
    return {
        "avg_sentence_chars": float(avg),
        "dialogue_ratio": float(dial),
        "short_sentence_ratio": float(short),
        "long_sentence_ratio": float(long),
    }


def _stats_distance(sample: dict[str, float], target: dict[str, Any]) -> float:
    """0 = close to pack rhythm; ~1+ = far. Weighted abs deltas."""
    if not target:
        return 0.0
    t_avg = float(target.get("avg_sentence_chars") or 0) or 1.0
    d_avg = abs(float(sample.get("avg_sentence_chars") or 0) - t_avg) / max(t_avg, 40.0)
    d_dial = abs(float(sample.get("dialogue_ratio") or 0) - float(target.get("dialogue_ratio") or 0))
    d_short = abs(
        float(sample.get("short_sentence_ratio") or 0) - float(target.get("short_sentence_ratio") or 0)
    )
    d_long = abs(
        float(sample.get("long_sentence_ratio") or 0) - float(target.get("long_sentence_ratio") or 0)
    )
    return round(0.45 * d_avg + 0.25 * d_dial + 0.15 * d_short + 0.15 * d_long, 4)


def voice_match_score(
    before_vi: str,
    after_vi: str,
    pack: dict[str, Any] | None,
    *,
    genre: str = "",
    mode: str = "warn",
) -> dict[str, Any]:
    """Compare soft-edit after vs before against author_voice pack rhythm.

    Default mode=warn: never blocks. mode=block may recommend reject only when
    confidence is medium/high and after moves away from pack rhythm.
    """
    pack = pack if isinstance(pack, dict) else {}
    conf = str(pack.get("confidence") or infer_voice_confidence(
        chapter_count=len(pack.get("source_chapters") or []),
        raw_chars=int((pack.get("stats") or {}).get("raw_chars") or 0),
    ))
    target = dict(pack.get("stats") or {})
    before_s = vi_rhythm_stats(before_vi or "")
    after_s = vi_rhythm_stats(after_vi or "")
    before_dist = _stats_distance(before_s, target) if target else 0.0
    after_dist = _stats_distance(after_s, target) if target else 0.0
    rhythm_delta = round(after_dist - before_dist, 4)

    soft_delta = 0
    try:
        from soft_voice import soft_voice_quality_issues

        soft_delta = len(soft_voice_quality_issues(after_vi or "", genre=genre)) - len(
            soft_voice_quality_issues(before_vi or "", genre=genre)
        )
    except Exception:  # noqa: BLE001
        pass

    warnings: list[str] = []
    if conf in {"none", "low"}:
        warnings.append("voice_pack_low_confidence")
    if rhythm_delta > VOICE_MATCH_REGRESS_DELTA:
        warnings.append(f"rhythm_regress:{rhythm_delta:.3f}")
    if soft_delta > 0:
        warnings.append(f"soft_issues_up:{soft_delta}")

    # Score: 1 = after closer/better; 0 = bad regress. Soft issues weight lightly.
    score = max(0.0, min(1.0, 1.0 - max(0.0, after_dist) - 0.05 * max(0, soft_delta)))
    score = round(score, 4)

    effective_mode = "warn"
    if mode == "block" and conf in {"medium", "high"}:
        effective_mode = "block"

    should_block = bool(
        effective_mode == "block"
        and warnings
        and (rhythm_delta > VOICE_MATCH_REGRESS_DELTA or soft_delta > 0)
    )

    return {
        "score": score,
        "confidence": conf,
        "mode": effective_mode,
        "requested_mode": mode,
        "before_dist": before_dist,
        "after_dist": after_dist,
        "rhythm_delta": rhythm_delta,
        "soft_issues_delta": soft_delta,
        "warnings": warnings,
        "should_block": should_block,
    }


def build_author_voice_from_raw(
    raw_by_chapter: dict[int, str],
    *,
    title: str = "",
    max_chars_per_chapter: int = 3500,
    max_ngrams: int = 12,
    anchor_count: int = 3,
) -> dict[str, Any]:
    """Heuristic author_voice pack from raw — no LLM for v1."""
    chapters = sorted(n for n, t in raw_by_chapter.items() if (t or "").strip())
    samples: list[str] = []
    avg_lens: list[float] = []
    dial_ratios: list[float] = []
    all_lens: list[int] = []
    fp_hits = 0
    raw_chars = 0
    for n in chapters:
        chunk = (raw_by_chapter[n] or "").strip()[:max_chars_per_chapter]
        samples.append(chunk)
        raw_chars += len(chunk)
        avg_lens.append(_avg_sentence_len(chunk))
        dial_ratios.append(_dialogue_ratio(chunk))
        all_lens.extend(_sentence_lengths(chunk))
        fp_hits += _first_person_hits(chunk)

    avg_len = sum(avg_lens) / max(len(avg_lens), 1)
    dial = sum(dial_ratios) / max(len(dial_ratios), 1)
    short_ratio = (sum(1 for L in all_lens if L < 60) / len(all_lens)) if all_lens else 0.0
    long_ratio = (sum(1 for L in all_lens if L > 160) / len(all_lens)) if all_lens else 0.0
    confidence = infer_voice_confidence(chapter_count=len(chapters), raw_chars=raw_chars)

    rhythm = "câu ngắn, dồn" if avg_len < 80 else ("câu trung bình" if avg_len < 140 else "câu dài, dày")
    dial_note = "nhiều thoại" if dial > 0.18 else ("thoại vừa" if dial > 0.08 else "ít thoại, nhiều kể/nội tâm")
    pov = "ngôi một rõ (I/me)" if fp_hits >= 8 else "ngôi một nhẹ hoặc ngôi ba"

    joined = "\n".join(samples)
    ngrams = signature_ngrams(joined, limit=max_ngrams)
    anchors = sample_anchors(
        raw_by_chapter,
        count=anchor_count,
        max_chars_per_chapter=max_chars_per_chapter,
    )

    lines = [
        f"Story: {title or '(untitled)'}",
        f"Source chapters: {', '.join(str(c) for c in chapters) or '(none)'}",
        f"Voice confidence: {confidence}"
        + (
            " (1 chapter = sketch only — inject as hint, do not overfit)"
            if confidence == "low"
            else ""
        )
        + ".",
        f"Rhythm: {rhythm} (avg sentence ~{avg_len:.0f} chars; short={short_ratio:.0%}, long={long_ratio:.0%}).",
        f"Dialogue: {dial_note}.",
        f"POV signal: {pov}.",
        "VI soft-edit/polish: keep author rhythm from THIS story's raw — do not invent a prettier different voice.",
        "Prefer natural modern VI; keep cultivation terms; no stiff machine cadence.",
        "Do not copy another novel's prose style.",
    ]
    if ngrams:
        lines.append("Signature raw motifs (rhythm cues, not literal paste): " + "; ".join(ngrams[:8]))
    if anchors:
        tip = anchors[0]["text"]
        if len(tip) > 90:
            tip = tip[:87] + "..."
        lines.append(f"Raw anchor ch{anchors[0]['chapter']}: {tip}")

    return {
        "version": AUTHOR_VOICE_VERSION,
        "source_chapters": chapters,
        "confidence": confidence,
        "text": "\n".join(lines),
        "stats": {
            "avg_sentence_chars": round(avg_len, 1),
            "dialogue_ratio": round(dial, 3),
            "first_person_hits": fp_hits,
            "short_sentence_ratio": round(short_ratio, 3),
            "long_sentence_ratio": round(long_ratio, 3),
            "raw_chars": raw_chars,
            "chapter_count": len(chapters),
        },
        "ngrams": ngrams,
        "anchors": anchors,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }


def author_voice_as_brief(pack: dict[str, Any]) -> dict[str, Any]:
    """Compat shape for legacy voice_brief consumers / fingerprint."""
    return {
        "version": 1,
        "source_chapters": list(pack.get("source_chapters") or []),
        "text": str(pack.get("text") or "").strip(),
        "stats": dict(pack.get("stats") or {}),
        "updated_at": pack.get("updated_at"),
    }


def author_voice_prompt_block(
    meta: dict[str, Any] | None,
    *,
    max_chars: int = DEFAULT_PROMPT_CAP,
) -> str:
    """Compact prompt text; prefer author_voice, fall back to voice_brief."""
    meta = meta or {}
    pack = meta.get("author_voice")
    text = ""
    if isinstance(pack, dict):
        text = str(pack.get("text") or "").strip()
    if not text:
        brief = meta.get("voice_brief")
        if isinstance(brief, dict):
            text = str(brief.get("text") or "").strip()
        else:
            text = str(brief or "").strip()
    if not text:
        return ""
    if len(text) <= max_chars:
        return text
    return text[: max_chars - 3].rstrip() + "..."


def author_voice_sha(meta: dict[str, Any] | None) -> str:
    text = author_voice_prompt_block(meta)
    if not text:
        return ""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def load_or_build_author_voice(
    *,
    story_id: str,
    title: str,
    raw_by_chapter: dict[int, str],
    existing_meta: dict[str, Any] | None,
    force: bool = False,
) -> tuple[dict[str, Any], bool]:
    """Return (pack, built_new). Reuse metadata unless force or missing."""
    meta = existing_meta or {}
    existing = meta.get("author_voice")
    if isinstance(existing, dict) and existing.get("text") and not force:
        return existing, False
    pack = build_author_voice_from_raw(raw_by_chapter, title=title)
    return pack, True


def persist_author_voice(story_id: str, pack: dict[str, Any]) -> None:
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(root / "story_db"))
    from story_pipeline_db.repository import update_story_metadata

    # Keep voice_brief in sync for older soft-edit fingerprints / CLIs.
    update_story_metadata(
        story_id,
        {
            "author_voice": pack,
            "voice_brief": author_voice_as_brief(pack),
        },
    )
