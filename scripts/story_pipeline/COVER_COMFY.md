# Story Cover Generation via ComfyUI — Agent Guide

Updated: 2026-07-15  
Audience: Cursor / Claude Code / Codex

**Tracked path** (repo): `scripts/story_pipeline/COVER_COMFY.md`  
**Read this before changing cover/image-generation code.** Short ops cheat sheet: `STORY_PIPELINE_RUNBOOK.md` §11.5.

Note: root `/*CONTEXT.md` files are gitignored; prefer this file for durable docs.

## What this is

Optional **manual CLI** that generates a **story book cover** from DB metadata using:

1. **Ollama** `qwen3:14b` → English SDXL positive/negative prompts  
2. **Local ComfyUI** (HTTP API, no UI) → SDXL render  
3. Save + update `stories.cover_image_url` + provenance in `stories.metadata`

It is **not** part of the crawl → polish → TTS queue. Same pattern as audio: run when you want it.

**Out of scope (later):** character portraits, visual fields in char map, `story_jobs` cover worker, IP-Adapter consistency.

## Sibling install (not inside this repo)

```text
ComfyUI:   /home/yuki/Desktop/python/ComfyUI
API:       http://127.0.0.1:8188
Checkpoint: models/checkpoints/sd_xl_base_1.0.safetensors
LoRA:       models/loras/Chinese_Ink_Painting_Lora_SDXL.safetensors
Output:     /home/yuki/Desktop/python/ComfyUI/output/
```

Start (example):

```bash
cd /home/yuki/Desktop/python/ComfyUI && ./venv/bin/python main.py --listen 127.0.0.1 --port 8188
```

Requires `comfy-aimdo>=0.4.10` (matches ComfyUI 0.25 `ModelMMAP.get_file_handle`). Older aimdo crashes on checkpoint load — upgrade in the ComfyUI venv, do **not** rely on `--disable-dynamic-vram` as the fix.

MVP does **not** auto-start ComfyUI. Script fails clearly if `:8188` is down.

## BetterBox files

| Path | Role |
|------|------|
| `scripts/story_pipeline/generate_story_cover_comfy.py` | CLI orchestrator |
| `scripts/story_pipeline/cover_prompt.py` | Genre style, Ollama prompt, story/chapter load |
| `scripts/story_pipeline/cover_watermark.py` | Subtle post-render text watermark (Pillow) |
| `scripts/story_pipeline/comfyui_client.py` | ComfyUI HTTP client |
| `scripts/story_pipeline/workflows/cover_sdxl_api.json` | SDXL base workflow (API format) |
| `scripts/story_pipeline/workflows/cover_sdxl_ink_api.json` | + Chinese ink LoRA |
| `tests/story_pipeline/test_cover_prompt.py` | Unit tests (no network) |
| `tests/story_pipeline/test_cover_watermark.py` | Watermark unit tests |

Related but separate: `backfill_story_covers.py` scrapes cover **URLs** from sources — does not generate images.

## Flow

```text
DB story (title, description, genre, char_map, 1–2 chapters)
  → cover_prompt.py + Ollama qwen3:14b
  → unload Ollama (keep_alive=0)
  → comfyui_client + workflow JSON → ComfyUI /prompt
  → story_data/covers/{story_id}-{slug}.png     (canonical)
  → story_reader/public/covers/...              (optional local copy)
  → stories.cover_image_url = /covers/{story_id}-{slug}.png
  → metadata cover_* provenance (atomic with URL)
  → ComfyUI /free (best-effort; warn if missing)
```

Never run Ollama synth and ComfyUI **concurrently** on the same GPU. Prefer idle GPU (no VieNeu TTS / heavy polish).

## Genre → workflow

| Genre | Workflow | LoRA |
|-------|----------|------|
| `tien_hiep`, `huyen_huyen`, `kiem_hiep` | `cover_sdxl_ink_api.json` | Chinese ink ~0.7 |
| everything else | `cover_sdxl_api.json` | none |

Genre comes from `genre_prompts.resolve_genre_from_context` (same as translate/polish). Do not pass a hardcoded genre unless debugging.

Default size: **832×1216** (~2:3), matches reader `StoryCover` 152×228.

## CLI (agents)

```bash
# Prompt only (no ComfyUI / no DB write)
viterbox/venv/bin/python scripts/story_pipeline/generate_story_cover_comfy.py \
  --story-title "…" --prompt-only

# Render + persist (requires ComfyUI up)
viterbox/venv/bin/python scripts/story_pipeline/generate_story_cover_comfy.py \
  --story-id <uuid> --write

# Batch blank covers only (skips 0-chapter stubs by default)
viterbox/venv/bin/python scripts/story_pipeline/generate_story_cover_comfy.py \
  --missing-only --limit 10 --write

# Replace existing cover
… --overwrite --write
```

Defaults: dry-run unless `--write`. `--missing-only` = null/blank `cover_image_url` only. `--missing-local` = blank **or** remote HTTP URL (replace with `/covers/...`).

Useful flags: `--size 896x1152`, `--seed`, `--steps`, `--cfg`, `--ollama-timeout 300`, `--comfy-url`, `--no-publish`, `--keep-comfy-loaded`, `--watermark yuki` (default), `--no-watermark`, `--watermark-opacity 0.28`, story title overlay on by default (`--no-title` to skip, `--title-position bottom|top`).

