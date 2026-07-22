"""Post-render text overlays for story covers (Pillow).

- Title: readable story name (book-cover style)
- Watermark: subtle corner mark (default ``yuki``)
"""
from __future__ import annotations

import io
import textwrap
from typing import Literal

from PIL import Image, ImageDraw, ImageFont

Corner = Literal["br", "bl", "tr", "tl"]

_FONT_CANDIDATES = (
    "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "DejaVuSans.ttf",
)


def _load_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for path in _FONT_CANDIDATES:
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _wrap_title(text: str, draw: ImageDraw.ImageDraw, font: ImageFont.ImageFont, max_width: int) -> list[str]:
    text = " ".join((text or "").split())
    if not text:
        return []

    # Prefer natural title/subtitle split on colon or em/en dash.
    for sep in (": ", " — ", " – ", " - "):
        if sep in text:
            left, right = text.split(sep, 1)
            left, right = left.strip(), right.strip()
            if left and right:
                if draw.textlength(left, font=font) <= max_width and draw.textlength(right, font=font) <= max_width:
                    return [left, right]
                # Fall through to word wrap if either side is too wide.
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

    # Prefer title + subtitle when a colon/dash separator exists.
    for sep in (": ", " — ", " – ", " - "):
        if sep not in text:
            continue
        left, right = (p.strip() for p in text.split(sep, 1))
        if not (left and right):
            break
        for size in range(max_size, min_size - 1, -2):
            font = _load_font(size)
            if draw.textlength(left, font=font) <= max_width and draw.textlength(right, font=font) <= max_width:
                return font, [left, right]
        break

    for size in range(max_size, min_size - 1, -2):
        font = _load_font(size)
        lines = _wrap_title(text, draw, font, max_width)
        if len(lines) <= max_lines and all(draw.textlength(line, font=font) <= max_width for line in lines):
            return font, lines
    font = _load_font(min_size)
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
    max_size = max(28, int(h * 0.055))
    min_size = max(16, int(h * 0.028))
    font, lines = _fit_title_font(
        label,
        draw,
        max_width=max_width,
        max_lines=max_lines,
        max_size=max_size,
        min_size=min_size,
    )

    line_gap = max(4, int(font.size * 0.18)) if hasattr(font, "size") else 6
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
        # Leave room for corner watermark at very bottom.
        band_top = h - band_h - int(h * 0.05)

    # Soft dark scrim behind title for contrast (not a hard card).
    scrim = Image.new("RGBA", (w, band_h), (0, 0, 0, 0))
    scrim_draw = ImageDraw.Draw(scrim)
    for i in range(band_h):
        if position == "top":
            t = i / max(1, band_h - 1)
            alpha = int(150 * (1.0 - t * 0.85))
        else:
            t = i / max(1, band_h - 1)
            alpha = int(150 * (0.15 + 0.85 * t))
        scrim_draw.line([(0, i), (w, i)], fill=(0, 0, 0, alpha))
    overlay.alpha_composite(scrim, (0, band_top))

    y = band_top + pad_y
    stroke = max(2, int((getattr(font, "size", 24) or 24) * 0.08))
    for line, lh in zip(lines, heights):
        tw = int(draw.textlength(line, font=font))
        x = (w - tw) // 2
        # Dark stroke then cream fill — readable on busy art.
        draw.text(
            (x, y),
            line,
            font=font,
            fill=(255, 248, 235, 245),
            stroke_width=stroke,
            stroke_fill=(0, 0, 0, 220),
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
    font = _load_font(font_size)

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
