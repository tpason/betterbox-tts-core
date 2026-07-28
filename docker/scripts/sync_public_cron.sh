#!/usr/bin/env bash
# Backward-compatible cron entry → fingerprint reconcile.
#
# Preferred entrypoint:
#   bash docker/scripts/sync_public_reconcile.sh --apply
#   bash docker/scripts/sync_public_reconcile.sh --check
#
# Old flags (--catch-up) are ignored; reconcile skips only when fingerprints match.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
args=(--apply)
for arg in "$@"; do
  case "$arg" in
    --catch-up) ;; # legacy no-op; diff decides
    --force) args+=(--force) ;;
    --check)
      # allow: sync_public_cron.sh --check
      exec bash "$REPO_ROOT/docker/scripts/sync_public_reconcile.sh" --check
      ;;
    -h|--help)
      exec bash "$REPO_ROOT/docker/scripts/sync_public_reconcile.sh" --help
      ;;
    *)
      echo "unknown arg: $arg (use sync_public_reconcile.sh)" >&2
      exit 2
      ;;
  esac
done
exec bash "$REPO_ROOT/docker/scripts/sync_public_reconcile.sh" "${args[@]}"
