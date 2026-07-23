"""Ollama prompt synthesis + genre style for SDXL story covers."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

import requests

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from genre_prompts import (  # noqa: E402
    GENRE_DO_THI,
    GENRE_HE_THONG,
    GENRE_HUYEN_HUYEN,
    GENRE_KIEM_HIEP,
    GENRE_KOREAN_CULTIVATION,
    GENRE_LANG_MAN,
    GENRE_MAT_THE,
    GENRE_TIEN_HIEP,
    GENRE_VONG_DU,
    GENRE_WESTERN_FANTASY,
    GENRE_XUYEN_KHONG,
    resolve_genre_from_context,
)
from story_db.story_pipeline_db import repository as repo  # noqa: E402
from story_db.story_pipeline_db.db import connect  # noqa: E402

INK_LORA_GENRES = frozenset({GENRE_TIEN_HIEP, GENRE_HUYEN_HUYEN, GENRE_KIEM_HIEP})

DEFAULT_NEGATIVE = (
    "text, letters, watermark, signature, title, logo, barcode, "
    "lowres, blurry, bad anatomy, extra fingers, deformed, cropped, worst quality"
)

GENRE_STYLE_PREAMBLE: dict[str, str] = {
    GENRE_TIEN_HIEP: (
        "Chinese xianxia novel cover, majestic immortal mountains, flowing spiritual energy, "
        "epic fantasy atmosphere, oil painting and ink wash blend,"
    ),
    GENRE_HUYEN_HUYEN: (
        "epic fantasy novel cover, mystical realm, dramatic skies, cinematic lighting,"
    ),
    GENRE_KIEM_HIEP: (
        "wuxia novel cover, misty bamboo and mountains, lone swordsman silhouette, ink painting mood,"
    ),
    GENRE_HE_THONG: (
        "system fantasy novel cover, glowing UI HUD accents subtle, modern fantasy hero stance,"
    ),
    GENRE_DO_THI: (
        "modern urban novel cover, city night lights, contemporary mood, photographic soft lighting,"
    ),
    GENRE_XUYEN_KHONG: (
        "isekai portal fantasy cover, two-world contrast, dramatic transition light,"
    ),
    GENRE_MAT_THE: (
        "post-apocalyptic novel cover, desolate ruins, tense atmosphere, muted colors,"
    ),
    GENRE_VONG_DU: (
        "VRMMO fantasy novel cover, game-world vista, magical armor silhouette,"
    ),
    GENRE_LANG_MAN: (
        "romance novel cover, soft lighting, emotional atmosphere, elegant composition,"
    ),
    GENRE_WESTERN_FANTASY: (
        "western fantasy novel cover, medieval-inspired landscape, knightly mood, cinematic painting,"
    ),
    GENRE_KOREAN_CULTIVATION: (
        "korean murim cultivation novel cover, martial aura, misty peaks, dramatic tension,"
    ),
}

COVER_SYSTEM = """You write English Stable Diffusion XL prompts for book covers.
Return ONLY valid JSON: {"positive":"...","negative":"..."}.
Rules:
- positive: one detailed visual scene (mood, setting, composition, lighting, art medium).
- No readable text, letters, titles, logos, or watermarks on the image.
- Do not spell character names as typography; describe appearance/scene only.
- Prefer portrait book-cover composition, centered subject, high quality.
- negative: artifacts to avoid (include text/watermark/signature)."""

COVER_USER = """Story title: {title}
Genre: {genre}
Description: {description}
Character map (excerpt): {char_map}
Chapter samples:
{samples}

