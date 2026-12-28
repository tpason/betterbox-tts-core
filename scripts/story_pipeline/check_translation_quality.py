#!/usr/bin/env python3
"""
Translation/polish quality scanner.

Hai cách dùng:
  1. Library: check_polished_quality(text, genre, char_map_path) → list[str]
     Gọi từ polish_worker.py sau mỗi chapter để log cảnh báo.

  2. CLI: scan và optionally trigger repolish cho chapters có vấn đề.
     python check_translation_quality.py --story-id <id> [--repolish-bad]

Quality rules (blocking):
  - not_vietnamese: output không phải tiếng Việt
  - cjk_not_translated: còn ký tự CJK chưa dịch
  - repeated_content: đoạn văn lặp (exact hoặc near-duplicate — model looping)
  - forbidden_term: term bị cấm trong char map (## !! TRÁNH:)
  - wrong_pronoun: dùng hắn/nàng/lão/y trong văn kể (western_fantasy only)
  - large_en_block: đoạn tiếng Anh > 80 chars chưa dịch

Quality rules (blocking when QUALITY_BLOCK_COMPLETENESS=1, default):
  - length_ratio_low: output ngắn bất thường so với source
  - truncated_output: ratio rất thấp (< floor × 0.65)
  - structure_drift:dialogue_lines: mất >28% dòng thoại (EN, env QUALITY_DIALOGUE_FLOOR_EN)
  - structure_drift:paragraphs: mất đoạn (non-EN source only)

Quality rules (warning when QUALITY_BLOCK_COMPLETENESS=0 or EN paragraph merge):
  - structure_drift:paragraphs on EN source (VI gộp đoạn ngắn là bình thường)
  - source_unavailable: không load được source text → không check completeness được
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = Path(__file__).resolve().parent
for p in (str(ROOT), str(SCRIPT_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

def connect():
    """Lazy DB import — library use (check_polished_quality / run_full_quality_check)
    không cần story_db; chỉ CLI scan/retranslate mới cần."""
    from story_db.story_pipeline_db.db import connect as _connect
    return _connect()

# ── Vietnamese detection (standalone, no circular import) ────────────────────
_VI_DIACRITIC_RE = re.compile(
    r"[àáảãạăằắẳẵặâầấẩẫậèéẻẽẹêềếểễệìíỉĩịòóỏõọôồốổỗộơờớởỡợ"
    r"ùúủũụưừứửữựỳýỷỹỵđ"
    r"ÀÁẢÃẠĂẰẮẲẴẶÂẦẤẨẪẬÈÉẺẼẸÊỀẾỂỄỆÌÍỈĨỊÒÓỎÕỌÔỒỐỔỖỘƠỜỚỞỠỢ"
    r"ÙÚỦŨỤƯỪỨỬỮỰỲÝỶỸỴĐ]"
)
_VI_WORDS = {"của", "và", "là", "có", "không", "được", "người", "một", "trong", "với",
             "tôi", "anh", "cô", "ông", "bà", "họ", "đã", "để", "khi", "như",
             "cho", "từ", "về", "lên", "xuống", "ra", "vào", "rằng", "nhưng",
             "mà", "vì", "nếu", "thì", "hay", "hoặc", "đây", "đó", "này", "kia"}
_CJK_RE = re.compile(r"[㐀-鿿぀-ヿ가-힯]")


def is_probably_vietnamese(text: str) -> bool:
    sample = re.sub(r"\s+", " ", text or "").strip()
    if len(sample) < 80:
        return False
    if len(_CJK_RE.findall(sample)) >= 8:
        return False
    diacritics = len(_VI_DIACRITIC_RE.findall(sample))
    words = re.findall(r"[\wÀ-ỹ]+", sample.lower(), flags=re.UNICODE)
    vi_hits = len({w for w in words if w in _VI_WORDS})
    return diacritics >= 12 or vi_hits >= 4


# ── Issue constants ─────────────────────────────────────────────────────────

# Issues in this set trigger automatic re-polish/re-translate retry.
BLOCKING_QUALITY_ISSUES: frozenset[str] = frozenset({
    "not_vietnamese",
    "output_too_short",
    "cjk_not_translated",
    "repeated_content",
    "large_en_block",
    "en_title_leak",  # Manager/Director/… còn nguyên trong bản VI
    "stiff_calque",  # calque/register đã biết (các mày, hỗn loạn âm thanh, …)
    "wrong_pronoun",   # sai đại từ hắn/nàng trong western_fantasy/do_thi/lang_man
    "forbidden_term",  # dùng từ bị cấm trong char map
})

# Reading-voice stiffness — block when QUALITY_BLOCK_READING_VOICE=1 (default).
_READING_VOICE_BLOCKING_PREFIXES = (
    "stiff_prose",
    "dry_rhythm",
    "monologue_misquote",
)

# Promoted via split_blocking_warnings when QUALITY_BLOCK_COMPLETENESS=1 (default).
_COMPLETENESS_BLOCKING_PREFIXES = (
    "length_ratio_low",
    "truncated_output",
    "structure_drift:dialogue_lines",
)

# Length-ratio floors theo ngôn ngữ nguồn: len(polished, no-ws) / len(source, no-ws).
# Override qua env: QUALITY_LENGTH_FLOOR_EN=0.8 ...
# Completeness blocking: QUALITY_BLOCK_COMPLETENESS=1 (default) promotes length_ratio_low,
# truncated_output, structure_drift:dialogue_lines; paragraphs only for non-EN source.
_TRUNCATED_OUTPUT_RATIO = float(os.environ.get("QUALITY_TRUNCATED_RATIO", "0.65") or "0.65")
_LENGTH_RATIO_FLOORS_DEFAULT: dict[str, float] = {
    "en": 0.75,
    "zh": 1.2,
    "cn": 1.2,
    "ko": 0.8,
    "kr": 0.8,
    "vi": 0.7,
}
_LENGTH_RATIO_FLOOR_FALLBACK = 0.7


def completeness_blocking_enabled() -> bool:
    """When True (default), length/structure completeness issues block save/gate."""
    raw = os.environ.get("QUALITY_BLOCK_COMPLETENESS", "1").strip().lower()
    return raw not in {"0", "false", "off", "no"}


def reading_voice_blocking_enabled() -> bool:
    """When True (default), stiff_prose (dry/hard reading voice) blocks the gate.

    Bulk gate mode (QUALITY_GATE_MODE=bulk) always demotes reading-voice to warnings
    regardless of this flag — see quality_gate_policy.
    """
    try:
        from quality_gate_policy import is_bulk_gate

        if is_bulk_gate():
            return False
    except ImportError:
        pass
    raw = os.environ.get("QUALITY_BLOCK_READING_VOICE", "1").strip().lower()
    return raw not in {"0", "false", "off", "no"}


def _length_ratio_floor(source_language: str) -> float:
    lang = (source_language or "").strip().lower()
    env = os.environ.get(f"QUALITY_LENGTH_FLOOR_{lang.upper()}")
    if env:
        try:
            return float(env)
        except ValueError:
            pass
    return _LENGTH_RATIO_FLOORS_DEFAULT.get(lang, _LENGTH_RATIO_FLOOR_FALLBACK)


def issue_to_repair_hint(issue: str) -> str:
    """Convert a quality issue code to a Vietnamese repair instruction for the model."""
    base = issue.split(":")[0]
    if base == "not_vietnamese":
        return "Toàn bộ output phải bằng tiếng Việt — không để lại nội dung bằng ngôn ngữ khác."
    if base == "output_too_short":
        return "Output quá ngắn hoặc rỗng — dịch/viết lại đầy đủ toàn bộ nội dung, không bỏ đoạn."
    if base == "cjk_not_translated":
        return "Còn ký tự tiếng Trung/Hàn chưa dịch — dịch toàn bộ sang tiếng Việt tự nhiên."
    if base == "repeated_content":
        return "Có đoạn văn bị lặp lại — xóa nội dung lặp, giữ mỗi đoạn xuất hiện một lần."
    if base == "large_en_block":
        return "Còn đoạn tiếng Anh chưa dịch — dịch toàn bộ sang tiếng Việt tự nhiên."
    if base == "en_title_leak":
        terms = issue.split(":", 1)[1].strip() if ":" in issue else ""
        return (
            f"Còn chức danh tiếng Anh ({terms}) — Việt hóa: Manager→Quản lý, Director→Giám đốc, "
            "Deputy Manager→Phó quản lý, Section Chief→Trưởng phòng."
            if terms else
            "Còn chức danh tiếng Anh — Việt hóa (Quản lý/Giám đốc/Trưởng phòng), không để Manager/Director."
        )
    if base == "stiff_calque":
        label = issue.split(":", 1)[1].strip() if ":" in issue else ""
        return (
            f"Cụm dịch cứng/calque ({label}) — viết lại tiếng Việt tự nhiên theo glossary."
            if label else
            "Còn cụm dịch cứng/calque — viết lại tiếng Việt tự nhiên."
        )
    if base == "stiff_prose":
        label = issue.split(":", 1)[1].strip() if ":" in issue else ""
        return (
            f"Giọng văn khi đọc còn cứng ({label}) — viết lại câu mềm, nhịp ngắn–dài xen kẽ, "
            "bỏ cấu trúc EN sát từ; giữ nghĩa và thuật ngữ đúng."
            if label else
            "Giọng văn khi đọc còn cứng/khô — làm mềm câu, tăng nhịp đọc; giữ nghĩa."
        )
    if base == "dry_rhythm":
        return (
            "Nhịp đọc khô (đoạn dài / ít ngắt / thiếu thoại) — tách câu, thêm ngắt đoạn tự nhiên, "
            "giữ thoại/nội tâm; không tóm tắt."
        )
    if base == "untranslated_slang":
        terms = issue.split(":", 1)[1].strip() if ":" in issue else ""
        return (
            f"Còn slang/loanword tiếng Anh chưa Việt hóa ({terms}) — dịch sang tiếng Việt tự nhiên."
            if terms else
            "Còn slang/loanword tiếng Anh chưa Việt hóa — dịch sang tiếng Việt tự nhiên."
        )
    if base == "wrong_pronoun":
        return "Dùng sai đại từ hắn/nàng/lão/y cho thể loại này — đổi thành anh ta/cô ấy theo char map."
    if base == "register drift" or issue.startswith("register drift"):
        return (
            "Không dùng ngươi/mi/bổn tọa/lão tử trong western fantasy — "
            "dùng mày/cậu/tên kia trong thoại; anh ta/cô ấy cho ngôi thứ ba."
        )
    if issue.startswith("dialogue register"):
        return (
            "Lời thoại không dùng 'bạn' kiểu dịch máy — "
            "dùng cậu/anh/mày theo quan hệ và khẩu khí nhân vật."
        )
    if issue.startswith("term/name drift") or issue.startswith("term drift"):
        return f"Sửa thuật ngữ theo glossary/char map: {issue}"
    if base == "forbidden_term":
        term = issue[len("forbidden_term:"):].strip() if ":" in issue else ""
        return f"Dùng từ bị cấm {term} — đổi theo char map." if term else "Còn từ bị cấm trong char map — kiểm tra và đổi."
    if base in {"length_ratio_low", "truncated_output"}:
        return ("Output ngắn bất thường so với bản gốc — dịch ĐẦY ĐỦ mọi câu, mọi đoạn; "
                "tuyệt đối không tóm tắt, không bỏ đoạn.")
    if base == "structure_drift":
        if issue.startswith("structure_drift:dialogue_lines"):
            return ("Giữ đủ dòng thoại như bản gốc — mỗi câu thoại EN phải có bản dịch "
                    "tương ứng, không gộp/xóa dialogue.")
        return ("Số đoạn văn/dòng thoại lệch mạnh so với bản gốc — giữ nguyên cấu trúc đoạn "
                "và đầy đủ các câu thoại của bản gốc.")
    if base == "judge":
        sub = issue.split(":", 1)[1].strip() if ":" in issue else ""
        judge_hints = {
            "word_for_word": ("Bản dịch bám từng chữ nguồn — viết lại thành câu tiếng Việt "
                              "tự nhiên, đúng nghĩa, không giữ cú pháp ngôn ngữ nguồn."),
            "omission": "Có câu/ý trong nguyên bản bị bỏ sót — dịch đầy đủ mọi câu, không tóm tắt.",
            "mistranslation": "Có chỗ dịch sai nghĩa so với nguyên bản — dịch lại đúng nghĩa trong ngữ cảnh.",
            "wrong_pronoun": "Xưng hô/đại từ sai hoặc bất nhất — thống nhất theo char map.",
            "unnatural": "Câu văn lủng củng, không tự nhiên — viết lại mượt mà để đọc audio.",
        }
        return judge_hints.get(sub, f"Lỗi chất lượng (LLM judge): {sub or issue}")
    return f"Lỗi chất lượng: {issue}"


# ── Patterns ────────────────────────────────────────────────────────────────

# Hán Việt pronouns that shouldn't appear in western_fantasy/do_thi narrative
_WRONG_PRONOUN_GENRES = {"western_fantasy", "do_thi", "lang_man", "korean_cultivation"}
# Match "hắn/nàng/lão/y" as standalone words in narrative (outside quoted dialogue).
# Capitalized Hắn/Nàng cũng là pronoun (đầu câu — rất phổ biến); Lão/Y hoa KHÔNG
# tính vì có thể là title trước tên riêng (Lão Trần) hoặc tên viết tắt.
_WRONG_PRONOUN_RE = re.compile(r"\b(hắn|Hắn|nàng|Nàng|lão|y)\b")
# Compound nouns that legitimately contain lão/y — not pronoun usage
# e.g. trưởng lão (elder), ông lão (old man), y tá (nurse), y học (medicine)
_COMPOUND_NOUN_RE = re.compile(
    r"\b(trưởng|ông|bà|cụ|già)\s+lão\b"
    r"|\blão\s+(thành|làng|luyện|thực|thọ|giả|nhân|quái|tổ|tiền|tinh|hóa|già|phu|sư|gia|đại)\b"
    r"|\by\s+(tá|học|phục|lệnh|khoa|sĩ|viện|thuật)\b"
    r"|\b(nội|đông|đồng|trung)\s+y\b",
    re.IGNORECASE | re.UNICODE,
)
# Detect large untranslated English blocks (80+ chars for ZH/KO source, 200+ for EN source).
# EN→VI: proper nouns and skill names legitimately remain in English, so threshold is higher.
_EN_BLOCK_RE = re.compile(r"[A-Za-z](?:[A-Za-z ,\.'\-\?!;:\n]|\r){79,}")
_EN_BLOCK_RE_LOOSE = re.compile(r"[A-Za-z](?:[A-Za-z ,\.'\-\?!;:\n]|\r){199,}")
# Quoted English dialogue residue (Soldier ch2 slip: ~120 chars inside “…”).
# Blocks save for EN→VI when a quote is mostly Latin words.
# No 400-char ceiling (Codex): long quoted EN must still block.
# Do not treat ASCII apostrophe as a quote delimiter (can't / You're).
_EN_DIALOGUE_QUOTE_RE = re.compile(
    r'["“”«»]([^"“”«»]{25,})["“”«»]'
)
_EN_WORD_RE = re.compile(r"[A-Za-z]+(?:['\u2019\u2018][A-Za-z]+)?")  # curly ’/‘ = EN contractions / conlang
# Real EN dialogue has grammar/function words; name glosses do not
# (Soldier ch44 FP: "Edward của Oxspell. Michael của Silvergrove.").
_EN_DIALOGUE_MARKERS = frozenset({
    "the", "a", "an", "is", "are", "was", "were", "be", "been", "being",
    "i", "you", "we", "they", "he", "she", "it", "my", "your", "our", "their",
    "this", "that", "these", "those", "and", "or", "but", "if", "when", "than",
    "to", "of", "in", "on", "for", "with", "from", "as", "at", "by", "into",
    "not", "no", "can", "can't", "cannot", "will", "would", "should", "could",
    "have", "has", "had", "do", "does", "did", "don't", "doesn't", "didn't",
    "i'm", "you're", "we're", "they're", "it's", "that's", "there's",
    "according", "however", "what", "who", "how", "why", "where", "which",
    "about", "right", "just", "like", "know", "think", "said", "say",
})


def _looks_like_name_gloss_quote(words: list[str]) -> bool:
    """Quoted name/place list with no English grammar → not untranslated dialogue."""
    if not words:
        return False
    lower = [w.lower() for w in words]
    if any(w in _EN_DIALOGUE_MARKERS for w in lower):
        return False
    titled = sum(1 for w in words if w[0].isupper())
    return titled >= max(2, int(0.7 * len(words)))


def find_en_dialogue_residue(text: str, *, min_en_words: int = 8) -> list[str]:
    """Return quoted spans that look like untranslated English dialogue."""
    hits: list[str] = []
    _VI_CHAR = re.compile(r"[àáạảãâăèéẹẻẽêìíỉĩịòóọỏõôơùúụủũưỳýỵỷỹđ]", re.I)
    for m in _EN_DIALOGUE_QUOTE_RE.finditer(text or ""):
        span = (m.group(1) or "").strip()
        if not span:
            continue
        # len>=2: VI "của" must not become fake tokens "c","a" via diacritic split.
        words = [w for w in _EN_WORD_RE.findall(span) if len(w) >= 2]
        if len(words) < min_en_words:
            continue
        if _looks_like_name_gloss_quote(words):
            continue
        # Vietnamese quotes that dropped diacritics still have no English
        # grammar (Blessed ch77: "…Levi Ironwood." / "Alan Montague").
        # Real leftover EN dialogue always carries a function word.
        if not any(w.lower() in _EN_DIALOGUE_MARKERS for w in words):
            continue
        # Mostly Latin letters (allow punctuation/spaces)
        letters = sum(1 for ch in span if ch.isalpha())
        latin = sum(1 for ch in span if ("A" <= ch <= "Z") or ("a" <= ch <= "z"))
        if letters == 0:
            continue
        if latin / letters < 0.85:
            continue
        # Skip only when Vietnamese diacritics are dense (true code-switch),
        # not a single proper name like "Đức" (Codex bypass).
        vi_marks = len(_VI_CHAR.findall(span))
        if vi_marks >= 3 and (vi_marks / max(letters, 1)) >= 0.08:
            continue
        hits.append(span[:160])
    return hits


def _extract_forbidden_terms(char_map_path: str) -> list[str]:
    """Parse '!! TRÁNH:' lines in char map header for banned terms.

    ``char_map_path`` may be a filesystem path **or** raw char-map content
    (DB ``char_map_content`` is passed as the latter by novel pipeline).
    """
    terms: list[str] = []
    raw = (char_map_path or "").strip()
    if not raw:
        return terms
    text = ""
    if raw.startswith("##") or "\n" in raw or "TRÁNH" in raw:
        text = raw
    else:
        try:
            text = Path(raw).read_text(encoding="utf-8")
        except OSError:
            # Treat as inline content if it isn't a readable path.
            text = raw
    for line in text.splitlines():
        if "TRÁNH" not in line and "tranh" not in line.lower():
            continue
        for m in re.finditer(r'"([^"]+)"', line):
            terms.append(m.group(1))
        # Also accept: ## !! TRÁNH: foo, bar (unquoted, comma-separated)
        if not re.search(r'"', line):
            after = re.split(r"TRÁNH\s*:", line, maxsplit=1, flags=re.I)
            if len(after) == 2:
                for part in after[1].split(","):
                    t = part.strip().strip("-").strip()
                    if t and len(t) >= 2:
                        terms.append(t)
    return terms

# Short English gaming/internet slang can slip past the large block detector.
# These are warning-only until calibrated on real outputs.
_EN_SLANG_UNIVERSAL = {
    "OP", "noob", "newbie", "buff", "debuff", "nerf", "nerfed",
    "grind", "grinding", "farm", "farming", "loot", "drop",
    "RNG", "meta", "raid", "respawn", "spawn",
    "boss fight", "plot armor", "MC", "FL", "ML", "isekai",
}
_EN_SLANG_ALLOWED_IN_SYSTEM = {"HP", "MP", "EXP", "XP", "STR", "AGI", "INT", "VIT", "DEX", "Boss", "Dungeon"}

# Office/LN titles + stiff calques — owned by soft_voice.py / soft_voice_surfaces.json
# (glossary overbroad filter strips EN→VI title rows; do not rely on seed wrong_translations).
from soft_voice import (  # noqa: E402
    apply_en_office_title_fixes,
    apply_post_polish_deterministic_fixes,
    apply_soft_surface_fixes,
    detect_en_office_titles,
    detect_stiff_calques,
    detect_stiff_style,
    genre_uses_soft_voice,
    soft_voice_quality_issues,
)


def detect_unlocalised_slang(text: str, genre: str = "") -> list[str]:
    """Return English gaming/LN slang left in Vietnamese output."""
    if not text:
        return []
    found: list[str] = []
    seen: set[str] = set()
    for term in sorted(_EN_SLANG_UNIVERSAL | _EN_SLANG_ALLOWED_IN_SYSTEM, key=len, reverse=True):
        # HP/MP/Dungeon/Boss stay as written. Vietnamese glosses read worse in LitRPG.
        if term in _EN_SLANG_ALLOWED_IN_SYSTEM or term.lower() == "loot":
            continue
        pattern = re.compile(rf"(?<![A-Za-z0-9_]){re.escape(term)}(?![A-Za-z0-9_])", re.IGNORECASE)
        if pattern.search(text):
            key = term.upper() if len(term) <= 3 else term.lower()
            if key not in seen:
                seen.add(key)
                found.append(term)
    return found


def _has_cjk_contamination(text: str, threshold: int = 5) -> bool:
    """True if text has >= threshold CJK characters (untranslated source still present)."""
    return len(_CJK_RE.findall(text)) >= threshold


_NORMALIZE_PARA_RE = re.compile(r"[\s\.,;:!\?\"'“”‘’\-—…]+", re.UNICODE)


def _normalize_paragraph(p: str) -> str:
    return _NORMALIZE_PARA_RE.sub(" ", p.lower()).strip()


# ── TP D1: safe de-dup extension (chunk-boundary repeats) ───────────────────
# The paragraph-level dedup below catches whole-paragraph dups and >=3-paragraph
# runs, but misses two chunk-boundary signatures observed on repolished chapters:
#   (1) prefix echo  — a standalone paragraph that is the verbatim prefix of the
#       adjacent paragraph ("A" then "A + continuation"); the length ratio fails
#       the near-dup pre-filter so it slips through.
#   (2) sentence repeat — an exact verbatim sentence repeated a few sentences
#       later, living inside larger paragraphs (never compared as a unit).
# Both passes are deterministic and gated behind POLISH_SAFE_DEDUP (OFF default)
# so historical behavior is byte-identical until a controlled canary enables it.

_SAFE_DEDUP_MIN_PREFIX = 60       # min normalized chars for a prefix-echo drop
_SAFE_DEDUP_MIN_SENT = 40         # min normalized chars for a sentence-repeat drop
_SAFE_DEDUP_SENT_WINDOW = 8       # look-back window (sentences) for exact repeats
_SAFE_DEDUP_SENT_SPLIT_RE = re.compile(r"(?<=[.!?…])\s+")


def safe_dedup_enabled() -> bool:
    """TP D1 flag. OFF unless POLISH_SAFE_DEDUP is truthy.

    When ON, dedupe_polished_repeats() gains the prefix-echo and sentence-repeat
    passes described above, and the guarded save path (commit_guarded_chapter_outputs)
    runs dedupe before persisting. Default OFF -> zero behavior change in production.
    """
    return os.environ.get("POLISH_SAFE_DEDUP", "").strip().lower() in {
        "1", "true", "yes", "on",
    }


def _dedupe_prefix_echoes(paragraphs: list[str]) -> tuple[list[str], int]:
    """Drop a paragraph that is the verbatim prefix of its neighbour.

    Keeps the superset paragraph (the one that continues the narrative) and drops
    the standalone echo. The prefix must end on a word boundary so partial-word
    coincidences are never removed.
    """
    out: list[str] = []
    removed = 0
    i = 0
    n = len(paragraphs)
    while i < n:
        cur = paragraphs[i]
        if i + 1 < n:
            a = _normalize_paragraph(cur)
            b = _normalize_paragraph(paragraphs[i + 1])
            if (
                len(a) >= _SAFE_DEDUP_MIN_PREFIX
                and a != b
                and b.startswith(a)
                and b[len(a):len(a) + 1] in (" ", "")
            ):
                removed += 1
                i += 1  # drop standalone echo, keep superset neighbour
                continue
            if (
                len(b) >= _SAFE_DEDUP_MIN_PREFIX
                and a != b
                and a.startswith(b)
                and a[len(b):len(b) + 1] in (" ", "")
            ):
                removed += 1
                out.append(cur)
                i += 2  # drop echo-of-cur neighbour
                continue
        out.append(cur)
        i += 1
    return out, removed


def _dedupe_sentence_repeats(
    text: str, *, window: int = _SAFE_DEDUP_SENT_WINDOW
) -> tuple[str, int]:
    """Drop an exact verbatim sentence (>= _SAFE_DEDUP_MIN_SENT norm chars) that
    repeats within `window` preceding sentences. The first occurrence is always
    kept.

    Structure is preserved: blank-line paragraph breaks AND single-newline line
    breaks inside a paragraph both survive. A physical line is reflowed only when
    a duplicate sentence is actually dropped from it; a line whose sentences are
    all dropped (e.g. a duplicated heading on its own line) is removed. Lines that
    lose nothing keep their exact text, so de-dup never silently reparagraphs the
    chapter (which would disturb reader_formatted_text_content / TTS segmentation).
    """
    paras = re.split(r"\n\s*\n", text or "")
    # (paragraph index, line index within paragraph, sentence)
    flat: list[tuple[int, int, str]] = []
    for pi, p in enumerate(paras):
        for li, line in enumerate(p.split("\n")):
            for s in _SAFE_DEDUP_SENT_SPLIT_RE.split(line):
                if s.strip():
                    flat.append((pi, li, s.strip()))
    norms = [_normalize_paragraph(s) for _, _, s in flat]
    keep: list[tuple[int, int, str]] = []
    removed = 0
    for idx, (pi, li, s) in enumerate(flat):
        nrm = norms[idx]
        if len(nrm) >= _SAFE_DEDUP_MIN_SENT and any(
            idx - b >= 0 and norms[idx - b] == nrm for b in range(1, window + 1)
        ):
            removed += 1
            continue
        keep.append((pi, li, s))
    if not removed:
        return text, 0
    # rebuild preserving paragraph- and line-structure
    paras_out: dict[int, dict[int, list[str]]] = {}
    order: list[int] = []
    for pi, li, s in keep:
        if pi not in paras_out:
            paras_out[pi] = {}
            order.append(pi)
        paras_out[pi].setdefault(li, []).append(s)
    rebuilt_paras: list[str] = []
    for pi in order:
        lines = paras_out[pi]
        rebuilt_paras.append("\n".join(" ".join(lines[li]) for li in sorted(lines)))
    return "\n\n".join(rebuilt_paras).strip(), removed


def _apply_safe_dedup_passes(text: str) -> tuple[str, int]:
    """Run both TP D1 passes. Caller decides whether the flag is on."""
    paras = [p for p in re.split(r"\n\s*\n", text) if p.strip()]
    paras, n_prefix = _dedupe_prefix_echoes(paras)
    text = "\n\n".join(paras).strip()
    text, n_sent = _dedupe_sentence_repeats(text)
    return text, n_prefix + n_sent


# ── TP D3: chunk-seam echo trim (ROOT-CAUSE of chunk-boundary duplication) ──
# translate/polish process a chapter chunk-by-chunk, feeding the tail of the
# previous chunk's output (_tail_context, <=1200 chars) into the next chunk's
# prompt as "preceding context" for continuity. The model is told not to
# re-translate it, but sometimes re-emits that context verbatim at the START of
# its output, so the joined chapter contains the seam sentences twice. TP D1
# de-dup is the post-hoc CURE; this is the PREVENTION: before a chunk's output
# is appended, strip any LEADING sentences that verbatim-echo the carried
# preceding context. Only the leading seam is touched (never interior content),
# only exact normalized sentence matches >= _SAFE_DEDUP_MIN_SENT, and never the
# whole output. Gated behind POLISH_SAFE_SEAM_TRIM (OFF default).

def safe_seam_trim_enabled() -> bool:
    """TP D3 flag. OFF unless POLISH_SAFE_SEAM_TRIM is truthy."""
    return os.environ.get("POLISH_SAFE_SEAM_TRIM", "").strip().lower() in {
        "1", "true", "yes", "on",
    }


def strip_echoed_preceding(output: str, preceding: str) -> tuple[str, int]:
    """Trim leading sentences of `output` that verbatim-echo `preceding`.

    Returns (trimmed_output, n_sentences_dropped). Caller decides whether the
    flag is on. Safe by construction:
      - only a contiguous run of leading sentences is removed (the seam);
      - each removed sentence must normalize-equal a sentence in `preceding`
        and be >= _SAFE_DEDUP_MIN_SENT normalized chars (short echoes ignored);
      - never removes the entire output (if every sentence matches, no-op).
    """
    if not output or not output.strip() or not preceding or not preceding.strip():
        return output, 0
    prec_sents = {
        n
        for n in (
            _normalize_paragraph(s)
            for s in _SAFE_DEDUP_SENT_SPLIT_RE.split(preceding)
            if s.strip()
        )
        if len(n) >= _SAFE_DEDUP_MIN_SENT
    }
    if not prec_sents:
        return output, 0
    para_list = re.split(r"\n\s*\n", output)
    flat: list[tuple[int, str]] = []
    for pi, p in enumerate(para_list):
        for s in _SAFE_DEDUP_SENT_SPLIT_RE.split(p):
            if s.strip():
                flat.append((pi, s.strip()))
    if not flat:
        return output, 0
    drop = 0
    for _pi, s in flat:
        nrm = _normalize_paragraph(s)
        if len(nrm) >= _SAFE_DEDUP_MIN_SENT and nrm in prec_sents:
            drop += 1
        else:
            break
    if drop == 0 or drop >= len(flat):
        return output, 0  # nothing to trim, or would remove the whole output
    kept = flat[drop:]
    rebuilt: dict[int, list[str]] = {}
    order: list[int] = []
    for pi, s in kept:
        if pi not in rebuilt:
            rebuilt[pi] = []
            order.append(pi)
        rebuilt[pi].append(s)
    return "\n\n".join(" ".join(rebuilt[pi]) for pi in order).strip(), drop


# ── TP D2: first-person pronoun pin (narration tôi/ta consistency) ──────────
# A first-person narrator drifts between "tôi" and "ta" across chapters (17/33 on
# the Regressor audit). This normalizes the minority first-person form to the story's
# dominant one, but ONLY in narration and ONLY for genuinely first-person chapters.
# "ta" is ambiguous, so every one of these guards is load-bearing:
#   - quotes/brackets masked (dialogue + system/entity messages excluded)
#   - 3rd-person suffix + plural heads excluded (anh/cô/ông ta, chúng/người ta)
#   - any paragraph that addresses a 2nd person (mày/ngươi/mi) is skipped wholesale
#     (it is almost certainly someone speaking; their "ta" is an in-character voice)
#   - a 1st-person-story gate: fire only when narration first-person is frequent, so
#     3rd-person stories (no narrator "tôi"/"ta") are never touched.
# Gated behind POLISH_SAFE_PRONOUN_PIN (OFF default) -> byte-identical legacy behavior.

_PRONOUN_PIN_BLOCK = frozenset({
    "chúng", "người", "các", "bọn", "tụi",          # plural / idiom heads
    "anh", "chị", "cô", "ông", "bà", "hắn", "gã",    # 3rd-person suffix heads
    "lão", "y", "nó", "mụ", "thằng", "con", "đứa", "ngài", "cậu", "ẻm",
})
_PRONOUN_QUOTE_SPAN_RE = re.compile(r'“[^”]*”|"[^"]*"|«[^»]*»|‘[^’]*’|\[[^\]]*\]|【[^】]*】')
_PRONOUN_WORD_BEFORE_RE = re.compile(r"([A-Za-zÀ-ỹĐđ]+)\s*$")
_PRONOUN_SECOND_PERSON_RE = re.compile(
    r"\b(mày|ngươi|mi|bay|các ngươi|các người|bọn mày|chúng mày|bọn ngươi|nhà ngươi)\b",
    re.IGNORECASE,
)
_TA_WORD_RE = re.compile(r"\bta\b", re.IGNORECASE)
_TOI_WORD_RE = re.compile(r"\btôi\b", re.IGNORECASE)


def safe_pronoun_pin_enabled() -> bool:
    """TP D2 flag. OFF unless POLISH_SAFE_PRONOUN_PIN is truthy. Default OFF -> no change."""
    return os.environ.get("POLISH_SAFE_PRONOUN_PIN", "").strip().lower() in {
        "1", "true", "yes", "on",
    }


def _pronoun_mask_quotes(seg: str) -> list[tuple[str, bool]]:
    """Split a line into (text, is_narration) spans; quoted/bracketed spans are not narration."""
    out: list[tuple[str, bool]] = []
    last = 0
    for m in _PRONOUN_QUOTE_SPAN_RE.finditer(seg):
        if m.start() > last:
            out.append((seg[last:m.start()], True))
        out.append((m.group(0), False))
        last = m.end()
    if last < len(seg):
        out.append((seg[last:], True))
    return out


def _pronoun_para_skipped(para: str) -> bool:
    """True for em-dash dialogue lines or any line that addresses a 2nd person."""
    head = para.lstrip()[:1]
    if head in ("—", "–", "-"):
        return True
    return bool(_PRONOUN_SECOND_PERSON_RE.search(para))


def _count_narration_first_person(text: str) -> tuple[int, int]:
    """Count guarded narration 'tôi' and first-person 'ta' (excludes 3rd-person/plural)."""
    toi = ta = 0
    for para in re.split(r"\n", text or ""):
        if _pronoun_para_skipped(para):
            continue
        for seg, is_narr in _pronoun_mask_quotes(para):
            if not is_narr:
                continue
            toi += len(_TOI_WORD_RE.findall(seg))
            for m in _TA_WORD_RE.finditer(seg):
                wm = _PRONOUN_WORD_BEFORE_RE.search(seg[:m.start()])
                if (wm.group(1).lower() if wm else "") not in _PRONOUN_PIN_BLOCK:
                    ta += 1
    return toi, ta


def _pronoun_story_gate(text: str, toi: int, ta: int) -> bool:
    """Fire only for genuinely first-person chapters (enough narration first-person)."""
    total = toi + ta
    return total >= max(20, len(text or "") // 800)


def pin_first_person_pronoun(text: str) -> tuple[str, int]:
    """Normalize the minority first-person pronoun to the dominant one, in narration only.

    No-op (returns text unchanged, 0) when the 1st-person-story gate fails. Deterministic.
    """
    if not text:
        return text, 0
    toi, ta = _count_narration_first_person(text)
    if not _pronoun_story_gate(text, toi, ta):
        return text, 0
    pin = "tôi" if toi >= ta else "ta"
    src_re = _TA_WORD_RE if pin == "tôi" else _TOI_WORD_RE
    changes = 0

    def repl(m: "re.Match[str]") -> str:
        nonlocal changes
        seg = m.string
        if pin == "tôi":
            wm = _PRONOUN_WORD_BEFORE_RE.search(seg[:m.start()])
            if (wm.group(1).lower() if wm else "") in _PRONOUN_PIN_BLOCK:
                return m.group(0)
        changes += 1
        word = m.group(0)
        if pin == "tôi":
            return "Tôi" if word[0].isupper() else "tôi"
        return "Ta" if word[0].isupper() else "ta"

    new_paras: list[str] = []
    for para in re.split(r"\n", text):
        if _pronoun_para_skipped(para):
            new_paras.append(para)
            continue
        pieces = [
            (src_re.sub(repl, seg) if is_narr else seg)
            for seg, is_narr in _pronoun_mask_quotes(para)
        ]
        new_paras.append("".join(pieces))
    if not changes:
        return text, 0
    return "\n".join(new_paras), changes


def _has_pronoun_drift(text: str, *, min_total: int = 20, min_minority: float = 0.30) -> bool:
    """Detector: a first-person chapter whose narration mixes tôi/ta (minority >= 30%)."""
    toi, ta = _count_narration_first_person(text)
    total = toi + ta
    if total < min_total or not _pronoun_story_gate(text, toi, ta):
        return False
    return (min(toi, ta) / total) >= min_minority


def _has_repeated_content(
    text: str, min_block: int = 60, near_dup_ratio: float = 0.92, window: int = 8
) -> bool:
    """True if longish paragraphs repeat, or a 3+ paragraph scene is copied.

    min_block default 60 (was 120): dialogue-heavy polish loops often repeat
    short quoted lines that still form contiguous scene copies.
    """
    raw_paras = [p.strip() for p in re.split(r"\n\s*\n", text or "") if p.strip()]
    if _find_repeated_paragraph_runs(raw_paras, min_run=3):
        return True
    if safe_dedup_enabled():
        # TP D1: also surface prefix-echo and sentence-level verbatim repeats.
        _, n_safe = _apply_safe_dedup_passes("\n\n".join(raw_paras))
        if n_safe:
            return True
    paragraphs = [
        _normalize_paragraph(p)
        for p in raw_paras
        if len(p) >= min_block
    ]
    seen: set[str] = set()
    for i, p in enumerate(paragraphs):
        if p in seen:
            return True
        seen.add(p)
        for j in range(max(0, i - window), i):
            other = paragraphs[j]
            # Quick length pre-filter: very different lengths can't be near-dups.
            if min(len(p), len(other)) / max(len(p), len(other), 1) < near_dup_ratio:
                continue
            if SequenceMatcher(None, p, other).ratio() >= near_dup_ratio:
                return True
    return False


def _find_repeated_paragraph_runs(
    paragraphs: list[str], *, min_run: int = 3
) -> list[tuple[int, int, int]]:
    """Return list of (first_idx, second_idx, run_len) for exact copied scenes."""
    n = len(paragraphs)
    found: list[tuple[int, int, int]] = []
    i = 0
    while i < n:
        best: tuple[int, int, int] | None = None
        max_run = min(50, n - i)
        for run in range(max_run, min_run - 1, -1):
            block = paragraphs[i : i + run]
            for j in range(i + run, n - run + 1):
                if paragraphs[j : j + run] == block:
                    best = (i, j, run)
                    break
            if best:
                break
        if best:
            found.append(best)
            i = best[0] + best[2]
        else:
            i += 1
    return found


def dedupe_repeated_paragraph_runs(
    text: str, *, min_run: int = 3
) -> tuple[str, int]:
    """Drop later exact copies of contiguous paragraph runs (scene stitching)."""
    if not text:
        return text, 0
    parts = [p.strip() for p in re.split(r"\n\s*\n", text.strip()) if p.strip()]
    runs = _find_repeated_paragraph_runs(parts, min_run=min_run)
    if not runs:
        return text, 0
    drop: set[int] = set()
    for _i, j, run in runs:
        for k in range(j, j + run):
            drop.add(k)
    kept = [p for idx, p in enumerate(parts) if idx not in drop]
    return "\n\n".join(kept).strip(), len(drop)


def dedupe_polished_repeats(
    text: str, *, min_block: int = 60, min_run: int = 3
) -> tuple[str, int]:
    """Full polished cleanup: scene-run copies then longish paragraph dups."""
    if not text:
        return text, 0
    text, removed_runs = dedupe_repeated_paragraph_runs(text, min_run=min_run)
    parts = re.split(r"\n\s*\n", text.strip())
    kept: list[str] = []
    kept_norm: list[str] = []
    removed = 0
    near_dup_ratio = 0.92
    window = 8
    for part in parts:
        paragraph = part.strip()
        if not paragraph:
            continue
        if len(paragraph) < min_block:
            kept.append(paragraph)
            continue
        norm = _normalize_paragraph(paragraph)
        drop = False
        if norm in kept_norm:
            drop = True
        else:
            for other in kept_norm[-window:]:
                if min(len(norm), len(other)) / max(len(norm), len(other), 1) < near_dup_ratio:
                    continue
                if SequenceMatcher(None, norm, other).ratio() >= near_dup_ratio:
                    drop = True
                    break
        if drop:
            removed += 1
            continue
        kept_norm.append(norm)
        kept.append(paragraph)
    cleaned = "\n\n".join(kept).strip()
    total = removed_runs + removed
    if safe_dedup_enabled():
        cleaned, n_safe = _apply_safe_dedup_passes(cleaned)
        total += n_safe
    if not total:
        return text, 0
    return cleaned, total


# ── Completeness / structure checks (warning-only until calibrated) ─────────

def _strip_len(text: str) -> int:
    return len(re.sub(r"\s+", "", text or ""))


_DIALOGUE_OPENERS = '"\'“‘'
_INLINE_QUOTE_RE = re.compile(r'[""\u201c]([^""\u201d]{2,}?)[""\u201d]')


def _inline_quote_looks_like_speech(inner: str) -> bool:
    """True for spoken lines; False for epithets/titles (Soldier ch53 'The Bandit.')."""
    words = [w for w in re.findall(r"\w+", inner or "", flags=re.UNICODE) if w]
    if not words:
        return False
    # Short nickname / skill title inside narrative → not dialogue for structure gate.
    if len(words) <= 4 and not re.search(r"[?!]", inner or ""):
        return False
    return True


_LITRPG_UI_TAG_RE = re.compile(
    r"^[\[【][^\[\]【】\n]{1,60}[\]】]\s*$"
)


def _is_litrpg_system_line(line: str) -> bool:
    """Full-line skill/status box, including nested names.

    ``[Haste]`` and ``[Proficiency gained. [Mana Sense Lv.13] …]`` are UI,
    not speech. A bracket line with words after the box (``[Haste] he said``)
    still counts as dialogue.
    """
    s = (line or "").strip()
    if not s or s[0] not in "[【":
        return False
    if _LITRPG_UI_TAG_RE.match(s):
        return True
    if any(q in s for q in "\"“”"):
        return False
    opener = s[0]
    closer = "]" if opener == "[" else "】"
    depth = 0
    last_close = -1
    for i, ch in enumerate(s):
        if ch == opener:
            depth += 1
        elif ch == closer:
            depth -= 1
            if depth == 0:
                last_close = i
                break
    if last_close < 0:
        return False
    return s[last_close + 1 :].strip() in {"", ".", "。"}


def _line_has_dialogue(line: str) -> bool:
    """Detect dialogue on a single line — EN line-quotes or VI inline quotes."""
    s = line.strip()
    if not s:
        return False
    # Separator rules / hr lines are not dialogue (Soldier EN FP: -----…).
    if re.fullmatch(r"[-–—_=*]{3,}", s):
        return False
    # LitRPG skill/system UI tags ([Haste], 【Slow】) are not spoken dialogue —
    # counting them inflated EN denominators (Omni ch7 14/23 false FAIL).
    if _is_litrpg_system_line(s):
        return False
    if s[0] in _DIALOGUE_OPENERS:
        return True
    if s[0] in "[【":
        # Bracketed speech only when the box is not a system log (handled above).
        return True
    # Spoken dash lines need whitespace after the dash ("— Hello" / "- Hi").
    if re.match(r"^[-–—]\s+\S", s):
        return True
    for m in _INLINE_QUOTE_RE.finditer(s):
        inner = m.group(1).rstrip()
        # A sentence after a colon is speech however short (Anh ta nói: "Một.");
        # a bare name is not (Tên kỹ năng: "Hỏa Cầu").
        introduced = s[: m.start()].rstrip().endswith(":") and inner[-1:] in {".", "!", "?", "…"}
        if introduced or _inline_quote_looks_like_speech(inner):
            return True
    return False


def _count_dialogue_lines(text: str) -> int:
    """Comparable dialogue signal count for EN source and VI output."""
    return sum(1 for line in (text or "").splitlines() if _line_has_dialogue(line))


def _dialogue_ratio_floor(source_language: str) -> float:
    lang = (source_language or "").strip().lower()
    env = os.environ.get(f"QUALITY_DIALOGUE_FLOOR_{lang.upper()}")
    if env:
        try:
            return float(env)
        except ValueError:
            pass
    # EN: keep ≥72% dialogue lines (docstring: block when mất >28%).
    # Prior default 0.28 was inverted and let collapsed Q&A chapters save_clean.
    if lang in {"en", "english"}:
        return 0.72
    return float(os.environ.get("QUALITY_DIALOGUE_FLOOR_DEFAULT", "0.50") or "0.50")


def check_completeness(
    polished_text: str, source_text: str, source_language: str = ""
) -> list[str]:
    """So polished với source — bắt tóm tắt/bỏ đoạn. Trả warnings (chưa blocking)."""
    issues: list[str] = []
    src_len = _strip_len(source_text)
    out_len = _strip_len(polished_text)
    if src_len < 200:
        return issues  # source quá ngắn, ratio không có ý nghĩa

    ratio = out_len / src_len
    floor = _length_ratio_floor(source_language)
    if ratio < floor:
        issues.append(f"length_ratio_low:{ratio:.2f}<{floor:.2f}")
    if ratio < floor * _TRUNCATED_OUTPUT_RATIO:
        issues.append(f"truncated_output:{ratio:.2f}<{floor * _TRUNCATED_OUTPUT_RATIO:.2f}")

    # Structural signals: bắt missing-middle-paragraphs khi total length vẫn bình thường.
    # EN web novel source tự nhiên có 1 câu/đoạn → VI sẽ gộp thành 2-3 câu/đoạn (40-55% ratio).
    # Chỉ dùng threshold thấp (0.3) cho EN source; threshold bình thường (0.5) cho ZH/KO/VI.
    src_paras = len([p for p in re.split(r"\n\s*\n", source_text) if p.strip()])
    out_paras = len([p for p in re.split(r"\n\s*\n", polished_text) if p.strip()])
    para_threshold = 0.30 if (source_language or "").lower() in {"en", "english"} else 0.50
    if src_paras >= 8 and out_paras < src_paras * para_threshold:
        issues.append(f"structure_drift:paragraphs:{out_paras}/{src_paras}")

    src_dlg = _count_dialogue_lines(source_text)
    out_dlg = _count_dialogue_lines(polished_text)
    dlg_floor = _dialogue_ratio_floor(source_language)
    if src_dlg >= 10 and out_dlg < src_dlg * dlg_floor:
        issues.append(f"structure_drift:dialogue_lines:{out_dlg}/{src_dlg}")

    return issues


def _count_wrong_pronouns(text: str) -> int:
    """Count wrong pronouns in narrative (exclude quoted dialogue lines)."""
    count = 0
    for line in text.splitlines():
        stripped = line.strip()
        # Skip lines that are mostly dialogue (start with quote/bracket character)
        if stripped.startswith(('"', "'", "\u201c", "\u2018", "\u2014", "[")):
            continue
        # Remove compound nouns (trưởng lão, ông lão, y tá...) before counting
        cleaned = _COMPOUND_NOUN_RE.sub(" ", stripped)
        count += len(_WRONG_PRONOUN_RE.findall(cleaned))
    return count


def check_polished_quality(
    text: str,
    genre: str = "",
    char_map_path: str = "",
    source_text: str = "",
    source_language: str = "",
) -> list[str]:
    """
    Trả về list các quality issue (empty = OK).
    Issues trong BLOCKING_QUALITY_ISSUES sẽ trigger retry; còn lại là warnings.
    Gọi sau khi polish xong, trước khi save vào DB.

    source_text/source_language (optional): bật completeness check
    (length_ratio_low / structure_drift — warning-only cho tới khi calibrate xong).
    """
    issues: list[str] = []
    if not text or len(text.strip()) < 100:
        issues.append("output_too_short")
        return issues

    # Check 1: must be Vietnamese
    if not is_probably_vietnamese(text):
        issues.append("not_vietnamese")

    # Check 2: CJK contamination (untranslated source still present).
    # Threshold 8 to avoid false positives from embedded Korean/Chinese terms in Korean LN.
    cjk_count = len(_CJK_RE.findall(text))
    if cjk_count >= 8:
        issues.append(f"cjk_not_translated:{cjk_count}")

    # Check 3: model looping (duplicate paragraphs)
    if _has_repeated_content(text):
        issues.append("repeated_content")

    # Check 4: forbidden terms from char map
    if char_map_path:
        bad_terms = _extract_forbidden_terms(char_map_path)
        for term in bad_terms:
            if term in text:
                issues.append(f"forbidden_term:{term!r}")

    # Check 5: wrong pronouns for genre
    if genre in _WRONG_PRONOUN_GENRES:
        pronoun_count = _count_wrong_pronouns(text)
        if pronoun_count >= 3:
            issues.append(f"wrong_pronoun:{pronoun_count}")

    # Check 6: untranslated English blocks.
    # For EN→VI translation (source_language='en'), only flag very long blocks (200+ chars)
    # because proper nouns and skill names naturally appear in English in the output.
    _src_is_en = (source_language or "").strip().lower() in {"en", "english"}
    en_block_re = _EN_BLOCK_RE_LOOSE if _src_is_en else _EN_BLOCK_RE
    en_blocks = en_block_re.findall(text)
    if en_blocks:
        issues.append(f"large_en_block:{len(en_blocks)}")
    # EN→VI: also block English left inside dialogue quotes (often <200 chars).
    if _src_is_en:
        en_dlg = find_en_dialogue_residue(text)
        if en_dlg:
            issues.append(f"large_en_block:dialogue:{len(en_dlg)}")

    # Check 7: short untranslated slang/loanwords (warning-only)
    slang_found = detect_unlocalised_slang(text, genre=genre)
    if slang_found:
        issues.append(f"untranslated_slang:{','.join(slang_found[:8])}")

    # Check 7b/7c: soft-voice pack (EN titles + stiff calques + style smells)
    soft_issues = soft_voice_quality_issues(text, genre=genre)
    # Share the golden terminology flag policy. "hồi phục" is an ordinary
    # healing/recovery surface in safe mode, so do not make it a chunk-retry
    # trigger. Keep every other stiff-calque finding intact.
    try:
        from golden_term_checklist import safe_terminology_mop_enabled
        if safe_terminology_mop_enabled():
            soft_issues = [
                issue for issue in soft_issues
                if not (issue.startswith("stiff_calque:") and "hồi phục" in issue.lower())
            ]
    except ImportError:
        pass
    issues.extend(soft_issues)

    # Check 8: completeness vs source (warning-only)
    if source_text:
        issues.extend(check_completeness(text, source_text, source_language))

    return issues


def split_blocking_warnings(
    issues: list[str],
    *,
    source_language: str = "",
) -> tuple[list[str], list[str]]:
    """Phân issues thành (blocking, warnings) theo BLOCKING_QUALITY_ISSUES + completeness."""
    blocking = [i for i in issues if any(i.startswith(b) for b in BLOCKING_QUALITY_ISSUES)]
    warnings = [i for i in issues if i not in blocking]

    if reading_voice_blocking_enabled():
        for issue in list(warnings):
            if any(issue.startswith(p) for p in _READING_VOICE_BLOCKING_PREFIXES):
                blocking.append(issue)
        warnings = [i for i in issues if i not in blocking]

    if not completeness_blocking_enabled():
        try:
            from quality_gate_policy import partition_issues_for_gate_mode

            return partition_issues_for_gate_mode(blocking, warnings)
        except ImportError:
            return blocking, warnings

    src_en = (source_language or "").strip().lower() in {"en", "english"}
    for issue in issues:
        if issue in blocking:
            continue
        if any(issue.startswith(p) for p in _COMPLETENESS_BLOCKING_PREFIXES):
            blocking.append(issue)
            continue
        if issue.startswith("structure_drift:paragraphs") and not src_en:
            blocking.append(issue)
    warnings = [i for i in issues if i not in blocking]
    try:
        from quality_gate_policy import partition_issues_for_gate_mode

        return partition_issues_for_gate_mode(blocking, warnings)
    except ImportError:
        return blocking, warnings


def check_raw_story_memory_forbidden(
    raw_llm_text: str,
    story_memory_dir: str = "",
    story_id: str = "",
    slug: str = "",
    char_map_file: str = "",
    genre: str = "",
) -> list[str]:
    """Check raw LLM output (BEFORE apply_story_memory_replacements) for priority
    glossary violations. Returns repair hint strings, empty list = OK.

    Dùng trong chunk retry loop: nếu priority violations tìm thấy,
    inject hints vào repair prompt để LLM tự sửa thay vì chỉ fix post-hoc.
    Không import này nếu không cần — hàm lazy-load story_memory.
    """
    if not raw_llm_text:
        return []
    try:
        from story_memory import (
            apply_seed_glossary_replacements,
            find_story_memory_priority_violations,
            load_story_memory,
        )
        memory = load_story_memory(
            story_memory_dir=story_memory_dir,
            story_id=story_id,
            slug=slug,
            char_map_file=char_map_file,
        )
        if genre:
            memory = apply_seed_glossary_replacements(memory, genre)
        return find_story_memory_priority_violations(raw_llm_text, memory)
    except Exception:  # noqa: BLE001
        return []


def run_full_quality_check(
    text: str,
    *,
    genre: str = "",
    char_map: str = "",
    story_id: str = "",
    slug: str = "",
    story_memory_dir: str = "",
    source_text: str = "",
    source_language: str = "",
    recent_polished_chapters: list[str] | None = None,
    log: Callable[[str], None] | None = None,
    strict: bool = False,
) -> tuple[list[str], list[str]]:
    """Full quality check — char map heuristics + story-memory QA. Returns (blocking, warnings).

    Đây là logic chung cho cả worker gate (polish_worker._quality_check) lẫn CLI
    scanner, để offline scan và gate không bao giờ drift nhau.

    Blocking = BLOCKING_QUALITY_ISSUES + story-memory term/name drift (glossary
    forbidden terms). Register/format drift từ story memory chỉ là warning.
    """
    issues = check_polished_quality(
        text,
        genre=genre,
        char_map_path=char_map,
        source_text=source_text,
        source_language=source_language,
    )
    blocking, warnings = split_blocking_warnings(issues, source_language=source_language)

    try:
        from story_memory import apply_seed_glossary_replacements, find_story_memory_quality_issues, load_story_memory
        memory = load_story_memory(
            story_memory_dir=story_memory_dir,
            story_id=story_id,
            slug=slug,
            char_map_file=char_map,
        )
        memory = apply_seed_glossary_replacements(memory, genre)
        if memory.loaded:
            for issue in find_story_memory_quality_issues(text, memory, genre=genre):
                if issue.startswith("term/name drift"):
                    # Ambiguous glossary drift — warning for audit; blocking only via golden/term_alignment.
                    warnings.append(issue)
                else:
                    warnings.append(issue)
    except Exception as exc:  # noqa: BLE001 — memory QA không được làm chết caller
        if log:
            log(f"[QUALITY] story memory QA error: {exc}")

    if recent_polished_chapters:
        try:
            from style_stats import style_warnings_for_chapter

            for w in style_warnings_for_chapter(text, recent_polished_chapters):
                if w not in warnings:
                    warnings.append(w)
        except Exception as exc:  # noqa: BLE001
            if log:
                log(f"[QUALITY] style_stats error: {exc}")

    if strict and warnings:
        blocking = blocking + warnings
        warnings = []
    return blocking, warnings


# ── DB scan ─────────────────────────────────────────────────────────────────

def fetch_polished_chapters(story_id: str, from_ch: int, to_ch: int) -> list[dict]:
    query = """
        SELECT
            c.id AS chapter_id, c.chapter_number, c.title AS chapter_title,
            c.polished_text_content, c.polished_text_path,
            c.raw_text_content, c.raw_text_path, c.translated_text_path,
            c.is_polished, c.is_translated,
            s.id AS story_id,
            s.title AS story_title, s.metadata AS story_metadata,
            src.code AS source_code,
            COALESCE(NULLIF(c.raw_language, ''), s.language, '') AS raw_language
        FROM chapters c
        JOIN stories s ON s.id = c.story_id
        JOIN sources src ON src.id = s.source_id
        WHERE s.id = %(story_id)s
          AND c.is_polished = TRUE
          AND (c.polished_text_content IS NOT NULL OR c.polished_text_path IS NOT NULL)
    """
    params: dict[str, Any] = {"story_id": story_id}
    if from_ch:
        query += " AND c.chapter_number >= %(from_ch)s"
        params["from_ch"] = from_ch
    if to_ch:
        query += " AND c.chapter_number <= %(to_ch)s"
        params["to_ch"] = to_ch
    query += " ORDER BY c.chapter_number"
    with connect() as conn:
        return [dict(r) for r in conn.execute(query, params).fetchall()]


def _read_polished_text(row: dict) -> str:
    content = row.get("polished_text_content") or ""
    if not content and row.get("polished_text_path"):
        try:
            p = Path(row["polished_text_path"])
            if not p.is_absolute():
                p = ROOT / p
            content = p.read_text(encoding="utf-8")
        except OSError:
            pass
    return content


def _read_source_text(row: dict) -> str:
    """Load raw source text: ưu tiên raw_text_content (DB-only crawls) rồi raw_text_path."""
    content = row.get("raw_text_content") or ""
    if not content and row.get("raw_text_path"):
        try:
            p = Path(row["raw_text_path"])
            if not p.is_absolute():
                p = ROOT / p
            content = p.read_text(encoding="utf-8")
        except OSError:
            pass
    return content


def scan_story(
    story_id: str,
    from_ch: int = 0,
    to_ch: int = 0,
    char_map_path: str = "",
    genre: str = "",
    story_memory_dir: str = "",
    judge_fn: Callable[[str, str, str], Any] | None = None,
) -> list[dict]:
    """Scan polished chapters, return list of {chapter_number, issues, blocking, warnings}.

    Dùng run_full_quality_check — cùng logic với worker gate (char map heuristics
    + story-memory QA + completeness), offline scan không drift so với gate.
    """
    rows = fetch_polished_chapters(story_id, from_ch, to_ch)
    results = []
    for row in rows:
        text = _read_polished_text(row)
        if not text:
            results.append({
                "chapter_number": row["chapter_number"],
                "issues": ["no_polished_text"], "blocking": ["no_polished_text"], "warnings": [],
            })
            continue
        source_text = _read_source_text(row)
        raw_language = (row.get("raw_language") or "").strip().lower()
        slug = ""
        if row.get("raw_text_path"):
            slug = Path(row["raw_text_path"]).parent.name
        blocking, warnings = run_full_quality_check(
            text,
            genre=genre,
            char_map=char_map_path,
            story_id=str(row.get("story_id") or story_id),
            slug=slug,
            story_memory_dir=story_memory_dir,
            log=print,
        )
        if source_text:
            # Completeness chạy riêng để gắn warning đúng nhóm (đã nằm trong
            # run_full_quality_check khi truyền source — ở đây truyền tách để
            # rows thiếu source vẫn được báo source_unavailable).
            warnings.extend(check_completeness(text, source_text, raw_language))
        else:
            warnings.append("source_unavailable")
        # LLM judge (optional): sampled semantic QA — kết quả là warnings trong
        # scanner (act qua --issue-filter judge: nếu muốn retranslate).
        if judge_fn and source_text:
            result = judge_fn(source_text, text, str(row.get("chapter_id") or ""))
            warnings.extend(result.issues)
            warnings.extend(result.warnings)
        if blocking or warnings:
            results.append({
                "chapter_number": row["chapter_number"],
                "chapter_id": row["chapter_id"],
                "issues": blocking + warnings,
                "blocking": blocking,
                "warnings": warnings,
            })
    return results


def list_chapters_for_pipeline_reset(
    story_id: str,
    *,
    from_chapter: int = 0,
    to_chapter: int = 0,
    chapter_numbers: list[int] | None = None,
) -> list[dict[str, Any]]:
    """Rows compatible with retranslate_bad_chapters / reset_polished_for_repolish."""
    query = """
        SELECT
            c.id AS chapter_id,
            c.chapter_number,
            c.title AS chapter_title,
            c.raw_language,
            c.raw_text_path,
            c.polished_text_path,
            c.story_id,
            s.title AS story_title,
            src.code AS source_code
        FROM chapters c
        JOIN stories s ON s.id = c.story_id
        JOIN sources src ON src.id = s.source_id
        WHERE c.story_id = %(story_id)s
    """
    params: dict[str, Any] = {"story_id": story_id}
    if chapter_numbers:
        query += " AND c.chapter_number = ANY(%(chapter_numbers)s::int[])"
        params["chapter_numbers"] = chapter_numbers
    else:
        if from_chapter:
            query += " AND c.chapter_number >= %(from_chapter)s"
            params["from_chapter"] = from_chapter
        if to_chapter:
            query += " AND c.chapter_number <= %(to_chapter)s"
            params["to_chapter"] = to_chapter
    query += " ORDER BY c.chapter_number"
    with connect() as conn:
        return [dict(row) for row in conn.execute(query, params).fetchall()]


def reset_polished_for_repolish(
    chapter_ids: list[str], dry_run: bool = True, force_running: bool = False
) -> int:
    """
    Mark chapters as needing repolish: set is_polished=False AND reset polish_chapter jobs
    to pending (excluding running jobs by default to avoid races).
    """
    if not chapter_ids:
        return 0
    if dry_run:
        print(f"[DRY] Would reset is_polished=False + re-queue jobs for {len(chapter_ids)} chapters")
        return len(chapter_ids)
    status_exclude = [] if force_running else ["running"]
    with connect() as conn:
        conn.execute(
            "UPDATE chapters SET is_polished = FALSE WHERE id = ANY(%(ids)s::uuid[])",
            {"ids": chapter_ids},
        )
        exclude_clause = "AND status != 'running'" if status_exclude else ""
        conn.execute(
            f"""
            UPDATE story_jobs
            SET status = 'pending', attempts = 0, run_after = now(),
                locked_by = NULL, locked_at = NULL, last_error = NULL
            WHERE job_type = 'polish_chapter'
              AND chapter_id = ANY(%(ids)s::uuid[])
              {exclude_clause}
            """,
            {"ids": chapter_ids},
        )
    return len(chapter_ids)


def retranslate_bad_chapters(
    bad_rows: list[dict],
    dry_run: bool = True,
    force_running: bool = False,
    *,
    confirm: bool = False,
    story_id: str = "",
) -> int:
    """
    Reset bad chapters for full re-translation + re-polish via the job queue.
    Steps:
    1. Delete polished output files (so worker doesn't skip due to file exists)
    2. Reset is_translated=FALSE, is_polished=FALSE in DB
    3. Reset existing story_job to pending (or insert new job)
    Worker picks up the job and runs translate→polish.

    Destructive writes require confirm=True (CLI: --confirm). Dry-run is always safe.
    """
    if not bad_rows:
        return 0

    chapter_ids = [r["chapter_id"] for r in bad_rows if r.get("chapter_id")]
    if not chapter_ids:
        return 0

    if dry_run:
        print(f"[DRY] Would retranslate {len(chapter_ids)} chapters (force_running={force_running}):")
        for r in bad_rows:
            print(f"  ch{r['chapter_number']:04d} → delete polished file + reset DB flags + re-enqueue job")
        return len(chapter_ids)

    if not confirm:
        print(
            "[ABORT] --retranslate-bad wipes polished_text_content. "
            "Re-run with --confirm (and --dry-run first). "
            "Bulk stories need FORCE_QUALITY_REPAIR=1."
        )
        return 0

    try:
        from quality_remediation import _bulk_mode_blocks_repair

        sid = (story_id or "").strip() or str(bad_rows[0].get("story_id") or "")
        if _bulk_mode_blocks_repair(chapter_id=str(chapter_ids[0]), story_id=sid):
            print(
                "[ABORT] bulk_mode_blocks_retranslate_wipe — "
                "set FORCE_QUALITY_REPAIR=1 only if you intentionally wipe bulk polished text."
            )
            return 0
    except Exception as exc:  # noqa: BLE001
        print(f"[WARN] bulk guard check failed ({exc}); refusing wipe without FORCE_QUALITY_REPAIR")
        if os.environ.get("FORCE_QUALITY_REPAIR", "").strip().lower() not in ("1", "true", "yes"):
            return 0

    # Step 1: Delete polished output files
    deleted_files = 0
    for row in bad_rows:
        p_path = row.get("polished_text_path") or ""
        if p_path:
            p = Path(p_path) if Path(p_path).is_absolute() else ROOT / p_path
            if p.exists():
                p.unlink()
                deleted_files += 1

    # Step 2: Reset DB flags
    with connect() as conn:
        conn.execute(
            """
            UPDATE chapters
            SET is_translated = FALSE, is_polished = FALSE,
                translated_text_content = NULL, polished_text_content = NULL
            WHERE id = ANY(%(ids)s::uuid[])
            """,
            {"ids": chapter_ids},
        )
        # Step 3: Reset non-running jobs to pending (skip running by default to avoid races).
        status_filter = "" if force_running else "AND status NOT IN ('running')"
        updated = conn.execute(
            f"""
            UPDATE story_jobs
            SET status = 'pending', attempts = 0, run_after = now(),
                locked_by = NULL, locked_at = NULL, last_error = NULL
            WHERE job_type = 'polish_chapter'
              AND chapter_id = ANY(%(ids)s::uuid[])
              {status_filter}
            RETURNING chapter_id
            """,
            {"ids": chapter_ids},
        ).fetchall()
        updated_ids = {str(r["chapter_id"]) for r in updated}

        # Warn about running jobs that were intentionally skipped.
        if not force_running:
            running = conn.execute(
                """
                SELECT chapter_id FROM story_jobs
                WHERE job_type = 'polish_chapter'
                  AND chapter_id = ANY(%(ids)s::uuid[])
                  AND status = 'running'
                """,
                {"ids": chapter_ids},
            ).fetchall()
            if running:
                skipped_ids = [str(r["chapter_id"]) for r in running]
                print(f"[WARN] {len(skipped_ids)} chapter(s) are currently running — skipped to avoid races. "
                      f"Re-run after workers finish, or use --force-running to override.")
                chapter_ids = [cid for cid in chapter_ids if cid not in skipped_ids]

    # Step 4: For chapters with no existing job, insert new ones
    need_new_job = [r for r in bad_rows if r.get("chapter_id") and str(r["chapter_id"]) not in updated_ids]
    if need_new_job:
        from story_db.story_pipeline_db import repository as repo
        from genre_prompts import resolve_genre_from_context, find_char_map_file
        for row in need_new_job:
            raw_text_path = row.get("raw_text_path") or ""
            slug = Path(raw_text_path).parent.name if raw_text_path else ""
            chapter_num = int(row.get("chapter_number") or 0)
            chapter_stem = Path(raw_text_path).stem if raw_text_path else f"chapter{chapter_num:04d}"
            polished_path = ROOT / "story_data" / "polished" / slug / f"{chapter_stem}.txt"
            raw_language = row.get("raw_language") or "en"
            story_id = str(row.get("story_id") or "")
            source_code = row.get("source_code") or ""
            char_map_file = find_char_map_file(story_id=story_id, slug=slug)
            genre = resolve_genre_from_context(
                "", raw_language=raw_language, source_code=source_code, char_map_file=char_map_file
            )
            translated_path = str(ROOT / "story_data" / "translated" / slug / f"{chapter_stem}.txt")
            repo.enqueue_chapter_job(
                "polish_chapter",
                row["chapter_id"],
                story_id=story_id,
                source_code=source_code,
                model="qwen3:14b",
                input_path=raw_text_path,
                output_path=polished_path.as_posix(),
                payload={
                    "raw_language": raw_language,
                    "story_slug": slug,
                    "chapter_number": chapter_num,
                    "chapter_title": row.get("chapter_title") or chapter_stem,
                    "source_chapter_title": row.get("chapter_title") or chapter_stem,
                    "source_story_title": row.get("story_title") or "",
                    "translate_story_metadata": True,
                    "post_translate": "polish",
                    "genre": genre,
                    "char_map_file": char_map_file,
                    "translated_text_path": translated_path,
                },
            )
            # Force-reset inserted job to pending
            with connect() as conn:
                conn.execute(
                    """
                    UPDATE story_jobs
                    SET status = 'pending', attempts = 0, run_after = now()
                    WHERE job_type = 'polish_chapter' AND chapter_id = %(id)s::uuid
                    """,
                    {"id": row["chapter_id"]},
                )

    print(f"[RETRANSLATE] Reset {len(chapter_ids)} chapters: deleted {deleted_files} polished files, "
          f"reset {len(updated_ids)} existing jobs + inserted {len(need_new_job)} new jobs → pending")
    print("  Polish worker sẽ tự pick up. Không cần restart worker.")
    return len(chapter_ids)


# ── Pronoun post-processing ──────────────────────────────────────────────────

_DIALOGUE_STARTS = ('"', "'", "“", "‘", "—", "[")

_PRONOUN_FIXES: list[tuple[re.Pattern, str]] = [
    (re.compile(r"\bhắn\b"), "anh ta"),
    (re.compile(r"\bHắn\b"), "Anh ta"),
    (re.compile(r"\bnàng\b"), "cô ấy"),
    # Nàng hoa đầu câu — guard: không thay khi đứng trước tên riêng (Nàng Bạch Tuyết)
    (re.compile(r"\bNàng\b(?!\s+[A-ZÀ-Ỹ])"), "Cô ấy"),
]
_SAFE_PRONOUN_REPLACEMENTS: list[tuple[re.Pattern, str]] = [
    # standalone 'y' pronoun (he/him archaic) — skip compound nouns (y tá, y học...)
    (re.compile(r"\by\b"), "anh ta"),
    # standalone 'lão' pronoun (he/the old one) — skip compound nouns (trưởng lão, lão nhân...)
    (re.compile(r"\blão\b"), "ông ta"),
    # Lão hoa đầu câu — guard: không thay khi là title trước tên riêng (Lão Trần)
    (re.compile(r"\bLão\b(?!\s+[A-ZÀ-Ỹ])"), "Ông ta"),
]


def _replace_safe(line: str, pat: re.Pattern, replacement: str) -> tuple[str, int]:
    """Replace pronoun pattern, skipping spans covered by _COMPOUND_NOUN_RE."""
    compound_spans = [(m.start(), m.end()) for m in _COMPOUND_NOUN_RE.finditer(line)]
    count = [0]
    def replacer(m: re.Match) -> str:
        if any(s <= m.start() < e for s, e in compound_spans):
            return m.group(0)
        count[0] += 1
        return replacement
    result = pat.sub(replacer, line)
    return result, count[0]


def _fix_pronouns_in_text(text: str) -> tuple[str, int]:
    """Replace hắn→anh ta, nàng→cô ấy, y→anh ta, lão→ông ta in narrative lines only.
    Skips dialogue lines and compound nouns (y tá, y học, ông lão, trưởng lão...).
    Returns (new_text, n_replaced)."""
    lines = text.splitlines(keepends=True)
    total_replaced = 0
    result = []
    for line in lines:
        stripped = line.strip()
        if stripped.startswith(_DIALOGUE_STARTS):
            result.append(line)
            continue
        new_line = line
        for pat, replacement in _PRONOUN_FIXES:
            new_line, n = pat.subn(replacement, new_line)
            total_replaced += n
        for pat, replacement in _SAFE_PRONOUN_REPLACEMENTS:
            new_line, n = _replace_safe(new_line, pat, replacement)
            total_replaced += n
        result.append(new_line)
    return "".join(result), total_replaced


def is_strict_quality_gate(args: argparse.Namespace | None) -> bool:
    return str(getattr(args, "quality_gate", "block") or "block").lower() == "strict"


# 2nd-person address COARSENING. These need speaker/addressee/register binding, which is
# NOT available at this chapter-wide text mop: ngươi/mi are register-neutral archaic 2nd
# person, "mày" is coarse/hostile. Applying them unconditionally corrupts narration — the
# TP P1-Alpha.2 root cause (fix_western_register introduced 23/24 narration "mày" on the
# regressor). Gated OFF by POLISH_SAFE_REGISTER_MOP (default): preserved below when safe.
_SEMANTIC_ADDRESS_FIXES = (
    # Order: multi-word first so "các ngươi" does not become stiff "các mày".
    (re.compile(r"\bcác\s+ngươi\b", re.IGNORECASE), "chúng mày"),
    (re.compile(r"\bngươi\b", re.IGNORECASE), "mày"),
    (re.compile(r"\bmi\b", re.IGNORECASE), "mày"),
)
# Archaic 1st-person self-reference → neutral "ta". NOTE (GPT review, TP P1-Alpha.2): this is a
# SEMANTIC register transformation, not purely lexical — bổn tọa/lão tử carry status/age/arrogance
# nuance that "ta" erases. Kept applied in both modes for now (no refactor this milestone);
# flagged in the semantic-mutation backlog for future binding-aware handling.
_LEXICAL_SELF_FIXES = (
    (re.compile(r"\bbổn tọa\b", re.IGNORECASE), "ta"),
    (re.compile(r"\blão tử\b", re.IGNORECASE), "ta"),
)
# Back-compat: full ordered table (semantic address first, as the historical mop applied).
_WESTERN_REGISTER_WORD_FIXES = _SEMANTIC_ADDRESS_FIXES + _LEXICAL_SELF_FIXES
_DIALOGUE_BAN_RE = re.compile(r'"([^"\n]{0,400})"')


def fix_western_register_in_text(text: str) -> tuple[str, int]:
    """Deterministic register cleanup before quality gate.

    Default (POLISH_SAFE_REGISTER_MOP off): historical behavior — coarsens archaic 2nd-person
    ngươi/mi → mày and các ngươi → chúng mày, normalizes archaic self-reference, softens
    'bạn' → 'cậu' inside quotes.

    TP P1-Alpha.2 safe mode (flag on): the 2nd-person COARSENING is skipped because the mop
    has no speaker/addressee/register binding here and corrupts narration; the archaic forms
    are PRESERVED and the count logged UNKNOWN. Lexical self-reference and in-quote softening
    are unchanged. OFF by default → identical output to the historical mop.
    """
    if not text:
        return text, 0
    try:
        from genre_prompts import safe_register_mop_enabled

        safe = safe_register_mop_enabled()
    except Exception:  # noqa: BLE001
        safe = False

    total = 0
    if safe:
        preserved = sum(len(pat.findall(text)) for pat, _ in _SEMANTIC_ADDRESS_FIXES)
        if preserved:
            import logging

            logging.getLogger(__name__).info(
                "[REGISTER_MOP] safe mode: preserved %d unbound 2nd-person address form(s) "
                "(ngươi/mi/các ngươi) as UNKNOWN — not coarsened to mày",
                preserved,
            )
    else:
        for pat, repl in _SEMANTIC_ADDRESS_FIXES:
            text, n = pat.subn(repl, text)
            total += n

    for pat, repl in _LEXICAL_SELF_FIXES:
        text, n = pat.subn(repl, text)
        total += n

    def _fix_ban_in_quote(m: re.Match[str]) -> str:
        nonlocal total
        inner = m.group(1)
        new_inner, n = re.subn(r"\b[Bb]ạn\b", "cậu", inner)
        total += n
        return f'"{new_inner}"'

    text = _DIALOGUE_BAN_RE.sub(_fix_ban_in_quote, text)
    return text, total


def fix_pronouns_in_db(
    bad_rows: list[dict], dry_run: bool = True
) -> int:
    """
    Post-process: replace hắn→anh ta, nàng→cô ấy in polished_text_content.
    Safe for first-person stories where hắn/nàng always refer to secondary characters.
    Also updates polished file on disk if it exists.
    """
    rows_with_pronoun = [
        r for r in bad_rows
        if any("wrong_pronoun" in issue for issue in r.get("issues", []))
    ]
    if not rows_with_pronoun:
        print("[FIX-PRONOUNS] No chapters with wrong_pronoun issues.")
        return 0

    if dry_run:
        print(f"[DRY] Would fix pronouns in {len(rows_with_pronoun)} chapters")
        return len(rows_with_pronoun)

    fixed = 0
    with connect() as conn:
        for row in rows_with_pronoun:
            chapter_id = str(row.get("chapter_id") or "")
            if not chapter_id:
                continue
            db_row = conn.execute(
                "SELECT polished_text_content, polished_text_path FROM chapters WHERE id = %(id)s::uuid",
                {"id": chapter_id},
            ).fetchone()
            if not db_row:
                continue
            text = db_row["polished_text_content"] or ""
            if not text and db_row["polished_text_path"]:
                p = Path(db_row["polished_text_path"])
                if not p.is_absolute():
                    p = ROOT / p
                try:
                    text = p.read_text(encoding="utf-8")
                except OSError:
                    pass
            if not text:
                print(f"  ch{row['chapter_number']:04d}: no content, skipping")
                continue

            new_text, n = _fix_pronouns_in_text(text)
            if n == 0:
                continue

            conn.execute(
                "UPDATE chapters SET polished_text_content = %(content)s WHERE id = %(id)s::uuid",
                {"content": new_text, "id": chapter_id},
            )
            # Also fix on disk if file exists
            p_path = db_row["polished_text_path"] or ""
            if p_path:
                p = Path(p_path) if Path(p_path).is_absolute() else ROOT / p_path
                if p.exists():
                    p.write_text(new_text, encoding="utf-8")
            print(f"  ch{row['chapter_number']:04d}: replaced {n} pronoun(s)")
            fixed += 1

    return fixed


# ── CLI ──────────────────────────────────────────────────────────────────────

def main() -> None:
    parser = argparse.ArgumentParser(description="Scan polished chapter quality")
    parser.add_argument("--story-id", required=True)
    parser.add_argument("--from-chapter", type=int, default=0)
    parser.add_argument("--to-chapter", type=int, default=0)
    parser.add_argument("--char-map", default="", help="Path to char map file")
    parser.add_argument("--story-memory-dir", default="",
                        help="Override story memory dir (mặc định: convention story_data/story_memory/{story_id}-{slug})")
    parser.add_argument("--genre", default="", help="Override genre for checks")
    parser.add_argument("--repolish-bad", action="store_true",
                        help="Mark chapters with issues as is_polished=False so workers reprocess")
    parser.add_argument("--retranslate-bad", action="store_true",
                        help="Full re-translate: delete polished files, reset DB flags, re-enqueue jobs")
    parser.add_argument(
        "--confirm",
        action="store_true",
        help="Required with --retranslate-bad (non-dry-run) to wipe polished_text_content",
    )
    parser.add_argument("--fix-pronouns", action="store_true",
                        help="Post-process: replace hắn→anh ta, nàng→cô ấy in narrative lines (DB update)")
    parser.add_argument("--issue-filter", default="",
                        help="Comma-separated issue types to filter on (e.g. not_vietnamese,forbidden_term)")
    parser.add_argument("--dry-run", action="store_true",
                        help="With --repolish-bad/--retranslate-bad/--fix-pronouns: show what would happen")
    parser.add_argument("--force-running", action="store_true",
                        help="Also reset currently-running jobs (risk of race; use only when workers are stopped)")
    parser.add_argument("--min-issues", type=int, default=1,
                        help="Min number of issues to flag a chapter (default: 1)")
    parser.add_argument("--llm-judge", action="store_true",
                        help="Chạy LLM judge (sampled semantic QA) trên mỗi chapter — chậm, "
                             "+1 Ollama call/chapter. Kết quả là warnings (judge:*) — kết hợp "
                             "--issue-filter judge: nếu muốn act.")
    parser.add_argument("--ollama-url", default="http://127.0.0.1:11434")
    parser.add_argument("--judge-model", default="qwen3:14b")
    args = parser.parse_args()

    # Auto-find char map + genre from DB metadata (root: no western_fantasy drift)
    char_map = args.char_map
    genre = args.genre
    if not char_map or not genre:
        with connect() as conn:
            rows = conn.execute(
                """
                SELECT
                  metadata->>'char_map_content' AS cm_content,
                  metadata->>'char_map_path' AS cmp,
                  coalesce(
                    nullif(metadata->>'pipeline_genre', ''),
                    nullif(metadata->>'genre', '')
                  ) AS meta_genre
                FROM stories WHERE id = %(id)s
                """,
                {"id": args.story_id},
            ).fetchall()
            if rows:
                row = rows[0]
                if not char_map and row.get("cm_content"):
                    char_map = str(row["cm_content"])
                elif not char_map and row.get("cmp"):
                    cmp = row["cmp"]
                    p = Path(cmp) if Path(cmp).is_absolute() else ROOT / cmp
                    if p.exists():
                        char_map = str(p)
                if not genre and row.get("meta_genre"):
                    genre = str(row["meta_genre"])

    if not genre and char_map and not str(char_map).lstrip().startswith("##"):
        from genre_prompts import infer_genre_from_char_map, load_char_map
        genre = infer_genre_from_char_map(load_char_map(char_map))
    elif not genre and char_map and str(char_map).lstrip().startswith("##"):
        from genre_prompts import infer_genre_from_char_map
        genre = infer_genre_from_char_map(char_map)
    if not genre:
        with connect() as conn:
            rows = conn.execute(
                "SELECT src.code AS source_code, s.language FROM stories s JOIN sources src ON src.id = s.source_id WHERE s.id = %(id)s",
                {"id": args.story_id},
            ).fetchall()
            if rows:
                from genre_prompts import detect_genre
                genre = detect_genre("", raw_language=rows[0]["language"] or "", source_code=rows[0]["source_code"] or "")

    print(f"[SCAN] story={args.story_id} genre={genre!r} char_map={'yes' if char_map else 'no'}")

    judge_fn = None
    if args.llm_judge:
        from llm_quality_judge import judge_chapter_quality

        def judge_fn(src: str, out: str, chapter_id: str):
            return judge_chapter_quality(
                src, out, genre=genre, ollama_url=args.ollama_url,
                model=args.judge_model, seed=chapter_id,
            )

    bad = scan_story(
        args.story_id,
        from_ch=args.from_chapter,
        to_ch=args.to_chapter,
        char_map_path=char_map,
        genre=genre,
        story_memory_dir=args.story_memory_dir,
        judge_fn=judge_fn,
    )

    bad = [r for r in bad if len(r["issues"]) >= args.min_issues]

    # Apply --issue-filter if specified
    issue_filter = [s.strip() for s in args.issue_filter.split(",") if s.strip()]
    if issue_filter:
        bad = [
            r for r in bad
            if any(any(f in issue for f in issue_filter) for issue in r["issues"])
        ]

    if not bad:
        print("[OK] Không tìm thấy chapter nào có vấn đề.")
        return

    n_blocking = sum(1 for r in bad if r.get("blocking"))
    print(f"\n[ISSUES] {len(bad)} chapter(s) có vấn đề ({n_blocking} blocking):\n")
    for r in bad:
        parts = []
        if r.get("blocking"):
            parts.append("BLOCK: " + ", ".join(r["blocking"]))
        if r.get("warnings"):
            parts.append("warn: " + ", ".join(r["warnings"]))
        print(f"  ch{r['chapter_number']:04d}: {' | '.join(parts) or ', '.join(r['issues'])}")

    # Actions chỉ áp dụng cho chapters có blocking issue — warnings (length_ratio_low,
    # source_unavailable...) không tự trigger retranslate. Nếu user truyền --issue-filter
    # thì coi như chủ động chọn, dùng nguyên list đã filter.
    if not issue_filter:
        actionable = [r for r in bad if r.get("blocking")]
        if len(actionable) != len(bad) and (args.retranslate_bad or args.repolish_bad):
            print(f"\n[NOTE] {len(bad) - len(actionable)} chapter(s) chỉ có warnings — bỏ qua khi "
                  f"retranslate/repolish (dùng --issue-filter để chọn warnings cụ thể).")
        bad = actionable if (args.retranslate_bad or args.repolish_bad) else bad
        if not bad and (args.retranslate_bad or args.repolish_bad):
            print("[OK] Không có chapter nào với blocking issue.")
            return

    if args.fix_pronouns:
        n = fix_pronouns_in_db(bad, dry_run=args.dry_run)
        action = "Would fix" if args.dry_run else "Fixed"
        print(f"\n[FIX-PRONOUNS] {action} pronouns in {n} chapters.")
    elif args.retranslate_bad:
        n = retranslate_bad_chapters(
            bad,
            dry_run=args.dry_run,
            force_running=args.force_running,
            confirm=args.confirm,
            story_id=args.story_id,
        )
        if not args.dry_run:
            if n:
                print(f"\n[DONE] {n} chapters queued for re-translation via job queue.")
            elif not args.confirm:
                print("\n[ABORT] Pass --confirm to wipe polished and retranslate.")
    elif args.repolish_bad:
        ids = [r["chapter_id"] for r in bad if r.get("chapter_id")]
        n = reset_polished_for_repolish(ids, dry_run=args.dry_run, force_running=args.force_running)
        action = "Would reset" if args.dry_run else "Reset"
        print(f"\n[REPOLISH] {action} is_polished=False + re-queued jobs cho {n} chapters → workers sẽ repolish")


if __name__ == "__main__":
    main()
