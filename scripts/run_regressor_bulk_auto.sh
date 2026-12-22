#!/usr/bin/env bash
# Bulk Regressor: polish ch15→848 + continuous pilot verify + term-fix.
#
# Usage:
#   bash scripts/run_regressor_bulk_auto.sh
#   BULK_FROM=15 BULK_TO=848 bash scripts/run_regressor_bulk_auto.sh
#   SKIP_METADATA=1 bash scripts/run_regressor_bulk_auto.sh   # resume without metadata touch
#
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
export PYTHONPATH="${ROOT}:${PYTHONPATH:-}"

STORY_ID="1a1af87a-e85e-476f-87b7-1aeac2dadb1d"
PYTHON="${ROOT}/viterbox/venv/bin/python"
LOG_DIR="${LOG_DIR:-/tmp/betterbox-regressor}"
OLLAMA="${OLLAMA_URL:-http://127.0.0.1:11434}"
BULK_FROM="${BULK_FROM:-15}"
BULK_TO="${BULK_TO:-848}"
SUPERVISOR_INTERVAL="${SUPERVISOR_INTERVAL:-90}"
AUTO_ENQUEUE_LIMIT="${AUTO_ENQUEUE_LIMIT:-50}"
export BULK_MODE=1
export REGRESSOR_PILOT_SOFT_SAVE="${REGRESSOR_PILOT_SOFT_SAVE:-1}"
# Quality stack (GalTransl/NovelTrans/LoreWeave) — canary on for Regressor bulk
export ENTITY_PLACEHOLDERS="${ENTITY_PLACEHOLDERS:-1}"
export QUALITY_VERIFIER="${QUALITY_VERIFIER:-warn}"
export BACKTRANSLATE_EVERY_N="${BACKTRANSLATE_EVERY_N:-0}"
# Spine defaults (match STORY_PIPELINE_QUALITY_CONTEXT). Opt into Latency E1 with:
#   NOVEL_FAST_PROFILE=1 bash scripts/run_regressor_bulk_auto.sh
export NOVEL_VOICE_REWRITE="${NOVEL_VOICE_REWRITE:-1}"
export NOVEL_VOICE_REWRITE_MODE="${NOVEL_VOICE_REWRITE_MODE:-stiff_only}"
export NOVEL_TRANSLATE_MODE="${NOVEL_TRANSLATE_MODE:-voice_draft}"
export NOVEL_SPINE_PROFILE="${NOVEL_SPINE_PROFILE:-1}"
export NOVEL_SKIP_POLISH="${NOVEL_SKIP_POLISH:-1}"
export NOVEL_SKIP_FINAL_QA="${NOVEL_SKIP_FINAL_QA:-1}"
export NOVEL_SKIP_LLM_QA="${NOVEL_SKIP_LLM_QA:-1}"
export NOVEL_TAR_MAX_ITER="${NOVEL_TAR_MAX_ITER:-1}"
export NOVEL_RESOLVER_RISKS="${NOVEL_RESOLVER_RISKS:-high}"
export QUALITY_BLOCK_READING_VOICE="${QUALITY_BLOCK_READING_VOICE:-1}"
export NOVEL_FAST_PROFILE="${NOVEL_FAST_PROFILE:-0}"
# shellcheck disable=SC1091
source "$ROOT/scripts/story_pipeline/apply_novel_fast_env.sh"
if [[ "${NOVEL_FAST_PROFILE}" == "1" ]]; then
  echo "[BULK] NOVEL_FAST_PROFILE=1 — stiff_only, skip polish/FinalQA/LLM-QA, TAR×1 det, resolver medium+high"
else
  echo "[BULK] spine defaults — voice_draft+stiff_only, skip polish/FinalQA/LLM-QA, TAR×1, resolver high"
fi


mkdir -p "$LOG_DIR"

echo "[BULK] ch${BULK_FROM}-${BULK_TO} verify+term-fix while running"

if [[ "${SKIP_METADATA:-0}" != "1" ]]; then
  "$PYTHON" - <<PY
from story_db.story_pipeline_db import repository as repo
from story_db.story_pipeline_db.db import connect