Write SDXL positive + negative prompts as JSON.
"""


def uses_ink_lora(genre: str) -> bool:
    return genre in INK_LORA_GENRES


def style_preamble(genre: str) -> str:
    return GENRE_STYLE_PREAMBLE.get(genre) or GENRE_STYLE_PREAMBLE[GENRE_HUYEN_HUYEN]


def workflow_name_for_genre(genre: str) -> str:
    if uses_ink_lora(genre):
        return "cover_sdxl_ink_api.json"
    return "cover_sdxl_api.json"


def compact_char_map(text: str, limit: int = 1200) -> str:
    text = (text or "").strip()
    if not text:
        return "(none)"
    if len(text) <= limit:
        return text
    return text[:limit].rstrip() + "\n…"


def parse_prompt_json(content: str) -> dict[str, str]:
    """Parse LLM output into {positive, negative}. Raises ValueError if unusable."""
    content = re.sub(r"<think>.*?</think>\s*", "", content or "", flags=re.DOTALL | re.IGNORECASE)
    content = content.strip()
    content = re.sub(r"^```(?:json)?\s*", "", content, flags=re.IGNORECASE)
    content = re.sub(r"\s*```$", "", content)

    data: Any = None
    try:
        data = json.loads(content)
    except json.JSONDecodeError:
        m = re.search(r"\{[\s\S]+\}", content)
        if m:
            try:
                data = json.loads(m.group())
            except json.JSONDecodeError:
                data = None

    if not isinstance(data, dict):
        raise ValueError("prompt JSON is not an object")

    positive = str(data.get("positive") or "").strip()
    negative = str(data.get("negative") or "").strip()
    if not positive:
        raise ValueError("prompt JSON missing positive")
    if not negative:
        negative = DEFAULT_NEGATIVE
    return {"positive": positive, "negative": negative}


def build_final_prompts(genre: str, llm: dict[str, str]) -> dict[str, str]:
    preamble = style_preamble(genre)
    positive = f"{preamble} {llm['positive'].strip()}"
    if "no text" not in positive.lower() and "without text" not in positive.lower():
        positive = f"{positive.rstrip('., ')}, book cover, no text, no watermark"
    negative = llm["negative"].strip() or DEFAULT_NEGATIVE
    for token in ("text", "watermark", "signature"):
        if token not in negative.lower():
            negative = f"{negative}, {token}"
    return {"positive": positive, "negative": negative}


def unload_ollama_model(base_url: str, model: str) -> None:
    try:
        requests.post(
            base_url.rstrip("/") + "/api/generate",
            json={"model": model, "keep_alive": 0},
            timeout=30,
        )
    except Exception:
        pass


def call_ollama_cover_prompt(
    *,
    base_url: str,
    model: str,
    title: str,
    genre: str,
    description: str,
    char_map: str,
    samples: str,
    temperature: float = 0.4,
    num_ctx: int = 8192,
    timeout: int = 300,
) -> dict[str, str]:
    url = base_url.rstrip("/") + "/api/chat"
    payload = {
        "model": model,
        "stream": False,
        "messages": [
            {"role": "system", "content": COVER_SYSTEM},
            {
                "role": "user",
                "content": COVER_USER.format(
                    title=title or "(untitled)",
                    genre=genre or "unknown",
                    description=(description or "(none)")[:1500],
                    char_map=compact_char_map(char_map),
                    samples=(samples or "(none)")[:4000],
                ),
            },
        ],
        "options": {"temperature": temperature, "num_ctx": num_ctx},
        "keep_alive": "5m",
    }
    resp = requests.post(url, json=payload, timeout=timeout)
    resp.raise_for_status()
    content = resp.json().get("message", {}).get("content", "")
    try:
        return parse_prompt_json(content)
    except ValueError:
        # Fallback: treat whole cleaned text as positive
        cleaned = re.sub(r"<think>.*?</think>\s*", "", content or "", flags=re.DOTALL | re.IGNORECASE).strip()
        if cleaned:
            return {"positive": cleaned[:800], "negative": DEFAULT_NEGATIVE}
        raise


def load_story(
    *,
    story_id: str = "",
    story_title: str = "",
    slug: str = "",
) -> dict[str, Any]:
    if story_id:
        return repo.get_story_by_id(story_id)
    if slug:
        with connect() as conn:
            row = conn.execute(
                """
                SELECT s.*, src.code AS source_code
                FROM stories s
                JOIN sources src ON src.id = s.source_id
                WHERE s.slug = %s AND s.is_active = TRUE
                LIMIT 1
                """,
                (slug,),
            ).fetchone()
        if not row:
            raise ValueError(f"No story with slug={slug!r}")
        return dict(row)
    if story_title:
        rows = repo.find_stories(title_contains=story_title, limit=5)
        if not rows:
            raise ValueError(f"No story matching title={story_title!r}")
        return rows[0]
    raise ValueError("Need --story-id, --story-title, or --slug")


def list_stories_missing_cover(
    *,
    limit: int = 10,
    min_chapters: int = 1,
    missing_local: bool = False,
) -> list[dict[str, Any]]:
    """Stories needing covers.

    - default: blank ``cover_image_url`` only
    - ``missing_local``: blank OR not a local ``/covers/...`` path (replace remote CDN URLs)
    """
    limit = max(1, int(limit))
    min_chapters = max(0, int(min_chapters))
    if missing_local:
        url_pred = (
            "(s.cover_image_url IS NULL OR btrim(s.cover_image_url) = '' "
            "OR s.cover_image_url !~ '^/covers/')"
        )
    else:
        url_pred = "(s.cover_image_url IS NULL OR btrim(s.cover_image_url) = '')"
    with connect() as conn:
        rows = conn.execute(
            f"""
            SELECT s.*, src.code AS source_code
            FROM stories s
            JOIN sources src ON src.id = s.source_id
            WHERE s.is_active = TRUE
              AND {url_pred}
              AND COALESCE(s.total_chapters, 0) >= %s
            ORDER BY COALESCE(s.total_chapters, 0) DESC, s.updated_at DESC
            LIMIT %s
            """,
            (min_chapters, limit),
        ).fetchall()
    return [dict(r) for r in rows]


def fetch_chapter_samples(story_id: str, *, max_chapters: int = 2, max_chars: int = 1800) -> str:
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT chapter_number,
                   COALESCE(
                     NULLIF(btrim(polished_text_content), ''),
                     NULLIF(btrim(translated_text_content), ''),
                     NULLIF(btrim(raw_text_content), '')
                   ) AS body
            FROM chapters
            WHERE story_id = %s::uuid
              AND COALESCE(
                    NULLIF(btrim(polished_text_content), ''),
                    NULLIF(btrim(translated_text_content), ''),
                    NULLIF(btrim(raw_text_content), '')
                  ) IS NOT NULL
            ORDER BY chapter_number ASC
            LIMIT %s
            """,
            (story_id, max_chapters),
        ).fetchall()
    parts: list[str] = []
    budget = max_chars
    for row in rows:
        body = (row["body"] or "").strip()
        if not body or budget <= 0:
            continue
        chunk = body[:budget]
        parts.append(f"[ch{row['chapter_number']}]\n{chunk}")
        budget -= len(chunk)
    return "\n\n".join(parts) if parts else "(no chapter text)"


