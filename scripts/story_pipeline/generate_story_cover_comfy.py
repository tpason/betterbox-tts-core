#!/usr/bin/env python3
"""Generate story cover images via local ComfyUI API (no UI).

Examples:
  viterbox/venv/bin/python scripts/story_pipeline/generate_story_cover_comfy.py \\
    --story-title "Vĩnh Thoái Hiệp Sĩ" --prompt-only

  viterbox/venv/bin/python scripts/story_pipeline/generate_story_cover_comfy.py \\
    --story-id <uuid> --write
"""
from __future__ import annotations

import argparse
import json
import random
import re
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from psycopg.types.json import Jsonb

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import comfyui_client as comfy  # noqa: E402
import cover_prompt as prompts  # noqa: E402
from cover_watermark import apply_cover_title, apply_cover_watermark  # noqa: E402
from cover_variants import publish_variants_to, write_cover_variants  # noqa: E402
from cover_r2 import upload_canonical  # noqa: E402
from story_db.story_pipeline_db.db import connect  # noqa: E402

CANONICAL_DIR = ROOT / "story_data" / "covers"
READER_PUBLIC_DIR = ROOT / "story_reader" / "public" / "covers"


def slugify_piece(value: str) -> str:
    text = (value or "").strip().lower()
    text = re.sub(r"[^a-z0-9]+", "-", text)
    return text.strip("-")[:80] or "story"


def cover_basename(story: dict[str, Any]) -> str:
    sid = str(story["id"])
    slug = str(story.get("slug") or "").strip() or slugify_piece(str(story.get("title") or "story"))
    return f"{sid}-{slug}"


def parse_size(value: str) -> tuple[int, int]:
    m = re.fullmatch(r"(\d+)x(\d+)", (value or "").strip().lower())
    if not m:
        raise argparse.ArgumentTypeError("size must look like 832x1216")
    w, h = int(m.group(1)), int(m.group(2))
    if w < 64 or h < 64 or w % 8 or h % 8:
        raise argparse.ArgumentTypeError("width/height must be multiples of 8 and >= 64")
    return w, h


def atomic_update_cover(
    story_id: str,
    *,
    cover_url: str,
    metadata: dict[str, Any],
    overwrite: bool,
) -> bool:
    """Set cover_image_url + metadata atomically. Returns True if a row updated."""
    predicate = "TRUE" if overwrite else "(cover_image_url IS NULL OR btrim(cover_image_url) = '')"
    with connect() as conn:
        row = conn.execute(
            f"""
            UPDATE stories
            SET cover_image_url = %s,
                metadata = COALESCE(metadata, '{{}}'::jsonb) || %s::jsonb,
                updated_at = now()
            WHERE id = %s
              AND {predicate}
            RETURNING id
            """,
            (cover_url, Jsonb(metadata), story_id),
        ).fetchone()
    return row is not None


def should_skip(story: dict[str, Any], *, overwrite: bool, canonical: Path, missing_local: bool = False) -> str | None:
    if overwrite:
        return None
    url = (story.get("cover_image_url") or "").strip()
    meta = story.get("metadata") if isinstance(story.get("metadata"), dict) else {}
    if url.startswith("/covers/") and (canonical.is_file() or meta.get("cover_source") == "comfyui"):
        return "local /covers/ already set (use --overwrite)"
    if missing_local:
        # Blank or remote CDN → generate and replace with /covers/...
        return None
    if meta.get("cover_source") == "comfyui" and canonical.is_file():
        return "comfyui cover already exists (use --overwrite)"
    if url:
        return f"cover_image_url already set ({url!r}; use --overwrite or --missing-local)"
    return None