STORY_ID = "$STORY_ID"
from_ch, to_ch = $BULK_FROM, $BULK_TO
repo.update_story_metadata(STORY_ID, {
    "quality_pilot_from": from_ch,
    "quality_pilot_to": to_ch,
    "quality_pilot_stage": f"{from_ch}-{to_ch}",
    "quality_pilot_status": "bulk",
})
with connect() as conn:
    n = conn.execute(
        """
        UPDATE chapters SET quality_status = NULL, quality_last_action = NULL, updated_at = now()
        WHERE story_id = %s::uuid AND chapter_number BETWEEN %s AND %s
          AND is_polished = FALSE AND quality_status IN ('failed', 'failed_manual')
        """,
        (STORY_ID, from_ch, to_ch),
    ).rowcount
print(f"[BULK] metadata bulk {from_ch}-{to_ch}, cleared {n} spurious qa=failed")
PY
fi

# Stop old processes
pkill -f "polish_worker.py.*${STORY_ID}" 2>/dev/null || true
pkill -f "regressor_auto_supervisor.py" 2>/dev/null || true
pkill -f "regressor_auto_verify.py.*watch" 2>/dev/null || true
sleep 2

echo "[BULK] worker enqueue_limit=${AUTO_ENQUEUE_LIMIT} (no auto-retranslate wipe)"
# POLISH_AUTO_QUALITY_REPAIR=0: JSON parse / gate fail → fail job, do not wipe via retranslate.
# VERIFY_REPAIR=0 + BULK_MODE=1: watch/verify must not enqueue retranslate.
PILOT_FROM="$BULK_FROM" PILOT_TO="$BULK_TO" SKIP_PREPARE=1 START_VERIFY=0 \
  START_SUPERVISOR=0 \
  AUTO_ENQUEUE_LIMIT="$AUTO_ENQUEUE_LIMIT" \
  TERM_FIX_PASS="${TERM_FIX_PASS:-auto}" \
  POLISH_AUTO_QUALITY_REPAIR=0 \
  bash scripts/start_regressor_phase1_worker.sh

