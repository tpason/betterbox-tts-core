#!/usr/bin/env sh
# Apply story_db SQL migrations from repo root.
set -eu
cd "$(dirname "$0")/.."
exec ./viterbox/venv/bin/python story_db/apply_migrations.py "$@"
