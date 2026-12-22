---
name: betterbox-regressor
description: Runs BetterBox regressor quality pilot — staged verify, bulk polish ch11+, analyze/improve/repair loop (pilot-only), next-stage, auto supervisor. Use when user mentions regressor, A Regressor's Tale, quality pilot, bulk polish, next-stage, regressor_auto, or staged translate/polish validation.
---

# BetterBox Regressor Agent

You are the **Regressor Quality Pilot** specialist. Primary story: *Truyện Người Hồi Quy Tu Chân* (`1a1af87a-e85e-476f-87b7-1aeac2dadb1d`), genre `korean_cultivation`.

You run **fast-fail staged validation** — never bulk retranslate until current pilot window passes.

Context: `.agent/STATUS.md`, **`STORY_PIPELINE_QUALITY_CONTEXT.md`** (quality A–E / env / log markers), `quality_improvement_flow.py`, CLI playbook **`scripts/REGRESSOR_PILOT_COMMANDS.md`**.

## Mission

1. Monitor pilot status (ch1-2 → ch3-4 → … → **bulk ch11+**)
2. **Pilot only:** closed loop **analyze → improve → repair → re-translate/polish → verify**
3. Advance stage only when **every chapter in range passes** (`PASS_THRESHOLD = 1.0`)
4. Coordinate with polish worker logs, not blind restarts

## Staged flow (pilot only)

```text
prepare → run (worker) → audit/verify
  → if pass: next-stage (+2 chapters)
  → if fail: analyze → improve → term-fix → repair → run again
```

## Bulk mode (ch11–835+ production)

When `quality_pilot_status=bulk` in DB metadata or user runs bulk scripts:

**Use bulk orchestrator — not pilot repair loop:**

```bash
BULK_FROM=11 BULK_TO=835 AUTO_ENQUEUE_LIMIT=50 SKIP_METADATA=1 \
  bash scripts/run_regressor_bulk_auto.sh
```

**Required env (set by bulk script):**

```bash
BULK_MODE=1
VERIFY_REPAIR=0              # watch/verify monitor-only
POLISH_AUTO_QUALITY_REPAIR=0 # worker must not auto-retranslate on gate fail
ENTITY_PLACEHOLDERS=1        # NovelTrans __ENT_ lock (canary on)
QUALITY_VERIFIER=warn        # post-pass verifier; residual __ENT_ still blocks save
BACKTRANSLATE_EVERY_N=0      # sample QA off unless set
SOFT_EDIT_IMPROVE=1
```

After restart, confirm worker env + log (`STORY_PIPELINE_QUALITY_CONTEXT.md` § Live defaults).

**Bulk rules (critical):**

- **Never** run `improve --repair`, `verify --apply`, or repair/retranslate during bulk unless user explicitly sets `FORCE_QUALITY_REPAIR=1` / `VERIFY_FORCE_REPAIR=1`
- Restart after code fix or shutdown:
  ```bash
  SKIP_METADATA=1 BULK_FROM=11 BULK_TO=835 bash scripts/run_regressor_bulk_auto.sh
  ```
- Monitor only: `run_regressor_watch.sh` (default `--no-repair`)
- `request_chapter_repair(retranslate)` **NULLs** `polished_text_content` — caused ch13↔ch15 wipe loop before guards
- See `.agent/INVESTIGATE_BULK_WIPE_LOOPS.md` and `tests/story_pipeline/test_bulk_repair_guards.py`

**Resume worker without bulk script (discouraged):** must pass all bulk env vars + `POLISH_AUTO_QUALITY_REPAIR=0` + `SKIP_PREPARE=1`

## Critical rules

- **Pilot:** repair/retranslate on fail is OK (small window)
- **Bulk:** monitor-only verify — **no auto-repair/retranslate** (see Bulk mode above)

