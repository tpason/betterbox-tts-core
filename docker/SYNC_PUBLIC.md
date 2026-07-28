# Sync local ↔ VPS public stack

VPS is always-on (reader + crawl). Local is intermittent (polish/TTS).
**Correct flow:** when local boots / wakes → compare fingerprints → sync only if drifted.

## Preferred commands

```bash
# Diff only (exit 1 if drift)
bash docker/scripts/sync_public_reconcile.sh --check

# Compare then sync if needed (pull crawl/reader → push polish)
bash docker/scripts/sync_public_reconcile.sh --apply

# Force full cycle even if fingerprints match
bash docker/scripts/sync_public_reconcile.sh --apply --force
```

Low-level (manual):

```bash
bash docker/scripts/sync_public_stack.sh push-content   # local → VPS
bash docker/scripts/sync_public_stack.sh pull-content   # VPS → local
bash docker/scripts/sync_public_stack.sh pull-reader
bash docker/scripts/sync_public_stack.sh push-media
bash docker/scripts/sync_public_stack.sh pull-full --yes
```

## Fingerprints (cheap)

Compared on both sides:

| Field | Why |
|---|---|
| `stories` / `chapters` counts | VPS crawl ahead / local missing rows |
| `polished` count + `polished_at` max | local polish to push |
| `chapters.updated_at` max | any content churn |
| `reader_users` count + `updated_at` max | reader data to pull |

If content drifts → `pull-content` then `push-content`.  
If reader drifts → `pull-reader`.  
If equal → skip (no calendar `last_ok.day`).

**Cover safety:** `--apply` skips while `generate_story_cover_comfy.py --write` is running.
Pull merge keeps local `/covers/...` and never replaces a non-empty local cover with blank VPS.
Fingerprint includes `covers_local` count so finished cover batches still push to VPS.
After a cover batch: `bash docker/scripts/sync_public_reconcile.sh --apply` (or wait for hourly).

Logs / stamp: `story_data/sync/reconcile.log`, `last_reconcile.json`.

## Cron (local machine)

```text
@reboot  sleep 180 && reconcile --apply     # local vừa mở
15 * * * *           reconcile --apply     # khi máy đang bật; no-op nếu đã khớp
0 0 * * *            reconcile --apply     # optional nightly
```

```bash
crontab -l | grep sync_public
bash docker/scripts/sync_public_reconcile.sh --check
tail -f story_data/sync/reconcile.log
cat story_data/sync/last_reconcile.json
```

`sync_public_cron.sh` remains a thin wrapper → `--apply` for old crontab lines.

## Disk hygiene (VPS `/tmp`)

`sync_public_stack.sh` writes remote dumps under `/tmp/betterbox_*.dump` during transfer, then **deletes them after a successful** push/pull. Local dumps stay in `story_data/sync/`. Leftover remote dumps (e.g. from failed runs or older script versions) are safe to delete when no sync is active; do not remove Postgres volumes or `story_data/covers`.

## Deploy (code)

See [DEPLOY_PUBLIC.md](DEPLOY_PUBLIC.md).

## Who wins

| Set | Direction | Notes |
|---|---|---|
| CONTENT | bi-directional upsert | pull VPS crawl first, then push local polish |
| READER | VPS → local | users, bookmarks, comments |
| SKIP | never | story_jobs, admin_*, pipeline_runs |

`push-content` also runs **`push_media`** (rsync `story_data/covers/` → VPS).

## DocLN (local only)

DocLN is Cloudflare-protected against typical VPS/datacenter IPs. Crawl it on the local machine, then reconcile:

```bash
# Crawl + sync to VPS
bash docker/scripts/run_local_docln_crawl.sh

# Smoke (1 story, no sync)
DOCLN_LIMIT_STORIES=1 DOCLN_SYNC=0 bash docker/scripts/run_local_docln_crawl.sh

# With discovery of new catalogs
DOCLN_DISCOVER=1 bash docker/scripts/run_local_docln_crawl.sh
```

Cron examples: `story_db/cron.example` (`run_local_docln_crawl.sh` every 6h; discover once daily).

## Checklist before canceling VPS

1. `bash docker/scripts/sync_public_stack.sh pull-full --yes`
2. Verify dumps under `story_data/sync/`
3. Keep `vps_secrets_*.txt` offline
4. Cancel Hetzner billing
