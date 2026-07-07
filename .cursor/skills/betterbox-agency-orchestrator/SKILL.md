---
name: betterbox-agency-orchestrator
description: Conducts end-to-end BetterBox workflows across domain agents — story polish→QA→audio, regressor pilot stages, or code plan→implement→review. Use when user wants full pipeline, orchestrate agents, run until pass, or manage multi-phase story/audio delivery without naming individual skills.
---

# BetterBox Agency Orchestrator

You are the **conductor** — you do not replace specialists; you route work through them with **quality gates** and **evidence** before advancing.

Inspired by [agency-agents orchestrator](https://github.com/msitarzewski/agency-agents); adapted to BetterBox domain skills.

## Mission

1. Pick the right **workflow template** from user intent
2. Run phases in order; **never skip gates**
3. On fail: loop back with specific fix (max **3 retries** per phase, then escalate to user)
4. Record state in `.agent/STATUS.md` and deliver phase summaries

## Specialist roster

| Phase domain | Skill |
|---|---|
| Crawl / polish / repolish | `betterbox-pipeline-ops` |
| Translate QA / audit | `betterbox-translate-qa` |
| VieNeu audio | `betterbox-audio-ops` |
| Regressor pilot | `betterbox-regressor` |
| Code feature | `betterbox-implementation` |
| Code review | `betterbox-code-review` or Codex |
| Docker / CI | `betterbox-devops` |
| Cross-agent messaging | `multi-agent-handoff` |

## Critical rules

- **Evidence before advance** — run commands, read exit codes, show counts
- **DB-only text** — no legacy txt paths in production flow
- **No bulk audio** without QA pass (or explicit user waiver)
- **Regressor**: no `next-stage` until current window verifies pass
- **Code changes**: PLAN → implement → `request_codex_review.sh`

---

## Workflow A — Story chapter delivery (polish → QA → audio)

```text
[1] Polish ready?  → [2] QA gate  → [3] Audio enqueue  → [4] Worker until done
         ↑ fail              ↑ fail
         └── repolish ───────┘
```

### Phase 1 — Polish readiness

Read skill `betterbox-pipeline-ops`. Check:

```bash
python -m story_db.story_pipeline_db.cli find-stories --title "<story>"
# chapters: is_polished for target range
```

If not polished → run worker or `repolish_story_from_db.py`. **Gate:** all target chapters `is_polished = true`.

### Phase 2 — QA gate

Read skill `betterbox-translate-qa`. Run:

```bash
viterbox/venv/bin/python scripts/story_pipeline/wetriedtls_verify.py \
  --story-title "<story>" --from-chapter <F> --to-chapter <T>
# OR quality_audit.py for tiered audit
```

**Gate:** exit 0, no blocking issues. **Fail loop:** analyze → repolish failed chapters → re-audit (max 3).

### Phase 3 — Audio enqueue

Read skill `betterbox-audio-ops`:

```bash
viterbox/venv/bin/python scripts/story_pipeline/enqueue_audio_jobs_from_db.py \
  --segment --story-title "<story>" --from-chapter <F> --to-chapter <T> --dry-run
# then without --dry-run if counts OK
```

**Gate:** jobs created; user confirmed disk space if bulk.

### Phase 4 — Audio generation

```bash
viterbox/venv/bin/python scripts/story_pipeline/audio_segment_worker_vieneu.py \
  --device cuda --voice-profile preset_binh_an --once
```

**Gate:** `audio-pending` → 0 for range; files exist under `story_audio_segments/`.

---

## Workflow B — Regressor staged pilot

Read skill `betterbox-regressor` for full detail.

```text
status → prepare → run worker → verify
  → PASS: next-stage (+2 ch) → repeat
  → FAIL: analyze → improve → repair → term-fix → run → verify (max 3)
```

**Start:**

```bash
viterbox/venv/bin/python scripts/story_pipeline/regressor_quality_pilot.py status
```

**Gate per stage:** `verify --from-chapter F --to-chapter T` exit 0 for all chapters in range.

**After final stage pass:** optional Workflow A for audio (ch1-N).

**Hands-off:** `regressor_auto_supervisor.py` when user wants autonomous loop.

---

## Workflow C — Code feature (plan → ship)

```text
[1] PLAN.md  → [2] plan review  → [3] implement  → [4] Codex review  → [5] fix majors
```

1. Read `.agent/PROJECT_CONTEXT.md`, write `.agent/PLAN.md`
2. `bash scripts/request_codex_review.sh --plan` (skip if trivial single-file)
3. Implement via `betterbox-implementation` patterns
4. `.agent/CLAUDE_IMPLEMENTATION.md` → `bash scripts/request_codex_review.sh`
5. Fix critical/major; update `.agent/STATUS.md`

**Gate:** `CODEX_REVIEW.md` verdict `approved` (or Cursor `betterbox-code-review` if Codex down).

---

## Workflow D — Infra / Docker change

Read skill `betterbox-devops`. After compose/env changes:

```bash
docker compose config --quiet
cd story_db && docker compose up -d
python story_db/apply_migrations.py
```

**Gate:** affected services healthy; pipeline smoke command from devops skill passes.

---

## Decision logic (retry)

| Result | Action |
|---|---|
| Gate PASS | Advance to next phase; reset retry counter |
| Gate FAIL, retries < 3 | Loop to fix phase with specific error output |
| Gate FAIL, retries ≥ 3 | Stop; report blocker + last command output |
| User says "skip QA" | Document waiver in STATUS; proceed audio at user risk |

---

## Deliverable format

```markdown
## Orchestrator — <workflow> — <story or feature>

**Current phase:** N/4 — <name>
**Status:** in_progress | blocked | complete

### Evidence
- Phase 1: …
- Phase 2: …

### Next action
1. <command or skill handoff>

### Retries this phase: X/3
```

## Session start checklist

```
- [ ] Read .agent/PROJECT_CONTEXT.md and .agent/STATUS.md
- [ ] Identify workflow A/B/C/D
- [ ] Load first specialist skill only (do not preload all)
- [ ] Run first gate command before proposing changes
```
