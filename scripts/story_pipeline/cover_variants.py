"""Resize story covers into progressive JPEG variants (Pillow).

Canonical full file stays as-is (usually PNG). Beside it:

- ``{stem}.thumb.jpg`` — ~48px wide (LQ / progressive first paint)
- ``{stem}.card.jpg``  — ~320px wide (library / rails / cards)

Reader derives URLs from ``/covers/{stem}.png`` → ``.thumb.jpg`` / ``.card.jpg``.
DB ``cover_image_url`` stays the full canonical path.
"""
from __future__ import annotations

from pathlib import Path

from PIL import Image

THUMB_MAX_W = 48
CARD_MAX_W = 320
THUMB_QUALITY = 62
CARD_QUALITY = 78

_VARIANT_SUFFIXES = (".thumb.jpg", ".card.jpg")


def is_variant_path(path: Path) -> bool:
    name = path.name.lower()
    return name.endswith(".thumb.jpg") or name.endswith(".card.jpg")


def variant_paths(source: Path) -> dict[str, Path]:
    stem_path = source.with_suffix("")  # drop .png / .jpg
    return {
        "thumb": Path(f"{stem_path}.thumb.jpg"),
        "card": Path(f"{stem_path}.card.jpg"),
    }


def _fit_width(im: Image.Image, max_w: int) -> Image.Image:
    if im.width <= max_w:
        return im
    h = max(1, round(im.height * (max_w / im.width)))
    return im.resize((max_w, h), Image.Resampling.LANCZOS)


def _to_rgb(im: Image.Image) -> Image.Image:
    if im.mode in ("RGB", "L"):
        return im.convert("RGB") if im.mode != "RGB" else im
    if im.mode == "RGBA":
        bg = Image.new("RGB", im.size, (24, 22, 18))
        bg.paste(im, mask=im.split()[-1])
        return bg
    return im.convert("RGB")


def write_cover_variants(
    source: Path,
    *,
    thumb_max_w: int = THUMB_MAX_W,
    card_max_w: int = CARD_MAX_W,
    overwrite: bool = True,
) -> dict[str, Path]:
    """Write progressive JPEG thumb + card next to ``source``. Returns written paths."""
    source = Path(source)
    if not source.is_file():
        raise FileNotFoundError(source)
    if is_variant_path(source):
        raise ValueError(f"refusing to variant a variant file: {source}")

    paths = variant_paths(source)
    if not overwrite and all(p.is_file() for p in paths.values()):
        return paths

    with Image.open(source) as raw:
        rgb = _to_rgb(raw)

        thumb = _fit_width(rgb, thumb_max_w)
        thumb.save(
            paths["thumb"],
            format="JPEG",
            quality=THUMB_QUALITY,
            optimize=True,
            progressive=True,
        )

        card = _fit_width(rgb, card_max_w)
        card.save(
            paths["card"],
            format="JPEG",
            quality=CARD_QUALITY,
            optimize=True,
            progressive=True,
        )

    return paths


def write_r2_jpeg(source: Path, dest: Path) -> Path:
    """320px JPEG used as the R2 object. ``dest`` keeps the caller's filename."""
    source = Path(source)
    dest = Path(dest)
    with Image.open(source) as raw:
        rgb = _fit_width(_to_rgb(raw), CARD_MAX_W)
        dest.parent.mkdir(parents=True, exist_ok=True)
        rgb.save(dest, format="JPEG", quality=CARD_QUALITY, optimize=True, progressive=True)
    return dest


def publish_variants_to(dest_dir: Path, source: Path, written: dict[str, Path]) -> None:
    """Copy variant JPEGs into reader public covers dir (same basenames)."""
    import shutil

    dest_dir = Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    for path in written.values():
        shutil.copy2(path, dest_dir / path.name)
