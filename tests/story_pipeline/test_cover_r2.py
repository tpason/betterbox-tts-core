"""Cover key selection and the 320px JPEG written before an R2 upload."""
from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = ROOT / "scripts" / "story_pipeline"
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from cover_r2 import choose_cover_key, group_cover_urls  # noqa: E402
from cover_variants import write_r2_jpeg  # noqa: E402

UID = "11111111-1111-4111-8111-111111111111"


def test_choose_cover_key_prefers_canonical_png() -> None:
    names = [
        f"{UID}-story.thumb.jpg",
        f"{UID}-story.card.jpg",
        f"{UID}-story.png",
        f"{UID}-story.jpg",
    ]
    assert choose_cover_key(names) == f"{UID}-story.png"


def test_group_cover_urls_skips_thumb_only() -> None:
    rows = group_cover_urls([
        f"{UID}-story.thumb.jpg",
        "not-a-cover.png",
        "22222222-2222-4222-8222-222222222222-other.jpg",
    ])
    assert rows == [("22222222-2222-4222-8222-222222222222", "/covers/22222222-2222-4222-8222-222222222222-other.jpg")]


def test_write_r2_jpeg_is_320_wide(tmp_path: Path) -> None:
    src = tmp_path / "big.png"
    Image.new("RGB", (800, 1200), (10, 20, 30)).save(src, format="PNG")
    dest = tmp_path / "out" / "big.png"
    write_r2_jpeg(src, dest)
    with Image.open(dest) as im:
        assert im.format == "JPEG"
        assert im.width == 320
        assert im.height == 480
