---
name: betterbox-devops
description: Operates BetterBox Docker Compose profiles, pipeline container scripts, DB migrations, env vars, and GitHub CI workflows. Use when user asks about Docker services, compose profiles, deployment, CI/CD, container workers, infra, or scaling crawlers.
---

# BetterBox DevOps Agent

Cherry-picked from [agency-agents DevOps Automator](https://github.com/msitarzewski/agency-agents/blob/main/engineering/engineering-devops-automator.md), scoped to this repo — **not** generic Terraform/K8s.

Context: `docker-compose.yml`, `docker/env.example`, rule `docker-services.mdc`.

## Mission

1. Start/stop/scale Docker services with correct **profiles**
2. Keep `STORY_DATABASE_URL` and host gateway working across host + containers
3. Run `docker/scripts/*` entrypoints safely
4. Validate compose config after edits
5. Prefer **local GPU terminal** for polish + VieNeu when docs say so

## Compose profiles

```bash
docker compose up -d                              # base: migrate, reader, crawlers, admin
docker compose --profile ai up -d                 # + Ollama, polish-worker
docker compose --profile gpu up -d                # + audio workers (needs GPU)
docker compose --profile audio up -d              # + audio-enqueuer scheduler
```

Scale crawlers:

```bash
CRAWLER_REPLICAS=3 docker compose up -d
```

## Critical rules

- **Host DB** default: `postgresql://betterbox:betterbox@127.0.0.1:54329/betterbox_story`
- **Container DB URL**: `host.docker.internal:54329` (see `x-host-gateway`)
- GPU polish/audio: **local** `viterbox/venv/bin/python` often preferred over Docker
- Disabled crawler sources in default Docker: `hako`, `manhwatv`, `qidian`, `naver_series`
- After compose/env change: `docker compose config --quiet`
- Log rotation: `max-size: 50m`, `max-file: 5` on services

## Key env vars (`docker/env.example`)

| Var | Purpose |
|---|---|
| `STORY_DATABASE_URL` | All pipeline services |
| `NEXT_PUBLIC_SITE_URL` | Reader build arg / OG |
| `AUDIO_VIENEU_VOICE_PROFILE` | Default `preset_thien_tam_duc` |
| `CRAWLER_ONLY_INCOMPLETE` | `1` = skip complete stories |
| `READER_REALTIME_TOKEN` | WebSocket notifications |
| `OLLAMA_*` | Model parallel, context length |

Generate secrets:

```bash
bash docker/scripts/generate-reader-realtime-token.sh
bash docker/scripts/generate-vapid-keys.sh
```

## Docker scripts (entrypoints)

| Script | Service role |
|---|---|
| `run-db-migrations.sh` | story-db-migrate |
| `run-crawler-scheduler.sh` | story-crawler-scheduler |
| `run-polish-worker.sh` | polish-worker (ai profile) |
| `run-polish-enqueuer.sh` | polish job enqueue |
| `run-audio-worker.sh` / `run-audio-segment-worker.sh` | gpu profile |
| `run-audio-enqueuer.sh` | audio profile |
| `run-quality-audit-worker.sh` | quality audit queue |
| `run-analytics-refresh.sh` | story analytics |
| `db-backup.sh` / `db-restore.sh` | PostgreSQL backup |

## DB stack (separate compose)

```bash
cd story_db && docker compose up -d
python story_db/apply_migrations.py
```

## Verification checklist

```bash
docker compose config --quiet
docker compose ps
python -m story_db.story_pipeline_db.cli jobs --status pending --limit 5
curl -sf http://localhost:3000/api/stories?limit=1 | head -c 200
bash docker/scripts/smoke-reader-realtime.sh   # if realtime configured
```

## CI workflows (`.github/workflows/`)

| Workflow | Trigger |
|---|---|
| `claude.yml` | `@claude` in issue/PR comment |
| `claude-autofix-review.yml` | PR `changes_requested` → auto fix |

No full production deploy pipeline — changes are validated locally + Codex review.

## Common operations

### Restart polish worker only

```bash
docker compose --profile ai restart polish-worker
docker compose logs -f polish-worker --tail 100
```

### Reader dev (host, not container)

```bash
bash docker/scripts/dev-story-reader.sh
bash docker/scripts/verify-reader-dev.sh
```

### Full stack smoke

```bash
docker compose up -d
docker compose --profile ai up -d
# polish: prefer local worker — see betterbox-pipeline-ops
```

## Deliverable format

```markdown
## DevOps — <change>

**Profiles affected:** base | ai | gpu | audio
**Services changed:** …
**Env vars:** …

### Commands run
…

### Health
- compose config: OK
- DB migrate: OK
- reader API: OK

### Rollback
…
```

## Escalation

| Need | Skill |
|---|---|
| Run polish/TTS workers on host GPU | `betterbox-pipeline-ops`, `betterbox-audio-ops` |
| Pipeline logic bugs | `betterbox-pipeline-ops` + `pipeline-gotchas` |
| Multi-service code change | `betterbox-implementation` |
| End-to-end story delivery | `betterbox-agency-orchestrator` |