echo "[BULK] supervisor → $LOG_DIR/supervisor.log"
# Soft-edit pack catchup: every N polished chapters, grow surfaces + apply deterministic.
export SOFT_EDIT_IMPROVE="${SOFT_EDIT_IMPROVE:-1}"
export SOFT_EDIT_IMPROVE_EVERY_N="${SOFT_EDIT_IMPROVE_EVERY_N:-10}"
export SOFT_EDIT_IMPROVE_WINDOW="${SOFT_EDIT_IMPROVE_WINDOW:-20}"
export SOFT_EDIT_IMPROVE_MIN_COUNT="${SOFT_EDIT_IMPROVE_MIN_COUNT:-2}"
export SOFT_EDIT_IMPROVE_APPEND_SURFACES="${SOFT_EDIT_IMPROVE_APPEND_SURFACES:-1}"
export SOFT_EDIT_IMPROVE_APPLY_TEXT="${SOFT_EDIT_IMPROVE_APPLY_TEXT:-1}"
setsid env PYTHONUNBUFFERED=1 LOG_DIR="$LOG_DIR" OLLAMA_URL="$OLLAMA" \
  BULK_MODE=1 SUPERVISOR_INTERVAL="$SUPERVISOR_INTERVAL" \
  AUTO_ENQUEUE_LIMIT="$AUTO_ENQUEUE_LIMIT" STALE_JOB_MINUTES="${STALE_JOB_MINUTES:-45}" \
  ENTITY_PLACEHOLDERS="$ENTITY_PLACEHOLDERS" \
  QUALITY_VERIFIER="$QUALITY_VERIFIER" \
  BACKTRANSLATE_EVERY_N="$BACKTRANSLATE_EVERY_N" \
  NOVEL_VOICE_REWRITE="$NOVEL_VOICE_REWRITE" \
  NOVEL_TRANSLATE_MODE="${NOVEL_TRANSLATE_MODE:-}" \
  QUALITY_BLOCK_READING_VOICE="$QUALITY_BLOCK_READING_VOICE" \
  NOVEL_FAST_PROFILE="$NOVEL_FAST_PROFILE" \
  ${NOVEL_VOICE_REWRITE_MODE:+NOVEL_VOICE_REWRITE_MODE="$NOVEL_VOICE_REWRITE_MODE"} \
  ${NOVEL_EN_BLOCK_RECOVER:+NOVEL_EN_BLOCK_RECOVER="$NOVEL_EN_BLOCK_RECOVER"} \
  ${NOVEL_SPINE_PROFILE:+NOVEL_SPINE_PROFILE="$NOVEL_SPINE_PROFILE"} \
  ${NOVEL_SKIP_POLISH:+NOVEL_SKIP_POLISH="$NOVEL_SKIP_POLISH"} \
  ${NOVEL_SKIP_FINAL_QA:+NOVEL_SKIP_FINAL_QA="$NOVEL_SKIP_FINAL_QA"} \
  ${NOVEL_SKIP_LLM_QA:+NOVEL_SKIP_LLM_QA="$NOVEL_SKIP_LLM_QA"} \
  ${NOVEL_SKIP_TAR:+NOVEL_SKIP_TAR="$NOVEL_SKIP_TAR"} \
  ${NOVEL_TAR_MAX_ITER:+NOVEL_TAR_MAX_ITER="$NOVEL_TAR_MAX_ITER"} \
  ${NOVEL_RESOLVER_RISKS:+NOVEL_RESOLVER_RISKS="$NOVEL_RESOLVER_RISKS"} \
  ${QUALITY_BLOCK_RELATION_REGISTER:+QUALITY_BLOCK_RELATION_REGISTER="$QUALITY_BLOCK_RELATION_REGISTER"} \
  ${NOVEL_RELATION_FORBIDDEN_MOP:+NOVEL_RELATION_FORBIDDEN_MOP="$NOVEL_RELATION_FORBIDDEN_MOP"} \
  ${NUM_CTX:+NUM_CTX="$NUM_CTX"} \
  SOFT_EDIT_IMPROVE="$SOFT_EDIT_IMPROVE" \
  SOFT_EDIT_IMPROVE_EVERY_N="$SOFT_EDIT_IMPROVE_EVERY_N" \
  SOFT_EDIT_IMPROVE_WINDOW="$SOFT_EDIT_IMPROVE_WINDOW" \
  SOFT_EDIT_IMPROVE_MIN_COUNT="$SOFT_EDIT_IMPROVE_MIN_COUNT" \
  SOFT_EDIT_IMPROVE_APPEND_SURFACES="$SOFT_EDIT_IMPROVE_APPEND_SURFACES" \
  SOFT_EDIT_IMPROVE_APPLY_TEXT="$SOFT_EDIT_IMPROVE_APPLY_TEXT" \
  "$PYTHON" -u scripts/story_pipeline/regressor_auto_supervisor.py \
  >> "$LOG_DIR/supervisor.log" 2>&1 < /dev/null &
SUP_PID=$!
echo "[BULK] supervisor pid=$SUP_PID (SOFT_EDIT_IMPROVE=$SOFT_EDIT_IMPROVE ENTITY_PLACEHOLDERS=$ENTITY_PLACEHOLDERS QUALITY_VERIFIER=$QUALITY_VERIFIER)"

# Restart watch in monitor-only mode (no verify repair)
pkill -f "run_regressor_watch.sh" 2>/dev/null || true
sleep 1
setsid env FROM_CHAPTER="$BULK_FROM" TO_CHAPTER="$BULK_TO" \
  WATCH_INTERVAL_SECONDS="${WATCH_INTERVAL_SECONDS:-180}" \
  LOG_DIR="$LOG_DIR" BULK_MODE=1 VERIFY_REPAIR=0 \
  bash scripts/run_regressor_watch.sh >> "$LOG_DIR/watch.log" 2>&1 < /dev/null &
echo "[BULK] watch pid=$! (VERIFY_REPAIR=0)"
echo "[BULK] polished so far: $("$PYTHON" -c "
from story_db.story_pipeline_db.db import connect
with connect() as c:
    r=c.execute('SELECT count(*) FILTER (WHERE is_polished)::int p, count(*) FILTER (WHERE quality_status=\\'passed\\')::int ok FROM chapters WHERE story_id=%s::uuid', ('$STORY_ID',)).fetchone()
    print(f\"{r['ok']} passed / {r['p']} polished\")
")"
echo "[BULK] tail -f $LOG_DIR/polish-worker.log $LOG_DIR/supervisor.log"
echo "[BULK] status: $PYTHON scripts/story_pipeline/regressor_quality_pilot.py status --from-chapter 1 --to-chapter 30"
