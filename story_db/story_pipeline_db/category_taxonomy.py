"""Canonical browse taxonomy for stories.

Separates source crawl tags from reader-facing genres. Used by
``sync_story_categories`` and backfill scripts.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Iterable

# Stable browse slugs (seeded in migration 028). Order = primary pick priority
# when multiple map (lower index = preferred for primary_category_id).
BROWSE_GENRES: tuple[tuple[str, str], ...] = (
    ("tien-hiep", "Tiên Hiệp"),
    ("huyen-huyen", "Huyền Huyễn"),
    ("kiem-hiep", "Kiếm Hiệp"),
    ("he-thong", "Hệ Thống"),
    ("vong-du", "Võng Du"),
    ("xuyen-khong", "Xuyên Không"),
    ("xuyen-nhanh", "Xuyên Nhanh"),
    ("trong-sinh", "Trọng Sinh"),
    ("mat-the", "Mạt Thế"),
    ("do-thi", "Đô Thị"),
    ("ngon-tinh", "Ngôn Tình"),
    ("dam-my", "Đam Mỹ"),
    ("bach-hop", "Bách Hợp"),
    ("khoa-huyen", "Khoa Huyễn"),
    ("lich-su", "Lịch Sử"),
    ("quan-truong", "Quan Trường"),
    ("light-novel", "Light Novel"),
    ("phuong-tay", "Phương Tây"),
    ("hai-huoc", "Hài Hước"),
    ("linh-di", "Linh Dị"),
    ("khac", "Khác"),
)

BROWSE_SLUGS: frozenset[str] = frozenset(slug for slug, _ in BROWSE_GENRES)
PRIMARY_FALLBACK_SLUG = "khac"

# Browse slug → genre_prompts pipeline genre key
CANONICAL_TO_PIPELINE: dict[str, str] = {
    "tien-hiep": "tien_hiep",
    "huyen-huyen": "huyen_huyen",
    "kiem-hiep": "kiem_hiep",
    "he-thong": "he_thong",
    "vong-du": "vong_du",
    "xuyen-khong": "xuyen_khong",
    "xuyen-nhanh": "xuyen_khong",
    "trong-sinh": "xuyen_khong",
    "mat-the": "mat_the",
    "do-thi": "do_thi",
    "ngon-tinh": "lang_man",
    "dam-my": "lang_man",
    "bach-hop": "lang_man",
    "khoa-huyen": "western_fantasy",
    "lich-su": "do_thi",
    "quan-truong": "do_thi",
    "light-novel": "western_fantasy",
    "phuong-tay": "western_fantasy",
    "hai-huoc": "western_fantasy",
    "linh-di": "huyen_huyen",
    "khac": "",
}

_JUNK_EXACT: frozenset[str] = frozenset(
    {
        "original",
        "fan fiction",
        "fanfiction",
        "english",
        "royal road",
        "ongoing",
        "completed",
        "complete",
        "hiatus",
        "dropped",
        "stub",
        "male lead",
        "female lead",
        "strong lead",
        "anti-hero lead",
        "attractive lead",
        "multiple lead characters",
        "non-human lead",
        "romance subplot",
        "slice of life",
        "war and military",
        "school life",
        "secret identity",
        "multiple lovers",
        "strategy",
        "psychological",
        "progression",
        "action",
        "adventure",
        "drama",
        "mystery",
        "comedy",
        "supernatural",
        "magic",
        "mythos",
        "grimdark",
        "high fantasy",
        "urban fantasy",
        "contemporary",
        "classic",
        "korean",
        "naver series",
        "웹소설",
        "author_seed",
    }
)

_JUNK_RE = re.compile(
    r"^(\d+\s+chapters?|chapters?\s*:?\s*\d+|status\s*:.*)$",
    re.IGNORECASE,
)

# Normalized (ascii-folded lower) source tag → browse slug
_SOURCE_ALIASES: dict[str, str] = {
    # VI
    "tien hiep": "tien-hiep",
    "tien-hiep": "tien-hiep",
    "truyen tien hiep": "tien-hiep",
    "huyen huyen": "huyen-huyen",
    "huyen-huyen": "huyen-huyen",
    "truyen huyen huyen": "huyen-huyen",
    "kiem hiep": "kiem-hiep",
    "kiem-hiep": "kiem-hiep",
    "truyen kiem hiep": "kiem-hiep",
    "vo hiep": "kiem-hiep",
    "do thi": "do-thi",
    "do-thi": "do-thi",
    "ngon tinh": "ngon-tinh",
    "ngon-tinh": "ngon-tinh",
    "dam my": "dam-my",
    "dam-my": "dam-my",
    "bach hop": "bach-hop",
    "bach-hop": "bach-hop",
    "he thong": "he-thong",
    "he-thong": "he-thong",
    "vong du": "vong-du",
    "vong-du": "vong-du",
    "game": "vong-du",
    "xuyen khong": "xuyen-khong",
    "xuyen-khong": "xuyen-khong",
    "xuyen nhanh": "xuyen-nhanh",
    "xuyen-nhanh": "xuyen-nhanh",
    "trong sinh": "trong-sinh",
    "trong-sinh": "trong-sinh",
    "mat the": "mat-the",
    "mat-the": "mat-the",
    "khoa huyen": "khoa-huyen",
    "khoa-huyen": "khoa-huyen",
    "lich su": "lich-su",
    "lich-su": "lich-su",
    "quan truong": "quan-truong",
    "quan-truong": "quan-truong",
    "hai huoc": "hai-huoc",
    "hai-huoc": "hai-huoc",
    "linh di": "linh-di",
    "linh-di": "linh-di",
    "light novel": "light-novel",
    "phuong tay": "phuong-tay",
    # EN / RR
    "fantasy": "phuong-tay",
    "litrpg": "he-thong",
    "lit rpg": "he-thong",
    "gamelit": "he-thong",
    "game lit": "he-thong",
    "system": "he-thong",
    "isekai": "xuyen-khong",
    "portal fantasy": "xuyen-khong",
    "portal fantasy / isekai": "xuyen-khong",
    "reincarnation": "trong-sinh",
    "rebirth": "trong-sinh",
    "regression": "trong-sinh",
    "regressor": "trong-sinh",
    "time loop": "trong-sinh",
    "cultivation": "tien-hiep",
    "xianxia": "tien-hiep",
    "wuxia": "kiem-hiep",
    "martial arts": "kiem-hiep",
    "apocalypse": "mat-the",
    "post apocalyptic": "mat-the",
    "post-apocalyptic": "mat-the",
    "sci-fi": "khoa-huyen",
    "scifi": "khoa-huyen",
    "science fiction": "khoa-huyen",
    "space opera": "khoa-huyen",
    "romance": "ngon-tinh",
    "horror": "linh-di",
    "virtual reality": "vong-du",
    "vrmmo": "vong-du",
    "kingdom building": "phuong-tay",
    "super heroes": "do-thi",
    "superheroes": "do-thi",
    "korean web novel": "light-novel",
    # CN
    "xuanhuan": "huyen-huyen",
    "xianxia novel": "tien-hiep",
    "都市": "do-thi",
    "玄幻": "huyen-huyen",
    "仙侠": "tien-hiep",
    "武侠": "kiem-hiep",
    "科幻": "khoa-huyen",
    "历史": "lich-su",
    "言情": "ngon-tinh",
    "耽美": "dam-my",
    "系统": "he-thong",
    "网游": "vong-du",
    "穿越": "xuyen-khong",
    "重生": "trong-sinh",
    "末世": "mat-the",
}


def normalize_tag(value: str) -> str:
    compact = re.sub(r"\s+", " ", value or "").strip().lower()
    ascii_value = unicodedata.normalize("NFKD", compact).encode("ascii", "ignore").decode("ascii")
    return ascii_value if ascii_value else compact


def is_junk_tag(name: str) -> bool:
    normalized = normalize_tag(name)
    if not normalized:
        return True
    if normalized in _JUNK_EXACT:
        return True
    if _JUNK_RE.match(normalized):
        return True
    if normalized in {"english", "royal road", "original", "ongoing", "completed"}:
        return True
    return False


def map_tag_to_canonical(name: str) -> str | None:
    """Map one source tag to a browse slug, or None if junk/unmapped."""
    if is_junk_tag(name):
        return None
    raw = (name or "").strip()
    if not raw:
        return None
    # Already a browse slug
    slug_guess = re.sub(r"[^a-z0-9]+", "-", normalize_tag(raw)).strip("-")
    if slug_guess in BROWSE_SLUGS and slug_guess != PRIMARY_FALLBACK_SLUG:
        return slug_guess
    normalized = normalize_tag(raw)
    if normalized in _SOURCE_ALIASES:
        return _SOURCE_ALIASES[normalized]
    # Soft contains only for longer aliases (avoid "game" matching random words)
    for alias, slug in _SOURCE_ALIASES.items():
        if len(alias) >= 6 and alias in normalized:
            return slug
    return None


# Tags that are strong genre signals when present early.
_STRONG_NORMALIZED: frozenset[str] = frozenset(
    {
        "cultivation",
        "xianxia",
        "wuxia",
        "litrpg",
        "lit rpg",
        "gamelit",
        "game lit",
        "isekai",
        "portal fantasy",
        "portal fantasy / isekai",
        "reincarnation",
        "regression",
        "regressor",
        "time loop",
        "apocalypse",
        "post apocalyptic",
        "post-apocalyptic",
        "tien hiep",
        "kiem hiep",
        "huyen huyen",
        "he thong",
        "ngon tinh",
        "xuyen khong",
        "xuyen nhanh",
        "trong sinh",
        "mat the",
        "do thi",
    }
)
_WEAK_NORMALIZED: frozenset[str] = frozenset(
    {
        "fantasy",
        "romance",
        "super heroes",
        "superheroes",
        "adventure",  # junk already but keep
        "comedy",
        "drama",
        "mystery",
        "magic",
    }
)
# CN-flavored browse slugs: demote on EN sources unless title supports them.
_CN_BROWSE_SLUGS: frozenset[str] = frozenset({"tien-hiep", "kiem-hiep", "huyen-huyen"})


def map_source_tags_to_canonical(
    names: Iterable[str],
    *,
    max_genres: int = 3,
    title: str = "",
    description: str = "",
    source_code: str = "",
    language: str = "",
) -> list[str]:
    """Map source tags → browse slugs by position-weighted score (not raw priority)."""
    scores: dict[str, float] = {}
    name_list = [n for n in names if n and str(n).strip()]
    # Royal Road mega-tag soup: only consider the first N non-junk mappable tags' positions
    # but still scan all for strong signals with heavy position decay.
    for index, name in enumerate(name_list):
        slug = map_tag_to_canonical(name)
        if not slug:
            continue
        normalized = normalize_tag(name)
        weight = 1.0 / (1.0 + index * 0.2)
        if normalized in _STRONG_NORMALIZED:
            weight += 0.6
        if normalized in _WEAK_NORMALIZED:
            weight *= 0.45
        scores[slug] = scores.get(slug, 0.0) + weight

    # Title/description boost
    for slug in infer_canonical_from_text(title, description, max_genres=5):
        scores[slug] = scores.get(slug, 0.0) + 1.2

    lang = (language or "").lower()[:2]
    src = (source_code or "").lower()
    is_en = lang == "en" or src in {
        "royalroad",
        "lightnovelpub",
        "wetriedtls",
        "scribblehub",
        "hostednovel",
        "skydemonorder",
        "fanmtl",
        "novelfire",
    }
    if is_en:
        title_hints = set(infer_canonical_from_text(title, description, max_genres=5))
        for slug in list(scores):
            if slug in _CN_BROWSE_SLUGS and slug not in title_hints:
                scores[slug] *= 0.25

    priority = {slug: i for i, (slug, _) in enumerate(BROWSE_GENRES)}
    ranked = sorted(scores.keys(), key=lambda s: (-scores[s], priority.get(s, 999)))
    if max_genres > 0:
        ranked = ranked[:max_genres]
    return ranked


def pick_primary(canonical_slugs: Iterable[str]) -> str:
    """Pick primary browse slug; list is assumed score-ordered; fallback ``khac``."""
    for slug in canonical_slugs:
        if slug in BROWSE_SLUGS and slug != PRIMARY_FALLBACK_SLUG:
            return slug
        if slug == PRIMARY_FALLBACK_SLUG:
            return slug
    return PRIMARY_FALLBACK_SLUG


def canonical_to_pipeline_genre(slug: str) -> str:
    return CANONICAL_TO_PIPELINE.get(slug, "")


def browse_display_name(slug: str) -> str:
    for s, name in BROWSE_GENRES:
        if s == slug:
            return name
    return slug


def browse_normalized_name(slug: str) -> str:
    """Stable normalized_name for browse rows (matches migration 028 seed).

    Do not derive from display name via ASCII fold — e.g. ``Đô Thị`` folds to
  ``o thi`` and collides with legacy ``slugify_category`` rows like ``o-thi``.
    """
    return slug.replace("-", " ")


# Title/description keyword hints when category text is empty (VI + EN + CN).
_TITLE_HINTS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("tiên hiệp", "tu tiên", "xianxia", "cultivation", "修仙", "仙侠"), "tien-hiep"),
    (("kiếm hiệp", "võ hiệp", "wuxia", "武侠"), "kiem-hiep"),
    (("huyền huyễn", "xuanhuan", "玄幻"), "huyen-huyen"),
    (("hệ thống", "system", "litrpg", "gamelit"), "he-thong"),
    (("võng du", "vrmmo", "网游"), "vong-du"),
    (("xuyên nhanh",), "xuyen-nhanh"),
    (("xuyên không", "isekai", "transmigrat", "穿越"), "xuyen-khong"),
    (("trọng sinh", "reincarnat", "reborn", "rebirth", "regressor", "regression", "hồi quy", "重生"), "trong-sinh"),
    (("mạt thế", "apocalypse", "末世"), "mat-the"),
    (("đam mỹ", "bl ", " boys' love", "耽美"), "dam-my"),
    (("bách hợp", "yuri", "gl "), "bach-hop"),
    (("ngôn tình", "romance"), "ngon-tinh"),
    (("đô thị", "urban", "都市"), "do-thi"),
    (("khoa huyễn", "sci-fi", "science fiction", "科幻"), "khoa-huyen"),
    (("quan trường",), "quan-truong"),
    (("lịch sử", "historical"), "lich-su"),
    (("linh dị", "horror", "ghost"), "linh-di"),
    (("hài hước", "comedy"), "hai-huoc"),
    (("light novel", "web novel"), "light-novel"),
)


def infer_canonical_from_text(*parts: str, max_genres: int = 3) -> list[str]:
    """Infer browse slugs from title/description when tags are missing."""
    combined = " ".join(p for p in parts if p).lower()
    if not combined:
        return []
    found: list[str] = []
    seen: set[str] = set()
    for keywords, slug in _TITLE_HINTS:
        if slug in seen:
            continue
        if any(kw in combined for kw in keywords):
            seen.add(slug)
            found.append(slug)
    priority = {slug: i for i, (slug, _) in enumerate(BROWSE_GENRES)}
    found.sort(key=lambda s: priority.get(s, 999))
    return found[:max_genres] if max_genres > 0 else found


def collect_canonical_slugs(
    *,
    category: str = "",
    tags: Iterable[str] | None = None,
    title: str = "",
    description: str = "",
    source_code: str = "",
    language: str = "",
    max_genres: int = 3,
) -> list[str]:
    """Map category/tags with scoring; fall back to title/description hints."""
    names: list[str] = []
    if category:
        names.extend(
            re.sub(r"\s+", " ", part).strip()
            for part in re.split(r"[,，/|;；、·]+", category)
            if re.sub(r"\s+", " ", part).strip()
        )
    for tag in tags or []:
        if isinstance(tag, str) and tag.strip():
            names.append(tag.strip())
    # Dedupe preserving order
    names = list(dict.fromkeys(names))
    mapped = map_source_tags_to_canonical(
        names,
        max_genres=max_genres,
        title=title,
        description=description,
        source_code=source_code,
        language=language,
    )
    if mapped:
        return mapped
    return infer_canonical_from_text(title, description, max_genres=max_genres)