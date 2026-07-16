#!/usr/bin/env bash
# Bulk soft-voice mop via SQL — VERIFY then APPLY.
#
# Default: calques preset. Always prints verify report before apply unless SKIP_VERIFY=1.
#
#   bash scripts/run_regressor_soft_voice_sql.sh
#   DRY=1 bash scripts/run_regressor_soft_voice_sql.sh          # verify only
#   PRESET=pack FROM_CH=1 TO_CH=80 bash scripts/run_regressor_soft_voice_sql.sh
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
PRESET="${PRESET:-calques}"
FROM_CH="${FROM_CH:-1}"
TO_CH="${TO_CH:-9999}"
STORY_ID="${STORY_ID:-1a1af87a-e85e-476f-87b7-1aeac2dadb1d}"
OUT_DIR="${OUT_DIR:-/tmp/betterbox-regressor}"
mkdir -p "$OUT_DIR"
VERIFY_SQL="$OUT_DIR/soft_voice_verify_${PRESET}.sql"
APPLY_SQL="$OUT_DIR/soft_voice_apply_${PRESET}.sql"
PSQL=(psql -h "${PGHOST:-127.0.0.1}" -p "${PGPORT:-54329}" -U "${PGUSER:-betterbox}" -d "${PGDATABASE:-betterbox_story}" -v ON_ERROR_STOP=1)
export PGPASSWORD="${PGPASSWORD:-betterbox}"

echo "[1/3] Generate VERIFY SQL (preset=$PRESET ch${FROM_CH}-${TO_CH})"
PYTHONPATH=. viterbox/venv/bin/python scripts/story_pipeline/generate_soft_voice_sql.py \
  --preset "$PRESET" \
  --story-id "$STORY_ID" \
  --from-chapter "$FROM_CH" \
  --to-chapter "$TO_CH" \
  --verify-only \
  > "$VERIFY_SQL"

echo "[2/3] Run VERIFY (ROLLBACK) → $OUT_DIR/soft_voice_verify_${PRESET}.out"
"${PSQL[@]}" -f "$VERIFY_SQL" | tee "$OUT_DIR/soft_voice_verify_${PRESET}.out" | \
  rg -n 'from_term|chapter_hits|sample|^[0-9]+ \|' | head -80 || true

# Fail closed if verify output shows unknown danger: global Thượng Giới→Cực Cảnh in apply pairs
if rg -q "Thượng Giới.*Cực Cảnh|from_term.*Thượng Giới" "$VERIFY_SQL" 2>/dev/null; then
  if rg -n "Thượng\\\\s\\+Giới|Thượng Giới" "$VERIFY_SQL" | rg -q 'Cực Cảnh'; then
    echo "[ABORT] Refuse Thượng Giới→Cực Cảnh in SQL preset" >&2
    exit 2
  fi
fi

HITS=$(rg -N '^\s+[0-9]+\s+\|' "$OUT_DIR/soft_voice_verify_${PRESET}.out" | rg 'from_term|to_term' -v | awk '$1>0{c+=$1} END{print c+0}' || echo 0)
# Simpler: sum chapter_hits column lines that look like "  N |" after from_term rows — use python parse
HIT_CHS=$(PYTHONPATH=. viterbox/venv/bin/python - <<PY
import re
text=open("$OUT_DIR/soft_voice_verify_${PRESET}.out",encoding="utf-8",errors="replace").read()
# rows like:  năng lượng kiếm | kiếm khí | 3 | 10,11,12
total=0
chs=set()
for m in re.finditer(r"\|\s*(\d+)\s*\|\s*([0-9,]*)\s*$", text, re.M):
    n=int(m.group(1))
    if n==0 and not m.group(2).strip():
        continue
    # skip sample-only noise: chapter_number | sample  -> first col is chapter id typically 1-3 digits with long sample
    pass
# Better parse aligned: from_term | to_term | chapter_hits | chapters
for line in text.splitlines():
    if "|" not in line or "from_term" in line or "to_term" in line or "chapter_hits" in line:
        continue
    parts=[p.strip() for p in line.split("|")]
    if len(parts)>=3 and parts[0] and parts[1] and parts[2].isdigit():
        total += int(parts[2])
        if len(parts)>3 and parts[3]:
            for c in parts[3].split(","):
                c=c.strip()
                if c.isdigit():
                    chs.add(int(c))
print(f"{total} {len(chs)} {','.join(str(c) for c in sorted(chs)[:40])}")
PY
)
echo "[VERIFY] term_hit_rows≈ $(echo $HIT_CHS | awk '{print $1}') unique_chapters≈ $(echo $HIT_CHS | awk '{print $2}') sample_chs=$(echo $HIT_CHS | awk '{print $3}')"

if [[ "${DRY:-0}" == "1" ]]; then
  echo "[SQL] DRY=1 — stop after verify. Review: $OUT_DIR/soft_voice_verify_${PRESET}.out"
  exit 0
fi

echo "[3/3] Generate + APPLY UPDATE"
PYTHONPATH=. viterbox/venv/bin/python scripts/story_pipeline/generate_soft_voice_sql.py \
  --preset "$PRESET" \
  --story-id "$STORY_ID" \
  --from-chapter "$FROM_CH" \
  --to-chapter "$TO_CH" \
  > "$APPLY_SQL"
# also refresh repo copy for calques
if [[ "$PRESET" == "calques" ]]; then
  cp "$APPLY_SQL" scripts/story_pipeline/sql/regressor_soft_voice_calques.sql
fi

"${PSQL[@]}" -f "$APPLY_SQL" | tee "$OUT_DIR/soft_voice_apply_${PRESET}.out"
echo "[DONE] apply log: $OUT_DIR/soft_voice_apply_${PRESET}.out"
