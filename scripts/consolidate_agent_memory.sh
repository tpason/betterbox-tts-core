#!/usr/bin/env bash
# Consolidate .agent/ handoff + pipeline hints → PROJECT_CONTEXT.md
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
exec "$ROOT/viterbox/venv/bin/python" "$ROOT/scripts/story_pipeline/consolidate_agent_memory.py" "$@"
