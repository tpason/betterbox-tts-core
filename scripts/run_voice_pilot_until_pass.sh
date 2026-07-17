#!/usr/bin/env bash
# Pause bulk → unit-test calque mop → re-run novel voice pilot until chapters pass.
#
# Usage:
#   bash scripts/run_voice_pilot_until_pass.sh
#   FROM=1 TO=5 MAX_ATTEMPTS=2 bash scripts/run_voice_pilot_until_pass.sh
#
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
export PYTHONPATH="${ROOT}:${ROOT}/scripts/story_pipeline:${PYTHONPATH:-}"

STORY_ID="${STORY_ID:-1a1af87a-e85e-476f-87b7-1aeac2dadb1d}"
PYTHON="${ROOT}/viterbox/venv/bin/python"
LOG_DIR="${LOG_DIR:-/tmp/betterbox-regressor}"
LOG="${LOG:-$LOG_DIR/voice-pilot-until-pass.log}"
FROM="${FROM:-1}"
TO="${TO:-5}"
MAX_ATTEMPTS="${MAX_ATTEMPTS:-2}"
GENRE="${GENRE:-korean_cultivation}"

mkdir -p "$LOG_DIR"
: >"$LOG"

log() { echo "[VOICE_LOOP] $(date -Iseconds) $*" | tee -a "$LOG"; }

pause_bulk() {
  log "pause bulk/supervisor/watch (keep Ollama for pilot)"
  pkill -f "polish_worker.py.*${STORY_ID}" 2>/dev/null || true
  pkill -f "regressor_auto_supervisor.py" 2>/dev/null || true
  pkill -f "regressor_auto_verify.py" 2>/dev/null || true
  pkill -f "run_regressor_watch.sh" 2>/dev/null || true
  sleep 2
}

log "unit tests (quality + soft_voice mop)"
if ! PYTHONPATH="$PYTHONPATH" "$PYTHON" scripts/story_pipeline/tests_quality_checks.py >>"$LOG" 2>&1; then
  log "FAIL unit tests — abort"
  exit 1
fi
log "unit tests OK"

pause_bulk

export NOVEL_VOICE_REWRITE="${NOVEL_VOICE_REWRITE:-1}"
export NOVEL_TRANSLATE_MODE="${NOVEL_TRANSLATE_MODE:-voice_draft}"
export ENTITY_PLACEHOLDERS="${ENTITY_PLACEHOLDERS:-1}"
export QUALITY_BLOCK_READING_VOICE="${QUALITY_BLOCK_READING_VOICE:-1}"
export VOICE_REWRITE_MAX_EDIT_RATIO="${VOICE_REWRITE_MAX_EDIT_RATIO:-0.42}"
export NOVEL_SAVE_LLM_JUDGE="${NOVEL_SAVE_LLM_JUDGE:-warn}"
export REGRESSOR_PILOT_SOFT_SAVE="${REGRESSOR_PILOT_SOFT_SAVE:-1}"

# Skip chapters already saved this session (optional): SKIP_IF_POLISHED_FRESH=1
skip_if_fresh="${SKIP_IF_POLISHED_FRESH:-0}"

failed_chs=()
for ch in $(seq "$FROM" "$TO"); do
  if [[ "$skip_if_fresh" == "1" ]]; then
    fresh=$("$PYTHON" -c "
from story_db.story_pipeline_db.db import connect
from soft_voice import soft_voice_quality_issues
SID='$STORY_ID'; ch=$ch; genre='$GENRE'
with connect() as c:
    r=c.execute('SELECT polished_text_content, updated_at FROM chapters WHERE story_id=%s::uuid AND chapter_number=%s',(SID,ch)).fetchone()
text=(r['polished_text_content'] or '') if r else ''
issues=soft_voice_quality_issues(text, genre=genre) if text else ['empty']
bad=[i for i in issues if i.startswith(('stiff_prose','stiff_calque','monologue','dry_rhythm'))]
print('0' if text and not bad else '1')
" 2>/dev/null || echo 1)
    if [[ "$fresh" == "0" ]]; then
      log "ch${ch} SKIP — polished already clean"
      continue
    fi
  fi
  ok=0
  for attempt in $(seq 1 "$MAX_ATTEMPTS"); do
    log "ch${ch} attempt ${attempt}/${MAX_ATTEMPTS}"
    set +e
    "$PYTHON" scripts/story_pipeline/run_novel_translation.py \
      --story-id "$STORY_ID" \
      --chapter "$ch" \
      --genre "$GENRE" \
      --save >>"$LOG" 2>&1
    ec=$?
    set -e
    if [[ "$ec" -eq 0 ]]; then
      log "ch${ch} PASS"
      # Generic ratchet: learn → mop N → catchup earlier chapters (DocLN optional)
      if [[ "${QUALITY_RATCHET:-1}" == "1" ]]; then
        log "ch${ch} quality ratchet…"
        RATCHET_ARGS=(
          --story-id "$STORY_ID"
          --chapter "$ch"
          --genre "$GENRE"
          --catchup-from "${RATCHET_CATCHUP_FROM:-1}"
          --write
          --apply-mop
        )
        if [[ "${DOCLN_CURRICULUM:-0}" == "1" ]]; then
          RATCHET_ARGS+=(--with-docln-curriculum)
        fi
        set +e
        "$PYTHON" scripts/story_pipeline/quality_ratchet.py "${RATCHET_ARGS[@]}" >>"$LOG" 2>&1
        cur_ec=$?
        set -e
        log "ch${ch} ratchet exit=$cur_ec"
      fi
      ok=1
      break
    fi
    log "ch${ch} FAIL exit=$ec — see blocking in $LOG"
    # Deterministic mop on whatever is currently polished (may be old) then soft-edit voice
    "$PYTHON" - <<PY >>"$LOG" 2>&1 || true
from story_db.story_pipeline_db.db import connect
from soft_voice import apply_post_polish_deterministic_fixes, soft_voice_quality_issues
from check_translation_quality import run_full_quality_check

SID = "$STORY_ID"
ch = $ch
genre = "$GENRE"
with connect() as c:
    row = c.execute(
        "SELECT polished_text_content FROM chapters WHERE story_id=%s::uuid AND chapter_number=%s",
        (SID, ch),
    ).fetchone()
text = (row["polished_text_content"] or "") if row else ""
if not text.strip():
    print("[MOP] no polished text in DB yet")
else:
    fixed, corr = apply_post_polish_deterministic_fixes(text, genre=genre)
    blocking, warnings = run_full_quality_check(fixed, genre=genre, source_language="en")
    rv = [b for b in blocking if b.startswith(("stiff_prose", "stiff_calque", "dry_rhythm", "monologue"))]
    print("[MOP] corrections", corr)
    print("[MOP] remaining reading blockers", rv[:12])
    issues = soft_voice_quality_issues(fixed, genre=genre)
    print("[MOP] soft_voice issues", issues[:12])
PY
  done
  if [[ "$ok" -ne 1 ]]; then
    failed_chs+=("$ch")
    log "STOP — ch${ch} failed after ${MAX_ATTEMPTS} attempts"
    break
  fi
done

if [[ ${#failed_chs[@]} -eq 0 ]]; then
  log "ALL PASS ch${FROM}-${TO}"
  "$PYTHON" scripts/story_pipeline/regressor_quality_pilot.py status \
    --from-chapter "$FROM" --to-chapter "$TO" 2>&1 | tee -a "$LOG" || true
  exit 0
fi

log "FAILED chapters: ${failed_chs[*]}"
exit 1
