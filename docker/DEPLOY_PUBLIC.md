# Deploy public VPS (reader + optional crawl)

## Manual deploy

```bash
# Reader only (after story_reader code change)
bash docker/scripts/deploy_public_reader.sh

# Full stack files + crawler profile + reader rebuild
bash docker/scripts/deploy_public_stack.sh
# Skip reader: WITH_READER=0 bash docker/scripts/deploy_public_stack.sh
# Skip crawl:  WITH_CRAWL=0 bash docker/scripts/deploy_public_stack.sh
```

On VPS, crawler is behind Compose profile `crawl`:

```bash
cd /opt/linhquyen
docker compose -f docker-compose.public.yml --env-file .env.public --profile crawl up -d --build
docker compose -f docker-compose.public.yml --env-file .env.public logs -f story-crawler
```

Crawl is **raw-only** (`CRAWLER_NO_ENQUEUE_POLISH=1`). Polish stays on local GPU/Ollama; nightly cron `pull-content` → `pull-reader` → `push-content`.

## CI/CD (deploy on merge to main)

### story_reader repo (`tpason/story-reader`)

Workflow: `.github/workflows/deploy-public.yml`  
Trigger: push to `main` or **Actions → Deploy public reader → Run workflow**.

Secrets (repo Settings → Secrets → Actions):

| Secret | Value |
|---|---|
| `VPS_SSH_KEY` | Private key for SSH (contents of `~/.ssh/id_ed25519` or deploy key) |
| `VPS_HOST` | optional, default `root@167.233.211.214` |
| `VPS_PATH` | optional, default `/opt/linhquyen` |

### BetterBox-TTS root (`tpason/betterbox-tts-core`)

Workflow: `.github/workflows/deploy-public.yml`  
Trigger: push to `main` when compose/crawler/deploy paths change, or manual dispatch.

Deploys **compose + crawler pipeline only** (`WITH_READER=0`). Reader deploys from the story-reader repo.

Same `VPS_SSH_KEY` (+ optional `VPS_HOST`) secret on the **root** repo.

`.env.public` is provisioned once on the VPS (not from CI).
### One-time: authorize GitHub Actions SSH

On VPS:

```bash
# Add the public half of the key you put in VPS_SSH_KEY
mkdir -p /root/.ssh && chmod 700 /root/.ssh
echo 'ssh-ed25519 AAAA... github-actions-deploy' >> /root/.ssh/authorized_keys
chmod 600 /root/.ssh/authorized_keys
```

Prefer a **dedicated deploy key** (not your personal laptop key).