def resolve_story_genre(story: dict[str, Any]) -> str:
    meta = story.get("metadata") or {}
    if not isinstance(meta, dict):
        meta = {}
    char_map = str(meta.get("char_map_content") or "")
    category = ""
    # category may live on story via join elsewhere; optional fields:
    for key in ("category", "primary_category", "rank_name"):
        if story.get(key):
            category = str(story[key])
            break
    return resolve_genre_from_context(
        category=category,
        raw_language=str(story.get("language") or ""),
        source_code=str(story.get("source_code") or ""),
        char_map=char_map,
        title=str(story.get("display_title") or story.get("title") or ""),
        description=str(story.get("description") or ""),
    )


def synthesize_cover_prompts(
    story: dict[str, Any],
    *,
    ollama_url: str,
    model: str,
    ollama_timeout: int = 300,
) -> tuple[str, dict[str, str], dict[str, str]]:
    """Return (genre, llm_raw, final_prompts)."""
    genre = resolve_story_genre(story)
    meta = story.get("metadata") if isinstance(story.get("metadata"), dict) else {}
    char_map = str((meta or {}).get("char_map_content") or "")
    samples = fetch_chapter_samples(str(story["id"]))
    llm = call_ollama_cover_prompt(
        base_url=ollama_url,
        model=model,
        title=str(story.get("display_title") or story.get("title") or ""),
        genre=genre,
        description=str(story.get("description") or ""),
        char_map=char_map,
        samples=samples,
        timeout=ollama_timeout,
    )
    final = build_final_prompts(genre, llm)
    return genre, llm, final