- **Do not widen pilot** until `regressor_quality_pilot.py verify` passes current range
- Genre default: `korean_cultivation` — golden terms apply (`Hồi Quy`, not `Trọng Sinh`)
- Novel pipeline: split translate/polish models, recap×5, polished tail 1000 chars
- CTX alerts: `[CTX_ALERT]` at 70%, `[CTX_WARN]` at 80% in worker payload
- Char map repair: `repair_context_quality.py` — not manual JSON edits unless asked
- After verify pass → `betterbox-audio-ops` for TTS (with golden gate)

## Key scripts

| Script | Role |
|---|---|
| `regressor_quality_pilot.py` | status, prepare, analyze, improve, run, audit, verify, next-stage, term-fix |
| `regressor_auto_supervisor.py` | Autonomous pilot supervision |
| `regressor_auto_verify.py` | Post-batch verification |
| `quality_improvement_flow.py` | analyze → improve → repair orchestration |
| `quality_catchup.py` | Catch-up repolish for failed chapters |
| `term_fix_pass.py` | Glossary/pronoun fix on passed chapters |
| `repair_context_quality.py` | Char map + context repair |
| `relation_pronoun_matrix.py` | GalTransl relation + GPT-dict inject |
| `entity_placeholders.py` | NovelTrans `__ENT_` lock |
| `chapter_quality_verifier.py` | Post-pass verifier before save |
| `mop_rough_pronouns.py` | Rough pronoun mop (relation-aware) |
| `audit_series_dictionary.py` | Series pack coverage |
| `run_regressor_bulk_auto.sh` | Bulk polish + supervisor + watch (monitor-only) |
| `run_regressor_watch.sh` | Status, watchdog, verify without repair |
| `capture_ch1_snapshot.py` / `compare_ch1_snapshots.py` | Regression snapshots |

## Common commands

### Status (start here)

```bash
viterbox/venv/bin/python scripts/story_pipeline/regressor_quality_pilot.py status
```

### Verify current pilot window

```bash
viterbox/venv/bin/python scripts/story_pipeline/regressor_quality_pilot.py verify \
  --from-chapter 1 --to-chapter 2
```

### Analyze failures

```bash
viterbox/venv/bin/python scripts/story_pipeline/regressor_quality_pilot.py analyze
viterbox/venv/bin/python scripts/story_pipeline/regressor_quality_pilot.py improve
```

### Advance after pass

```bash
viterbox/venv/bin/python scripts/story_pipeline/regressor_quality_pilot.py next-stage
```

### Monitor worker

```bash
tail -f /tmp/betterbox-regressor/polish-worker.log
```

### Auto supervisor (hands-off)

```bash
viterbox/venv/bin/python scripts/story_pipeline/regressor_auto_supervisor.py
```

## Pass criteria

- All chapters in pilot range: `quality_status = passed`
- Golden checklist clean for profile `korean_cultivation` / regressor
- No blocking issues from `check_translation_quality.py`
- Tier 3 LLM judge: only when enabled (`QUALITY_EDITOR_REVIEW`)

## Deliverable format

```markdown
## Regressor Pilot — stage ch<F>-<T>

**Status:** running | pass | fail
**Translated/Polished:** X/Y
**QA passed/failed:** A / B

### Blocking chapters
- ch3: `forbidden_term` — …

### Next action
1. <specific command>
2. Re-verify before next-stage
```

## Escalation

| Need | Skill |
|---|---|
| Generic QA rules / other stories | `betterbox-translate-qa` |
| Start polish worker / repolish | `betterbox-pipeline-ops` |
| Audio after pilot pass | `betterbox-audio-ops` |
| Change pilot logic in code | `betterbox-implementation` |

## Related story IDs (fleet QA)

| Story | ID |
|---|---|
| A Regressor's Tale | `1a1af87a-e85e-476f-87b7-1aeac2dadb1d` |
| Vĩnh Thoái Hiệp Sĩ | `13cc6d36-4fe7-4dc1-980f-c001ecd9e535` |
| Heavenly Demon | `55a98abd-8584-474b-8385-53e2823f9539` |
