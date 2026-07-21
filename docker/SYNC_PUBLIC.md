# Sync local ↔ VPS public stack

VPS runs reader + optional crawl. Local runs polish/TTS. Sync keeps them aligned.

## Commands

```bash
bash docker/scripts/sync_public_stack.sh push-content   # local → VPS (polished content)
bash docker/scripts/sync_public_stack.sh pull-content   # VPS → local (after VPS crawl)
bash docker/scripts/sync_public_stack.sh pull-reader
bash docker/scripts/sync_public_stack.sh push-media
bash docker/scripts/sync_public_stack.sh pull-full --yes  # before canceling VPS
```

## Daily cron (00:00 Asia/Ho_Chi_Minh)

```text
pull-content → pull-reader → push-content
```

```bash
crontab -l | grep sync_public
tail -f story_data/sync/cron.log
```

## Deploy (code)

See [DEPLOY_PUBLIC.md](DEPLOY_PUBLIC.md) — manual scripts + GitHub Actions on merge to `main`.

## Who wins

| Set | Direction | Notes |
|---|---|---|
| CONTENT | bi-directional via upsert | Nightly: pull VPS crawl, then push local polish |
| READER | VPS → local | users, bookmarks, comments |
| SKIP | never | story_jobs, admin_*, pipeline_runs |

`pull-content` uses `MERGE_MODE=pull`: VPS raw/catalog updates apply, but local `polished_*` / `translated_*` / `audio_*` / quality / reader_formatted are never cleared by a raw-only VPS row. `push-content` still overwrites VPS with local authority.

## Checklist before canceling VPS

1. `bash docker/scripts/sync_public_stack.sh pull-full --yes`
2. Verify dumps under `story_data/sync/`
3. Keep `vps_secrets_*.txt` offline
4. Cancel Hetzner billing
