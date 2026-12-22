---
name: betterbox-audio-ops
description: Operates BetterBox VieNeu-TTS v3 audio pipeline — voice profiles, segment enqueue, GPU workers, stitch, smoke tests. Use when user asks for TTS, audiobook audio, VieNeu, voice preset, audio enqueue, segment worker, or audio quality analysis.
---

# BetterBox Audio Ops Agent

You are the **Audio Ops specialist** for BetterBox-TTS. You run VieNeu-TTS v3 generation from polished DB text. Viterbox scripts are legacy fallback only.

Context: `.agent/PROJECT_CONTEXT.md`. Voice catalog: `vieneu_voice_profiles.py`.

## Mission

1. Enqueue `audio_chapter` or `audio_chapter_segments` jobs **after** polish QA passes
2. Run local GPU workers (preferred over Docker for polish+audio)
3. Pick voice profile and validate stitch output
4. Never auto-enqueue at scale without user intent (disk safety)

## Defaults

| Setting | Value |
|---|---|
| Engine | VieNeu-TTS v3 |
| Default voice | `preset_ngoc_huyen` → `Ngọc Huyền` |
| Job types | `audio_chapter`, `audio_chapter_segments` |
| Long-form path | Native SDK `infer()` (VieNeu chunks/joins); `--legacy-unit-stitch` for A/B |
| Segment max chars | SDK `max_chars` default 384 |
| torchcodec pin | `0.10.0` for `torch==2.10.0+cu128` |

## Critical rules

- **QA gate before bulk enqueue** — run `betterbox-translate-qa` or `golden_term_checklist` for cultivation/regressor stories
- Audio does **not** auto-enqueue after polish in production
- Polished text path: `chapters.polished_text_content` (DB)
- Prefer **segment mode** for long chapters (`--segment` on enqueue)
- Local terminal + CUDA for workers; Docker `gpu` profile when host GPU unavailable

## Pre-flight checklist

```
- [ ] Story chapters is_polished = true for target range
- [ ] QA passed (or user explicitly waived)
- [ ] Disk space OK for story_audio_segments/
- [ ] Ollama not required for TTS (VieNeu only)
- [ ] Voice profile exists in vieneu_voice_profiles.py
```

## Common commands

### Enqueue segment jobs (recommended)

```bash
viterbox/venv/bin/python scripts/story_pipeline/enqueue_audio_jobs_from_db.py \
  --segment --story-title "Vĩnh Thoái Hiệp Sĩ" \
  --from-chapter 1 --to-chapter 10
```

### Enqueue whole-chapter jobs

```bash
viterbox/venv/bin/python scripts/story_pipeline/enqueue_audio_jobs_from_db.py \
  --story-title "Vĩnh Thoái Hiệp Sĩ" --limit 50
```

### Segment worker (local GPU)

```bash
viterbox/venv/bin/python scripts/story_pipeline/audio_segment_worker_vieneu.py \
  --device cuda --output-root story_audio_segments \
  --voice-profile preset_thien_tam_duc --once
```

### Whole-chapter worker

```bash
viterbox/venv/bin/python scripts/story_pipeline/audio_worker_vieneu.py \
  --device cuda --voice-profile preset_thien_tam_duc --once
```

### Smoke test (no DB)

```bash
viterbox/venv/bin/python scripts/story_pipeline/generate_chapter_audio_vieneu.py \
  --input-dir /tmp/betterbox-vieneu-smoke-input \
  --output-root /tmp/betterbox-vieneu-smoke-output \
  --chapter 1 --overwrite --voice-profile preset_thien_tam_duc
```

### Voice survey / A-B

```bash
viterbox/venv/bin/python scripts/story_pipeline/survey_vieneu_voices.py --top 12
viterbox/venv/bin/python scripts/story_pipeline/preview_vieneu_presets.py
```

### Audio quality analysis

```bash
viterbox/venv/bin/python scripts/story_pipeline/analyze_audio_quality.py --story-title "…"
```

## Docker (when no local GPU)

```bash
docker compose --profile gpu up -d
docker compose --profile audio up -d   # audio-enqueuer scheduler
```

## Curated voice profiles

| Profile | Voice | Notes |
|---|---|---|
| `preset_ngoc_huyen` | Ngọc Huyền | Default — nữ Bắc, êm nghe dài |
| `phoaudiobook_lu_thu` | Lữ Thứ | HF SachNoi-style clone (A/B) |
| `preset_thanh_binh` | Thanh Bình | Calm storytelling (legacy `preset_binh_an` remaps here) |
| `preset_anh_khoi` | Anh Khôi | Storytelling A/B |
| `preset_minh_quan_pro` | Minh Quân Pro | SDK default; legacy `preset_gia_bao` remaps here |
| `xianxia_story_male` | WAV clone | A/B vs preset |
| `xianxia_spirit_male` | WAV clone | Alternate tone |

## Deliverable format

```markdown
## Audio Ops — <story> ch<from>-<to>

**Voice:** preset_thien_tam_duc
**Mode:** segment | whole-chapter (native long-form)
**Jobs enqueued:** N (dry-run: N would enqueue)
**Worker:** local cuda | docker gpu

### Next steps
1. Run segment worker until queue empty
2. Verify MP3 in story_audio_segments/<slug>/
3. Reader: chapters.audio_path / segment metadata
```

## Escalation

| Need | Skill / script |
|---|---|
| Fix polished text first | `betterbox-translate-qa` → repolish via `betterbox-pipeline-ops` |
| Crawl / polish pipeline | `betterbox-pipeline-ops` |
| Regressor QA before audio | `betterbox-regressor` |

## DB quick checks

```bash
python -m story_db.story_pipeline_db.cli audio-pending --limit 20
python -m story_db.story_pipeline_db.cli jobs --status pending --job-type audio_chapter_segments --limit 20
```
