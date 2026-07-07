---
name: pipeline-gotchas
description: Search and update BetterBox pipeline gotchas (Hermes-lite memory). Use before fixing translate/polish/workers/QA, after resolving repeated pipeline errors, or at session end to record lessons learned.
---

# Pipeline Gotchas (Hermes-lite)

Durable plain-text memory: `story_data/pipeline_gotchas.md`

## Before pipeline work

1. Search gotchas:
   ```bash
   viterbox/venv/bin/python scripts/story_pipeline/pipeline_gotchas.py search --query "<symptom, subsystem, error>"
   ```
2. Search ai-devkit memory (if available):
   ```bash
   npx ai-devkit@latest memory search --query "<same query>" --limit 5
   ```
3. Read `.agent/PROJECT_CONTEXT.md` consolidated section if present.

Trust repo code and fresh command output over stale memory.

## After fixing a repeated issue

If the same failure happened **≥ 2 times** or took non-obvious debugging:

```bash
viterbox/venv/bin/python scripts/story_pipeline/pipeline_gotchas.py append \
  --title "Short actionable title" \
  --content "Context: ...\nGuidance: ...\nEvidence: file or command." \
  --tags "polish,qa" \
  --source "cursor"
```

Or let auto-record promote at 3 hits:
```bash
viterbox/venv/bin/python scripts/story_pipeline/pipeline_gotchas.py record \
  --issue "exact blocking message" --source "manual"
```

**Do not** auto-append translate/polish prompt rules without user review — use `quality_catchup` for story-specific learnings.

## Session end (non-trivial pipeline work)

1. Update `.agent/STATUS.md` with what changed and open items.
2. If lesson is reusable: append gotcha OR `npx ai-devkit@latest memory store` (see skill `memory`).
3. Optional consolidate:
   ```bash
   viterbox/venv/bin/python scripts/story_pipeline/consolidate_agent_memory.py --write
   ```

## Skill proposals (not auto-commit)

Draft new skills in `.agent/skill-proposals/<name>.md` for user approval before adding to `.agents/skills/`.

## Related

- `quality_catchup.py` — per-story glossary/rules (production)
- `regressor_office_context.py` — seeded domain rules
- Rule: `.cursor/rules/pipeline-gotchas.mdc`

## Auto-record sources

| Source | When |
|---|---|
| `polish_worker` | QualityGateError after catchup learn |
| `quality_audit` | Blocking issues on audit |
| `regressor_auto_verify` | Blocking verify failures |
| `pipeline_watchdog` | Dead jobs / stall anomalies |

## Auto-apply (prompt injection)

`build_gotchas_prompt_block()` runs automatically in:
- `novel_translation/context.py` → `learning_prompt_block()`
- `story_memory.py` → `build_story_memory_prompt()`

Env: `PIPELINE_GOTCHAS_APPLY=0` to disable. `PIPELINE_GOTCHAS_RECORD=0` to disable counting.
`PIPELINE_GOTCHAS_THRESHOLD=3` | `PIPELINE_GOTCHAS_PROMPT_MAX=8`

Consolidate `.agent/` (hourly in Docker analytics loop): `consolidate_agent_memory.py --write`
