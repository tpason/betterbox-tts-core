#!/usr/bin/env bash
# Ship lane: soft-edit ONLY chapters that fail pre-audio / ship-killer gate.
# Does not retranslate. Use after profile=sbp translate or on an already-polished story.
#
# Usage:
#   bash scripts/story_pipeline/run_ship_fail_soft_edit.sh \
#     --story-id 0f3e3695-cb82-4e51-bc60-9d766c206f4e \
#     --from-chapter 1 --to-chapter 20
#
# Env:
#   SOFT_EDIT_MODEL (default qwen3:14b)
#   STORY_DATABASE_URL
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"
PY="${ROOT}/viterbox/venv/bin/python"
export STORY_DATABASE_URL="${STORY_DATABASE_URL:-postgresql://betterbox:betterbox@127.0.0.1:54329/betterbox_story}"

STORY_ID=""
FROM=1
TO=0
EXTRA=()
while [[ $# -gt 0 ]]; do
  case "$1" in
    --story-id) STORY_ID="$2"; shift 2 ;;
    --from-chapter) FROM="$2"; shift 2 ;;
    --to-chapter) TO="$2"; shift 2 ;;
    *) EXTRA+=("$1"); shift ;;
  esac
done
if [[ -z "$STORY_ID" ]]; then
  echo "usage: $0 --story-id UUID [--from-chapter N] [--to-chapter N]" >&2
  exit 2
fi
if [[ "$TO" -le 0 ]]; then
  TO=99999
fi

GATE_JSON="/tmp/ship_fail_gate_${STORY_ID}.json"
echo "[ship-fail] running pre-audio gate → $GATE_JSON"
"$PY" scripts/story_pipeline/run_pre_audio_quality_gate.py \
  --story-id "$STORY_ID" \
  --from-chapter "$FROM" \
  --to-chapter "$TO" \
  --json-out "$GATE_JSON" || true

FAIL_CHS="$("$PY" - <<PY
import json
from pathlib import Path
p = Path("$GATE_JSON")
if not p.exists():
    print("")
    raise SystemExit(0)
data = json.loads(p.read_text(encoding="utf-8"))
fails = []
rows = data.get("chapters") or []
for row in rows:
    if not isinstance(row, dict):
        continue
    n = row.get("chapter")
    blocking = row.get("blocking") or []
    ok = row.get("ok")
    if ok is False or (isinstance(blocking, list) and len(blocking) > 0):
        if n is not None:
            fails.append(int(n))
print(",".join(str(x) for x in sorted(set(fails))))
PY
)"

if [[ -z "$FAIL_CHS" ]]; then
  echo "[ship-fail] no FAIL chapters in range — nothing to soft-edit"
  exit 0
fi

echo "[ship-fail] soft-edit FAIL chapters: $FAIL_CHS"
exec "$PY" -u scripts/story_pipeline/soft_edit_pass.py \
  --story-id "$STORY_ID" \
  --from-chapter "$FROM" \
  --to-chapter "$TO" \
  --chapters "$FAIL_CHS" \
  --edit-mode prose_soften \
  --vi-model "${SOFT_EDIT_MODEL:-qwen3:14b}" \
  --overwrite \
  "${EXTRA[@]}"
