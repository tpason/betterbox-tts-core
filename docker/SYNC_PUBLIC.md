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

## Daily cron (00:00 Asia/Ho_Chi_Minh) + catch-up

```text
pull-content → pull-reader → push-content
```

`sync_public_cron.sh` retries (~6 × 5 min) when VPS SSH/postgres is down (deploy window).
Success stamps `story_data/sync/last_ok.day`. `--catch-up` no-ops if already ok today
(used by `@reboot` and hourly safety so a missed midnight does not wait until tomorrow).

```bash
crontab -l | grep sync_public
tail -f story_data/sync/cron.log
cat story_data/sync/last_ok.day
# manual catch-up now:
bash docker/scripts/sync_public_cron.sh --catch-up
```

## Deploy (code)

See [DEPLOY_PUBLIC.md](DEPLOY_PUBLIC.md) — manual scripts + GitHub Actions on merge to `main`.

## Who wins

| Set | Direction | Notes |
|---|---|---|
| CONTENT | bi-directional via upsert | Nightly: pull VPS crawl, then push local polish |
| READER | VPS → local | users, bookmarks, comments |
| SKIP | never | story_jobs, admin_*, pipeline_runs |

`push-content` also runs **`push_media`** (rsync `story_data/covers/` → VPS). Generated ComfyUI covers stay **gitignored**; do not commit PNGs — sync via rsync so the public reader mount `/covers/...` stays filled.

```bash
# After local cover batch:
bash docker/scripts/sync_public_stack.sh push-media      # PNG files only
bash docker/scripts/sync_public_stack.sh push-content    # DB cover_image_url + media
```


## Checklist before canceling VPS

1. `bash docker/scripts/sync_public_stack.sh pull-full --yes`
2. Verify dumps under `story_data/sync/`
3. Keep `vps_secrets_*.txt` offline
4. Cancel Hetzner billing
