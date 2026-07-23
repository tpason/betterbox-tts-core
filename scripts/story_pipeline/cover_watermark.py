"""Post-render text overlays for story covers (Pillow).

- Title: readable story name (book-cover style)
- Watermark: subtle corner mark (default ``yuki``)
"""
from __future__ import annotations

import io
import textwrap
from pathlib import Path
from typing import Literal

from PIL import Image, ImageDraw, ImageFont

Corner = Literal["br", "bl", "tr", "tl"]

_FONTS_DIR = Path(__file__).resolve().parent / "fonts"

# Bookish display fonts. Playfair for Latin titles; Noto Serif Display for VI/CJK-safe.
_TITLE_FONT_LATIN = (
    str(_FONTS_DIR / "PlayfairDisplay-Bold.ttf"),
    "/usr/share/fonts/truetype/noto/NotoSerifDisplay-Bold.ttf",
    "/usr/share/fonts/truetype/noto/NotoSerif-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf",
)
_TITLE_FONT_EXTENDED = (
    "/usr/share/fonts/truetype/noto/NotoSerifDisplay-Bold.ttf",
    "/usr/share/fonts/truetype/noto/NotoSerif-Bold.ttf",
    "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
    str(_FONTS_DIR / "PlayfairDisplay-Bold.ttf"),
)
_WATERMARK_FONTS = (
    "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "DejaVuSans.ttf",
)


def _needs_extended_script(text: str) -> bool:
    """True when title has characters beyond basic Latin (e.g. Vietnamese)."""
    return any(ord(ch) > 0x024F for ch in text if not ch.isspace())


def _load_font(size: int, *, for_title: bool = False, text: str = "") -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    if for_title:
        candidates = _TITLE_FONT_EXTENDED if _needs_extended_script(text) else _TITLE_FONT_LATIN
    else:
        candidates = _WATERMARK_FONTS
    for path in candidates:
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _wrap_title(text: str, draw: ImageDraw.ImageDraw, font: ImageFont.ImageFont, max_width: int) -> list[str]:
    text = " ".join((text or "").split())
    if not text:
        return []

    for sep in (": ", " — ", " – ", " - "):
        if sep in text:
            left, right = text.split(sep, 1)
            left, right = left.strip(), right.strip()
            if left and right:
                if draw.textlength(left, font=font) <= max_width and draw.textlength(right, font=font) <= max_width:
                    return [left, right]
            break

    words = text.split()
    lines: list[str] = []
    cur = words[0]
    for word in words[1:]:
        trial = f"{cur} {word}"
        if draw.textlength(trial, font=font) <= max_width:
            cur = trial
        else:
            lines.append(cur)
            cur = word
    lines.append(cur)
    return lines


def _fit_title_font(
    text: str,
    draw: ImageDraw.ImageDraw,
    *,
    max_width: int,
    max_lines: int,
    max_size: int,
    min_size: int,
) -> tuple[ImageFont.ImageFont, list[str]]:
    text = " ".join((text or "").split())

    for sep in (": ", " — ", " – ", " - "):
        if sep not in text:
            continue
        left, right = (p.strip() for p in text.split(sep, 1))
        if not (left and right):
            break
        for size in range(max_size, min_size - 1, -2):
            font = _load_font(size, for_title=True, text=text)
            if draw.textlength(left, font=font) <= max_width and draw.textlength(right, font=font) <= max_width:
                return font, [left, right]
        break

    for size in range(max_size, min_size - 1, -2):
        font = _load_font(size, for_title=True, text=text)
        lines = _wrap_title(text, draw, font, max_width)
        if len(lines) <= max_lines and all(draw.textlength(line, font=font) <= max_width for line in lines):
            return font, lines
    font = _load_font(min_size, for_title=True, text=text)
    approx_chars = max(8, int(max_width / max(1, min_size * 0.55)))
    lines = textwrap.wrap(text, width=approx_chars)[:max_lines]
    return font, lines or [text[:approx_chars]]