def process_story(story: dict[str, Any], args: argparse.Namespace) -> int:
    name = story.get("display_title") or story.get("title") or story["id"]
    base = cover_basename(story)
    canonical = CANONICAL_DIR / f"{base}.png"
    reader_copy = READER_PUBLIC_DIR / f"{base}.png"
    cover_url = f"/covers/{base}.png"

    skip = should_skip(
        story,
        overwrite=args.overwrite,
        canonical=canonical,
        missing_local=bool(getattr(args, "missing_local", False)),
    )
    if skip and not args.prompt_only:
        print(f"[SKIP] {name}: {skip}")
        return 0

    print(f"[STORY] {name} id={story['id']}")
    genre, _llm, final = prompts.synthesize_cover_prompts(
        story,
        ollama_url=args.ollama_url,
        model=args.model,
        ollama_timeout=args.ollama_timeout,
    )
    wf_name = prompts.workflow_name_for_genre(genre)
    print(f"[GENRE] {genre} workflow={wf_name}")
    print(f"[PROMPT+] {final['positive'][:240]}{'…' if len(final['positive']) > 240 else ''}")
    print(f"[PROMPT-] {final['negative'][:160]}{'…' if len(final['negative']) > 160 else ''}")

    if args.prompt_only:
        print(json.dumps({"genre": genre, "workflow": wf_name, **final}, ensure_ascii=False, indent=2))
        prompts.unload_ollama_model(args.ollama_url, args.model)
        return 0

    if not args.write:
        print("[DRY-RUN] pass --write to render and update DB")
        prompts.unload_ollama_model(args.ollama_url, args.model)
        return 0

    prompts.unload_ollama_model(args.ollama_url, args.model)

    if not comfy.is_up(args.comfy_url):
        print(
            f"[ERROR] ComfyUI not reachable at {args.comfy_url}. "
            "Start it first, e.g. cd /home/yuki/Desktop/python/ComfyUI && python main.py --listen",
            file=sys.stderr,
        )
        return 2

    width, height = args.size
    seed = args.seed if args.seed is not None else random.randint(0, 2**31 - 1)
    graph = comfy.load_workflow(wf_name)
    patched = comfy.patch_cover_workflow(
        graph,
        positive=final["positive"],
        negative=final["negative"],
        width=width,
        height=height,
        seed=seed,
        steps=args.steps,
        cfg=args.cfg,
        filename_prefix=f"betterbox_cover_{str(story['id'])[:8]}",
        lora_strength=args.lora_strength if prompts.uses_ink_lora(genre) else None,
    )

    print(f"[COMFY] rendering {width}x{height} seed={seed} …")
    try:
        png = comfy.render_cover(
            patched,
            base_url=args.comfy_url,
            output_dir=Path(args.comfy_output_dir),
            timeout=args.comfy_timeout,
        )
    except comfy.ComfyUIError as exc:
        print(f"[ERROR] ComfyUI render failed: {exc}", file=sys.stderr)
        return 3

    wm = (args.watermark or "").strip()
    title_text = ""
    if not args.no_title:
        title_text = str(story.get("display_title") or story.get("title") or "").strip()
        if title_text:
            png = apply_cover_title(png, title_text, position=args.title_position)
            print(f"[TITLE] {title_text!r} position={args.title_position}")

    if wm and not args.no_watermark:
        png = apply_cover_watermark(png, wm, opacity=args.watermark_opacity)
        print(f"[WATERMARK] {wm!r} opacity={args.watermark_opacity}")

    CANONICAL_DIR.mkdir(parents=True, exist_ok=True)
    canonical.write_bytes(png)
    print(f"[SAVE] {canonical} ({len(png)} bytes)")

    variants = write_cover_variants(canonical)
    print(
        f"[VARIANTS] thumb={variants['thumb'].stat().st_size}B "
        f"card={variants['card'].stat().st_size}B"
    )
    try:
        upload_canonical(canonical)
        print(f"[R2] {canonical.name}")
    except Exception as exc:  # noqa: BLE001 — keep the local file for a retry
        print(f"[ERROR] R2 upload failed: {exc}", file=sys.stderr)
        return 4

    if not args.no_publish:
        READER_PUBLIC_DIR.mkdir(parents=True, exist_ok=True)
        shutil.copy2(canonical, reader_copy)
        publish_variants_to(READER_PUBLIC_DIR, canonical, variants)
        print(f"[PUBLISH] {reader_copy} (+thumb/card)")

    prev_url = (story.get("cover_image_url") or "").strip() or None
    meta = {
        "cover_source": "comfyui",
        "cover_generated_at": datetime.now(timezone.utc).isoformat(),
        "cover_model": "sd_xl_base_1.0",
        "cover_workflow": wf_name.replace(".json", ""),
        "cover_lora": "chinese_ink" if prompts.uses_ink_lora(genre) else None,
        "cover_genre": genre,
        "cover_seed": seed,
        "cover_size": f"{width}x{height}",
        "cover_prompt": final["positive"],
        "cover_negative_prompt": final["negative"],
        "cover_prev_url": prev_url,
        "cover_canonical_path": str(canonical.relative_to(ROOT)),
        "cover_watermark": wm if (wm and not args.no_watermark) else None,
        "cover_title_overlay": title_text or None,
    }
    # --missing-local replaces remote CDN URLs with /covers/...
    do_overwrite = bool(args.overwrite or getattr(args, "missing_local", False))
    updated = atomic_update_cover(
        str(story["id"]),
        cover_url=cover_url,
        metadata=meta,
        overwrite=do_overwrite,
    )
    if updated:
        print(f"[DB] cover_image_url={cover_url}")
    else:
        print("[WARN] DB not updated (row skipped by overwrite predicate); file still written")

    if not args.keep_comfy_loaded:
        ok = comfy.free_memory(args.comfy_url)
        print(f"[VRAM] ComfyUI /free {'ok' if ok else 'skipped/unavailable (best-effort)'}")

    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Generate story covers via ComfyUI API.")
    sel = p.add_mutually_exclusive_group()
    sel.add_argument("--story-id", default="", help="Story UUID")
    sel.add_argument("--story-title", default="", help="Title ILIKE match")
    sel.add_argument("--slug", default="", help="Exact story slug")
    sel.add_argument("--missing-only", action="store_true", help="Batch stories with blank cover_image_url")
    sel.add_argument(
        "--missing-local",
        action="store_true",
        help="Batch stories lacking local /covers/ path (blank or remote HTTP URL → replace)",
    )

    p.add_argument("--limit", type=int, default=10, help="With --missing-only / --missing-local")
    p.add_argument(
        "--min-chapters",
        type=int,
        default=1,
        help="With batch flags: require at least N chapters (default 1; skip stubs)",
    )
    p.add_argument("--write", action="store_true", help="Render + save + update DB (default dry-run)")
    p.add_argument("--dry-run", action="store_true", help="Alias for default no-write behavior")
    p.add_argument("--prompt-only", action="store_true", help="Synthesize prompt only (no ComfyUI)")
    p.add_argument("--overwrite", action="store_true", help="Replace existing cover")
    p.add_argument("--size", type=parse_size, default="832x1216", help="WxH (default 832x1216)")
    p.add_argument("--seed", type=int, default=None)
    p.add_argument("--steps", type=int, default=28)
    p.add_argument("--cfg", type=float, default=7.0)
    p.add_argument("--lora-strength", type=float, default=0.7)
    p.add_argument("--ollama-url", default="http://127.0.0.1:11434")
    p.add_argument("--ollama-timeout", type=int, default=300, help="Ollama HTTP timeout seconds")
    p.add_argument("--model", default="qwen3:14b")
    p.add_argument("--comfy-url", default=comfy.DEFAULT_COMFY_URL)
    p.add_argument("--comfy-output-dir", default=str(comfy.DEFAULT_OUTPUT_DIR))
    p.add_argument("--comfy-timeout", type=float, default=600.0)
    p.add_argument("--no-publish", action="store_true", help="Skip story_reader/public/covers copy")
    p.add_argument("--keep-comfy-loaded", action="store_true", help="Skip ComfyUI /free")
    p.add_argument("--watermark", default="yuki", help="Subtle corner watermark text (default: yuki)")
    p.add_argument("--no-watermark", action="store_true", help="Disable watermark")
    p.add_argument(
        "--watermark-opacity",
        type=float,
        default=0.28,
        help="Watermark opacity 0.05–0.6 (default 0.28)",
    )
    p.add_argument(
        "--no-title",
        action="store_true",
        help="Skip story-title overlay (default: overlay display_title/title)",
    )
    p.add_argument(
        "--title-position",
        choices=("bottom", "top"),
        default="bottom",
        help="Where to place the story title (default: bottom)",
    )
    return p


def main() -> int:
    args = build_parser().parse_args()
    if isinstance(args.size, str):
        args.size = parse_size(args.size)

    stories: list[dict[str, Any]]
    if args.missing_only or args.missing_local:
        stories = prompts.list_stories_missing_cover(
            limit=args.limit,
            min_chapters=args.min_chapters,
            missing_local=bool(args.missing_local),
        )
        if not stories:
            print("[OK] no stories missing covers")
            return 0
        mode = "missing-local" if args.missing_local else "missing-only"
        print(f"[BATCH] {len(stories)} stories ({mode}, min_chapters={args.min_chapters})")
    else:
        if not (args.story_id or args.story_title or args.slug):
            print(
                "[ERROR] need --story-id / --story-title / --slug / --missing-only / --missing-local",
                file=sys.stderr,
            )
            return 1
        stories = [
            prompts.load_story(
                story_id=args.story_id,
                story_title=args.story_title,
                slug=args.slug,
            )
        ]

    rc = 0
    for story in stories:
        try:
            code = process_story(story, args)
            rc = rc or code
        except Exception as exc:  # noqa: BLE001 — CLI batch continues
            print(f"[ERROR] {story.get('title') or story.get('id')}: {exc}", file=sys.stderr)
            rc = rc or 1
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
