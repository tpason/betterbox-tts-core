"""Unit tests for cover JPEG variants (no ComfyUI / no network)."""
from __future__ import annotations

import io
import sys
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = ROOT / "scripts" / "story_pipeline"
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from cover_variants import is_variant_path, variant_paths, write_cover_variants  # noqa: E402


def _blank_png(path: Path, w: int = 400, h: int = 600) -> None:
    Image.new("RGB", (w, h), (40, 60, 90)).save(path, format="PNG")


def test_variant_paths(tmp_path: Path) -> None:
    src = tmp_path / "abc-story.png"
    paths = variant_paths(src)
    assert paths["thumb"].name == "abc-story.thumb.jpg"
    assert paths["card"].name == "abc-story.card.jpg"
    assert is_variant_path(paths["thumb"])
    assert not is_variant_path(src)


def test_write_cover_variants_sizes(tmp_path: Path) -> None:
    src = tmp_path / "big-cover.png"
    _blank_png(src, 800, 1200)
    written = write_cover_variants(src)
    assert written["thumb"].is_file()
    assert written["card"].is_file()

    thumb = Image.open(written["thumb"])
    card = Image.open(written["card"])
    assert thumb.width == 48
    assert card.width == 320
    assert thumb.format == "JPEG"
    assert card.format == "JPEG"
    # Progressive flag is set on save; file should be much smaller than PNG.
    assert written["card"].stat().st_size < src.stat().st_size
    assert written["thumb"].stat().st_size < written["card"].stat().st_size


def test_refuse_variant_of_variant(tmp_path: Path) -> None:
    src = tmp_path / "x.thumb.jpg"
    Image.new("RGB", (48, 72), (1, 2, 3)).save(src, format="JPEG")
    try:
        write_cover_variants(src)
        assert False, "expected ValueError"
    except ValueError:
        pass
