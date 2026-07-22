"""Unit tests for cover watermark helper (no ComfyUI)."""
from __future__ import annotations

import io
import sys
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = ROOT / "scripts" / "story_pipeline"
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from cover_watermark import apply_cover_watermark  # noqa: E402


def _blank_png(w: int = 200, h: int = 300) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), (40, 60, 90)).save(buf, format="PNG")
    return buf.getvalue()


def test_empty_text_is_noop() -> None:
    src = _blank_png()
    assert apply_cover_watermark(src, "") == src
    assert apply_cover_watermark(src, "   ") == src


def test_watermark_changes_pixels() -> None:
    src = _blank_png()
    out = apply_cover_watermark(src, "yuki", opacity=0.4)
    assert out != src
    im = Image.open(io.BytesIO(out))
    assert im.size == (200, 300)


def test_title_overlay_wraps_long_name() -> None:
    from cover_watermark import apply_cover_title

    src = _blank_png(832, 1216)
    title = "The Game at Carousel: A Horror Movie LitRPG"
    out = apply_cover_title(src, title)
    assert out != src
    im = Image.open(io.BytesIO(out))
    assert im.size == (832, 1216)


def test_title_empty_noop() -> None:
    from cover_watermark import apply_cover_title

    src = _blank_png()
    assert apply_cover_title(src, "") == src
    assert apply_cover_title(src, "  \n ") == src
