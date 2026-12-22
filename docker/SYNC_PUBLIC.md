# Sync local ↔ VPS public stack

VPS is always-on (reader + crawl). Local is intermittent (polish/TTS).

**Policy:** do **not** cron-sync continuously. Sync **after** a translate/polish batch
finishes (e.g. `run_soldier_bulk_gated.sh` → `push-content`), or manually when idle.
`--apply` skips while local translate/polish (or cover `--write`) is running.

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
**Polish safety:** `--apply` skips while `run_novel_bulk_gated` / `run_novel_translation` /
`polish_worker` / etc. are running (avoids pull-content clobbering in-progress chapters).
Pull merge keeps local `/covers/...` and never replaces a non-empty local cover with blank VPS.
Fingerprint includes `covers_local` count so finished cover batches still push to VPS.

After a polish batch or cover batch (machine idle):

```bash
bash docker/scripts/sync_public_stack.sh push-content
# or: bash docker/scripts/sync_public_reconcile.sh --apply
```

Logs / stamp: `story_data/sync/reconcile.log`, `last_reconcile.json`.

## Cron (local machine)

**Do not** install hourly/`@reboot` reconcile while polish runs on this host.
Sync is event-driven (post-batch `push-content`), not continuous.

```bash
crontab -l | grep sync_public   # should be empty for reconcile
bash docker/scripts/sync_public_reconcile.sh --check
tail -f story_data/sync/reconcile.log
```

`sync_public_cron.sh` remains a thin wrapper → `--apply` for legacy one-off calls.

## Disk hygiene (VPS `/tmp`)

`sync_public_stack.sh` writes remote dumps under `/tmp/betterbox_*.dump` during transfer, then **deletes them after a successful** push/pull. Local dumps stay in `story_data/sync/`. Leftover remote dumps (e.g. from failed runs or older script versions) are safe to delete when no sync is active; do not remove Postgres volumes. Cover bytes live on R2; `story_data/covers` on the VPS is only the 404 fallback.

## Deploy (code)

See [DEPLOY_PUBLIC.md](DEPLOY_PUBLIC.md).

## Merge natural keys

`pull-content` / `push-content` upsert via `sync_merge_content_from_staging.sh`.

- `sources` conflict on **`code`** (keep live `id`); remap `stories.source_id`
- `categories` conflict on **`slug`** (keep live `id`); remap category FKs
- `stories` conflict on **`(source_id, source_url)`** (keep live `id`); remap `story_id` on chapters / story_categories / audio / quality / rank snapshots
- `chapters` conflict on `(story_id, chapter_number)`; remap `chapter_audio_segments.chapter_id` and `chapter_quality_reports.chapter_id` to live chapter ids

This avoids `sources_code_key` failures when VPS and local created the same source (e.g. `self_publish`) with different UUIDs.

Local dumps: `pull-content` keeps the newest **2** `content_from_vps_*.dump` files. Merge failure **rc=3** stops reconcile retries (no 6× re-download).

## Who wins

| Set | Direction | Notes |
|---|---|---|
| CONTENT | bi-directional upsert | pull VPS crawl first, then push local polish |
| READER | VPS → local | users, bookmarks, comments |
| SKIP | never | story_jobs, admin_*, pipeline_runs |

`push-content` also runs **`push_media`** (upload `story_data/covers/` to R2, rsync reader assets).

## Hybrid crawl: local ↔ VPS shared DB

Preferred path for DocLN / FanMTL / cover gen: **one Postgres on the VPS**. Local opens an SSH tunnel and writes directly. VPS crawler keeps a different `CRAWLER_SOURCES` allowlist (no `docln` / `fanmtl`) so claims never overlap.

```bash
# 1) One-time: copy secrets, fill POSTGRES_PASSWORD from VPS .env.public
cp .env.vps-remote.example .env.vps-remote

# 2) VPS postgres must publish loopback only (docker-compose.public.yml):
#    ports: ["127.0.0.1:5432:5432"]
#    Then on VPS: docker compose -f docker-compose.public.yml --env-file .env.public up -d postgres

# 3) Tunnel + local-only sources (USE_VPS_DB=1 default — no dump reconcile)
bash docker/scripts/vps_db_tunnel.sh start
bash docker/scripts/vps_db_tunnel.sh check
DOCLN_LIMIT_STORIES=1 bash docker/scripts/run_local_docln_crawl.sh
DOCLN_DISCOVER=1 bash docker/scripts/run_local_docln_crawl.sh
FANMTL_LIMIT_STORIES=1 bash docker/scripts/run_local_fanmtl_crawl.sh

# 4) Cover gen (Comfy local GPU) → DB URL on VPS + rsync PNGs
bash docker/scripts/run_local_cover_gen.sh --missing-local --limit 20 --write
```

| Role | Sources / tools |
|---|---|
| VPS crawler | `CRAWLER_SOURCES=truyenfull_today,royalroad,...` — **never** add `docln` / `fanmtl` |
| Local DocLN | `run_local_docln_crawl.sh` → `--sources docln` `--worker-id local-docln` |
| Local FanMTL | `run_local_fanmtl_crawl.sh` → `--sources fanmtl` `--worker-id local-fanmtl` |
| Local covers | `run_local_cover_gen.sh` → tunnel + Comfy + `push-media` |

Conflict safety: `claim_active_stories` filters by `source_code` + `FOR UPDATE SKIP LOCKED`.

### Legacy dual-DB DocLN (dump reconcile)

Only if you intentionally keep a separate local Postgres:

```bash
USE_VPS_DB=0 DOCLN_SYNC=1 bash docker/scripts/run_local_docln_crawl.sh
```

Dump sync (`sync_public_reconcile`) remains useful for polish/reader backup — not required for DocLN when using the shared VPS DB.

Cron examples: `story_db/cron.example` (tunnel + DocLN every 6h; discover once daily).

## Checklist before canceling VPS

1. `bash docker/scripts/sync_public_stack.sh pull-full --yes`
2. Verify dumps under `story_data/sync/`
3. Keep `vps_secrets_*.txt` offline
4. Cancel Hetzner billing
