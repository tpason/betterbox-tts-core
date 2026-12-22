# Wedding video — Wan 2.2 TI2V 5B batch

Generate love-story clips via local ComfyUI + `wan2.2_ti2v_5B_fp16`.

## Prerequisites

- ComfyUI on `http://127.0.0.1:8188`
- Models: `wan2.2_ti2v_5B_fp16`, `wan2.2_vae`, `umt5_xxl_fp8_e4m3fn_scaled`
- Reference images in `ComfyUI/input/wedding_refs/`
- Free GPU (stop Ollama / TTS if needed)

## Commands

```bash
# List shots
viterbox/venv/bin/python scripts/wedding_video/run_wedding_video_batch.py --list

# One clip test
viterbox/venv/bin/python scripts/wedding_video/run_wedding_video_batch.py --only 15_engagement

# Gen full story (realistic)
viterbox/venv/bin/python scripts/wedding_video/run_wedding_video_batch.py --stitch

# Anime style (uses reference photos + cel-shade prompts)
viterbox/venv/bin/python scripts/wedding_video/run_wedding_video_batch.py --style anime --force --stitch

# Pure anime T2V (no photo anchor — stronger 2D look, weaker face match)
viterbox/venv/bin/python scripts/wedding_video/run_wedding_video_batch.py --style anime --no-reference-image --force --stitch
```

## Output

- Clips: `ComfyUI/output/wedding_story/{realistic|anime}/{shot_id}.mp4`
- Full realistic: `ComfyUI/output/wedding_story/realistic/wedding_full.mp4`
- Full anime/cute: `ComfyUI/output/wedding_story/cute/wedding_full_cute.mp4`
- Full 3D: `ComfyUI/output/wedding_story/3d/wedding_full_3d.mp4`
- Copy: `story_data/wedding_video/`

## Edit next (CapCut / DaVinci)

Add Vietnamese title cards per phase, music, and trim clip boundaries. Phase 1 (T2V) faces may differ from photo-backed clips.
