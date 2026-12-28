# Deploy public VPS (reader + crawl + discovery)

## Manual deploy

```bash
# Reader only (after story_reader code change)
bash docker/scripts/deploy_public_reader.sh

# Full stack files + crawler/discovery + optional reader rebuild
bash docker/scripts/deploy_public_stack.sh
# Skip reader: WITH_READER=0 bash docker/scripts/deploy_public_stack.sh
# Skip crawl:  WITH_CRAWL=0 bash docker/scripts/deploy_public_stack.sh
```

### DB migrations (required with schema-changing features)

`deploy_public_stack.sh` and `deploy_public_reader.sh` both run
`docker/scripts/apply_public_migrations.sh` **before** recreating reader/crawler
consumers. Pending files under `story_db/migrations/*.sql` are applied via
Postgres and recorded in `schema_migrations`.

| Rule | Why |
|---|---|
| Ship SQL in **root** `story_db/migrations/` and deploy stack (or ensure files are on VPS) **before**/with reader features that need them | Reader CI only applies SQL already on the VPS |
| Migrations 040 + 041 (`stories.reading_language`) must be on the VPS before the Vietnamese-first reader | Reader CI stops before replacing the running image if the column is missing |
| Migration 042 (`reader_error_events`) should reach the VPS with the same stack deploy | Without it the reader still works, but errors only go to the container log |
| Do not rely on `apply_migrations.py` re-running the full history on prod | Some older SQL is not idempotent |
| Fresh empty DB only: `BOOTSTRAP_EXISTING=0 bash docker/scripts/apply_public_migrations.sh` | Default bootstrap assumes an already-migrated public DB |

On VPS, crawl + discovery share Compose profile `crawl`:

```bash
cd /opt/linhquyen
docker compose -f docker-compose.public.yml --env-file .env.public --profile crawl up -d --build
docker compose -f docker-compose.public.yml --env-file .env.public logs -f story-crawler
docker compose -f docker-compose.public.yml --env-file .env.public logs -f story-discovery
```

- Crawl: raw chapters only (`CRAWLER_NO_ENQUEUE_POLISH=1`). Allowlist reachable HTTP sources (see `.env.public.example`): truyenfull + royalroad + fanmtl/freewebnovel/lightnovelpub/jadescrolls/sttruyen. `CRAWLER_WORKERS=4`, interval ~180s, `CRAWLER_ONLY_INCOMPLETE=0` to recheck completed for new chapters.
- Scale crawlers (solo / low reader load):  
  `docker compose -f docker-compose.public.yml --env-file .env.public --profile crawl up -d --scale story-crawler=2`
- **Blocked on VPS datacenter IP:** DocLN / Wattpad VN / Hako / TruyenChuHay — crawl on local against the **shared VPS DB** (SSH tunnel). See [SYNC_PUBLIC.md](SYNC_PUBLIC.md) § Hybrid crawl.
- Postgres publishes **loopback only** (`127.0.0.1:5432`) for that tunnel — never `0.0.0.0`. After compose change: `docker compose -f docker-compose.public.yml --env-file .env.public up -d postgres`
- Discovery: every 6h (`DISCOVERY_INTERVAL_SECONDS=21600`), sources `truyenfull_today,royalroad,fanmtl` (HTTP only; no Playwright)
- Do **not** enable Playwright sources (`skydemonorder`, `qidian`) on ~4GB VPS
- Env lists may use commas; scheduler scripts normalize commas → spaces for argparse
- Realtime: reader runs `start:ws`; crawler/discovery POST `READER_REALTIME_URL` + token on new chapters
- Polish stays on local GPU/Ollama (can also use tunnel + shared DB). Dump sync remains optional for backup / dual-DB polish workflows.

```bash
# Smoke WS + broadcast (on VPS)
curl -sf http://127.0.0.1:3000/api/health
# From crawler net:
docker compose -f docker-compose.public.yml --env-file .env.public --profile crawl exec -T story-crawler \
  python scripts/story_pipeline/reader_realtime_broadcast.py --type notification_update
```

## CI/CD (deploy on push/merge to main)

### story_reader repo (`tpason/story-reader`)

Workflow: `.github/workflows/deploy-public.yml`  
Trigger: push to `main` or **Actions → Deploy public reader → Run workflow**.

| Secret | Value |
|---|---|
| `VPS_SSH_KEY` | Deploy private key |
| `VPS_HOST` | optional, default `root@167.233.211.214` |
| `VPS_PATH` | optional, default `/opt/linhquyen` |

### BetterBox-TTS root (`tpason/betterbox-tts-core`)

Workflow: `.github/workflows/deploy-public.yml`  
Trigger: push to `main` when compose/crawler/discovery/deploy paths change, or manual dispatch.

Deploys **compose + crawler + discovery** (`WITH_READER=0`). Reader from story-reader repo.

`.env.public` is provisioned once on the VPS (not from CI).

### One-time: authorize GitHub Actions SSH

```bash
mkdir -p /root/.ssh && chmod 700 /root/.ssh
echo 'ssh-ed25519 AAAA... github-actions-deploy' >> /root/.ssh/authorized_keys
chmod 600 /root/.ssh/authorized_keys
```

## CI/CD backlog (optional, not required)

| Item | Why | Priority |
|---|---|---|
| Branch protection on `main` (PR required) | Avoid broken direct pushes | Nice |
| Slack/Discord notify on Action failure | Catch silent deploy fails | Nice |
| VPS `flock` around compose up | Extra race safety if two deploys overlap | Low (already split reader/stack) |
| Zero-downtime / dual reader | Needs more RAM than CPX22 | Skip |
| Auto `push-content` from GitHub | Heavy DB; keep local cron | Skip |
| Playwright sources (skydemonorder/qidian) on VPS | Chromium ~1GB+; too heavy | Skip |
