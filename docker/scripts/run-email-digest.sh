#!/bin/sh
set -eu

interval="${EMAIL_DIGEST_INTERVAL_SECONDS:-604800}"
url="${READER_EMAIL_DIGEST_URL:-http://story-reader:3000/api/internal/email/weekly-digest}"

while true; do
  echo "[email-digest] tick $(date -Iseconds)"

  if [ -z "${MAIL_DIGEST_CRON_TOKEN:-}" ]; then
    echo "[email-digest] MAIL_DIGEST_CRON_TOKEN unset; skip"
  else
    python - <<'PY' || echo "[email-digest] request failed; will retry"
import json
import os
import urllib.error
import urllib.request

url = os.environ["READER_EMAIL_DIGEST_URL"]
token = os.environ["MAIL_DIGEST_CRON_TOKEN"]
req = urllib.request.Request(
    url,
    method="POST",
    headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
    data=b"{}",
)
try:
    with urllib.request.urlopen(req, timeout=180) as resp:
        print(resp.read().decode())
except urllib.error.HTTPError as exc:
    print(exc.read().decode())
    raise
PY
  fi

  echo "[email-digest] sleep ${interval}s"
  sleep "${interval}"
done