def apply_cover_title(
    png_bytes: bytes,
    title: str,
    *,
    position: Literal["bottom", "top"] = "bottom",
    max_lines: int = 3,
) -> bytes:
    """Overlay story title with stroke + soft scrim. Empty title = no-op."""
    label = " ".join((title or "").split())
    if not label:
        return png_bytes

    base = Image.open(io.BytesIO(png_bytes)).convert("RGBA")
    w, h = base.size
    overlay = Image.new("RGBA", base.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    side_margin = int(w * 0.07)
    max_width = w - 2 * side_margin
    max_size = max(30, int(h * 0.058))
    min_size = max(18, int(h * 0.030))
    font, lines = _fit_title_font(
        label,
        draw,
        max_width=max_width,
        max_lines=max_lines,
        max_size=max_size,
        min_size=min_size,
    )

    line_gap = max(4, int(getattr(font, "size", 24) * 0.16))
    heights = []
    for line in lines:
        bbox = draw.textbbox((0, 0), line, font=font)
        heights.append(bbox[3] - bbox[1])
    block_h = sum(heights) + line_gap * (len(lines) - 1)
    pad_y = int(h * 0.035)
    band_h = block_h + pad_y * 2

    if position == "top":
        band_top = int(h * 0.04)
    else:
        band_top = h - band_h - int(h * 0.05)

    scrim = Image.new("RGBA", (w, band_h), (0, 0, 0, 0))
    scrim_draw = ImageDraw.Draw(scrim)
    for i in range(band_h):
        t = i / max(1, band_h - 1)
        if position == "top":
            alpha = int(160 * (1.0 - t * 0.85))
        else:
            alpha = int(160 * (0.12 + 0.88 * t))
        scrim_draw.line([(0, i), (w, i)], fill=(0, 0, 0, alpha))
    overlay.alpha_composite(scrim, (0, band_top))

    y = band_top + pad_y
    stroke = max(2, int((getattr(font, "size", 24) or 24) * 0.07))
    for line, lh in zip(lines, heights):
        tw = int(draw.textlength(line, font=font))
        x = (w - tw) // 2
        draw.text(
            (x, y),
            line,
            font=font,
            fill=(255, 246, 230, 250),
            stroke_width=stroke,
            stroke_fill=(12, 8, 4, 230),
        )
        y += lh + line_gap

    out = Image.alpha_composite(base, overlay).convert("RGB")
    buf = io.BytesIO()
    out.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def apply_cover_watermark(
    png_bytes: bytes,
    text: str = "yuki",
    *,
    opacity: float = 0.28,
    margin_ratio: float = 0.028,
    font_ratio: float = 0.028,
    corner: Corner = "br",
) -> bytes:
    """Draw low-opacity text watermark; returns PNG bytes. Empty text = no-op."""
    label = (text or "").strip()
    if not label:
        return png_bytes

    opacity = max(0.05, min(0.6, float(opacity)))
    base = Image.open(io.BytesIO(png_bytes)).convert("RGBA")
    w, h = base.size
    font_size = max(12, int(min(w, h) * font_ratio))
    margin = max(8, int(min(w, h) * margin_ratio))
    font = _load_font(font_size, for_title=False)

    overlay = Image.new("RGBA", base.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    bbox = draw.textbbox((0, 0), label, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]

    if corner == "br":
        x, y = w - tw - margin, h - th - margin
    elif corner == "bl":
        x, y = margin, h - th - margin
    elif corner == "tr":
        x, y = w - tw - margin, margin
    else:
        x, y = margin, margin

    alpha = int(255 * opacity)
    draw.text((x + 1, y + 1), label, font=font, fill=(0, 0, 0, min(255, alpha + 20)))
    draw.text((x, y), label, font=font, fill=(255, 255, 255, alpha))

    out = Image.alpha_composite(base, overlay).convert("RGB")
    buf = io.BytesIO()
    out.save(buf, format="PNG", optimize=True)
    return buf.getvalue()