```bash
# Replace remote CDN covers with local ComfyUI /covers/… (~381 with chapters)
viterbox/venv/bin/python scripts/story_pipeline/generate_story_cover_comfy.py \
  --missing-local --min-chapters 1 --limit 400 --write --keep-comfy-loaded

# Against shared VPS DB (SSH tunnel + push PNGs). See docker/SYNC_PUBLIC.md § Hybrid crawl.
# cp .env.vps-remote.example .env.vps-remote  # fill password
bash docker/scripts/run_local_cover_gen.sh --missing-local --min-chapters 1 --limit 20 --write
```

Title font: **Playfair Display** (Latin) / **Noto Serif Display** (Vietnamese). Title + watermark applied **after** ComfyUI render (Pillow). Title uses `display_title` / `title`.

## Cover variants (thumb / card) — perf

After each full cover save, Pillow also writes progressive JPEGs beside the canonical file:

| File | Width | Use |
|------|-------|-----|
| `{stem}.png` (canonical) | full SDXL | DB `cover_image_url`, OG, detail |
| `{stem}.card.jpg` | ~320px | library / rails / cards |
| `{stem}.thumb.jpg` | ~48px | LQ first paint → fade to card |

Reader derives URLs in `story_reader/lib/cover-url.ts` — **DB URL stays the full file**.

Backfill existing covers:

```bash
# Dry-run
viterbox/venv/bin/python scripts/story_pipeline/optimize_story_covers.py --limit 5

# Write into story_data/covers (+ optional local public copy)
viterbox/venv/bin/python scripts/story_pipeline/optimize_story_covers.py --write --skip-existing
viterbox/venv/bin/python scripts/story_pipeline/optimize_story_covers.py --write --publish --skip-existing

# If local Next serves story_reader/public/covers (not Docker bind):
viterbox/venv/bin/python scripts/story_pipeline/optimize_story_covers.py \
  --dir story_reader/public/covers --write --skip-existing
```

Docker prod mounts `story_data/covers` → `/app/public/covers` — optimizing canonical is enough for containers.

## DB / serving

- **Canonical file:** `story_data/covers/{story_id}-{slug}.png` (under gitignored `story_data/`)
- **`cover_image_url`:** site-relative `/covers/{story_id}-{slug}.png`
- **R2:** `generate_story_cover_comfy.py` and `mirror_story_covers.py` upload a 320px JPEG to bucket `linhquyen-covers` under that same filename. `push-media` uploads `story_data/covers/` the same way and does not rsync the PNGs to the VPS. Public Caddy serves `/covers/` from R2 and falls back to the VPS file only on 404.
- **Metadata (merged):** `cover_source=comfyui`, `cover_generated_at`, `cover_model`, `cover_workflow`, `cover_lora`, `cover_genre`, `cover_seed`, `cover_size`, `cover_prompt`, `cover_negative_prompt`, `cover_prev_url`, `cover_canonical_path`
- **Atomic update:** URL + metadata in one SQL `UPDATE`
- **Docker:** `docker-compose.yml` mounts `./story_data/covers:/app/public/covers:ro` on `story-reader` and `story-reader-dev`
- After changing compose, restart reader: `docker compose up -d story-reader`
- **Do not commit** generated PNGs (`story_reader/public/covers/*` gitignored except `.gitkeep`)

Reader uses `next/image` with local `/covers/...` paths (see `StoryCover.tsx`). Scraped covers remain absolute HTTP(S) URLs.

## Idempotency / safety

- Skip if cover URL already set (or ComfyUI file already present) unless `--overwrite`
- Preserve previous URL in `cover_prev_url`
- Do not integrate into polish/audio workers without an explicit plan (VRAM contention)

## Agent gotchas

1. **ComfyUI lives outside the repo** — do not vendor ComfyUI into BetterBox; patch workflows under `scripts/story_pipeline/workflows/` only.
2. **Node IDs are fixed** in `comfyui_client.py` (`NODE_*`) — must match the checked-in JSON. Fail loudly if nodes missing; prefer not to dynamically rewrite graphs.
3. **VRAM:** unload Ollama before SDXL; call `/free` after (best-effort if endpoint missing).
4. **Char map is not visual** — personality/pronouns only; covers are scene/mood-driven.
5. **story_reader nested git** — `.gitignore` change for `public/covers/` lives in that nested repo; use `git -C story_reader …` when committing reader-side ignore/docs.
6. **Production reader image** needed the bind mount; writing only to host `story_reader/public/` without Docker mount does not serve production container.

## Verification

```bash
viterbox/venv/bin/python -m py_compile \
  scripts/story_pipeline/comfyui_client.py \
  scripts/story_pipeline/cover_prompt.py \
  scripts/story_pipeline/generate_story_cover_comfy.py

viterbox/venv/bin/python -m pytest tests/story_pipeline/test_cover_prompt.py \
  -o cache_dir=/tmp/pytest-cache-betterbox
```

Live smoke (GPU free): ComfyUI up → `--story-id … --write` → file exists → DB URL set → reader shows `/covers/…`.

## Follow-ups (do not invent in-session)

- Character portrait batch from enriched visual cards  
- Optional `story_jobs` type for covers  
- Face consistency (IP-Adapter) across cover + portraits  
