# Regressor — follow & run (CLI playbook)

Cheat sheet để session sau chỉ cần copy-paste.

| | |
|---|---|
| **Story** | A Regressor’s Tale of Cultivation |
| **story_id** | `1a1af87a-e85e-476f-87b7-1aeac2dadb1d` |
| **Genre** | `korean_cultivation` |
| **Mode hiện tại** | **bulk** polish ch11→862 (monitor-only verify) |
| **Logs** | `/tmp/betterbox-regressor/` |
| **Quality stack (agents)** | **`STORY_PIPELINE_QUALITY_CONTEXT.md`** — env, modules, log markers, policy locks |
| **Live status** | `.agent/STATUS.md` · skill `betterbox-regressor` |

Luôn chạy từ repo root:

```bash
cd /home/yuki/Desktop/python/BetterBox-TTS
export PYTHONPATH="$PWD:${PYTHONPATH:-}"
export STORY_DATABASE_URL="${STORY_DATABASE_URL:-postgresql://betterbox:betterbox@127.0.0.1:54329/betterbox_story}"
PY=viterbox/venv/bin/python
LOG_DIR=/tmp/betterbox-regressor
```

---

## 0. Trước khi start (1 phút)

```bash
# DB
cd story_db && docker compose up -d && cd ..

# Ollama
curl -sf http://127.0.0.1:11434/api/tags && echo "Ollama OK" \
  || (OLLAMA_KEEP_ALIVE=24h ollama serve &)

# Tiến độ
$PY scripts/story_pipeline/regressor_quality_pilot.py status

# Process còn sót?
pgrep -af "polish_worker|regressor_auto_supervisor|regressor_auto_verify|run_regressor_watch" || echo "clean"
```

Đọc `.agent/STATUS.md` nếu session trước để lại note pause.

---

## 1. Resume bulk (lệnh chính — dùng hàng ngày)

Giữ chapter đã polish. **Không** chạy `prepare` / repair.

```bash
SKIP_METADATA=1 BULK_FROM=30 BULK_TO=862 AUTO_ENQUEUE_LIMIT=20 \
  bash scripts/run_regressor_bulk_auto.sh
```

Script này start:

- `polish_worker` (FIFO, `POLISH_AUTO_QUALITY_REPAIR=0`)
- `regressor_auto_supervisor` + **SOFT_EDIT_IMPROVE=1** (mop soft-voice mỗi ~10 chương)
- `run_regressor_watch` + verify **`--no-repair`**

Theo dõi:

```bash
tail -f "$LOG_DIR/polish-worker.log" "$LOG_DIR/supervisor.log" "$LOG_DIR/watch.log"
```

Env do bulk script tự set (đừng tắt) — **MLVP v1 generator-first**:

```text
BULK_MODE=1
VERIFY_REPAIR=0
POLISH_AUTO_QUALITY_REPAIR=0
SOFT_EDIT_IMPROVE=1
ENTITY_PLACEHOLDERS=1
QUALITY_VERIFIER=warn
BACKTRANSLATE_EVERY_N=0
NOVEL_VOICE_REWRITE=1
NOVEL_TRANSLATE_MODE=voice_draft
QUALITY_BLOCK_READING_VOICE=1
NOVEL_EN_BLOCK_RECOVER=1
NOVEL_SPINE_PROFILE=1
NOVEL_SKIP_POLISH=1
NOVEL_SKIP_FINAL_QA=1
NOVEL_SKIP_LLM_QA=1
NOVEL_TAR_MAX_ITER=1
NOVEL_RESOLVER_RISKS=high
```

Prove voice recipe (ch1–5 CLEAN + DocLN ch1–10) trước khi mở bulk rộng.

Chi tiết thuật toán + trace: **`STORY_PIPELINE_QUALITY_CONTEXT.md`**.

---

## 2. Stop sạch (pause session)

```bash
pkill -f "polish_worker.py.*1a1af87a-e85e-476f-87b7-1aeac2dadb1d" || true
pkill -f regressor_auto_supervisor.py || true
pkill -f "regressor_auto_verify.py.*watch" || true
pkill -f "run_regressor_watch.sh" || true
sleep 2
rm -f /tmp/betterbox-regressor/supervisor.lock 2>/dev/null || true

# Reset job đang `running` → `pending` (tránh treo giữa ch)
$PY -c "
from story_db.story_pipeline_db import repository as repo
print('stale_reset', repo.reset_stale_running_jobs('polish_chapter', stale_after_minutes=0))
"

# Giữ: ollama serve + Docker (DB/reader)
$PY scripts/story_pipeline/regressor_quality_pilot.py status
```

Cập nhật ngắn `.agent/STATUS.md` (progress + next action) rồi đóng session.

---

## 3. Quality ratchet (generic — mọi truyện)

Không cần bản dịch tham chiếu. Ý tưởng:

```text
lần đầu (ch N) có thể mediocre
  → đo lỗi → ghi catchup/surfaces
  → mop ch N
  → catchup mop ch 1..N-1   # quay lại làm tốt chapter cũ
  → ch N+1 kế thừa → tốt hơn dần
```

DocLN (nếu có) chỉ là **plugin tùy chọn**, không phải điều kiện.

```bash
# Sau khi có polished — bất kỳ story_id
bash scripts/run_quality_ratchet.sh <story_id> 5          # ratchet ch5 + catchup 1..4
bash scripts/run_quality_ratchet.sh <story_id> 1 5        # batch 1..5, catchup cuối

# Regressor + DocLN (optional)
DOCLN=1 bash scripts/run_quality_ratchet.sh 1a1af87a-e85e-476f-87b7-1aeac2dadb1d 1 2
```

Voice pilot gọi ratchet sau mỗi PASS (`QUALITY_RATCHET=1` default).  
Bật DocLN thêm: `DOCLN_CURRICULUM=1`.

Log: `/tmp/betterbox-regressor/quality_ratchet.jsonl`

---

## 3b. Cải chất lượng (soft-edit / soft-voice thủ công)

Bulk **không** auto-retranslate. Improve bằng mop deterministic + glossary.

### Soft-voice / soft-edit (calques kiểu `một cách…`)

```bash
# Chỉ đề xuất
FROM_CHAPTER=20 TO_CHAPTER=50 bash scripts/run_regressor_soft_edit_improve.sh

# Append pack + apply vào DB
FROM_CHAPTER=20 TO_CHAPTER=50 MIN_COUNT=1 APPEND=1 APPLY=1 \
  bash scripts/run_regressor_soft_edit_improve.sh
```

### Xưng hô mày/tao (overuse)

Policy: bạn/hyung/mentor–học trò → `cậu/anh/em/tôi/ta`; `mày/tao` chỉ khi sỉ vả/côn đồ thật.

GalTransl-style **relation matrix** (seed): `story_data/seed_glossaries/relation_pronoun_matrix.json`  
— cặp hyung/mentor/office có `forbidden_you`; mop cũng bắt chương có cả hai tên + rough pronoun (dưới ngưỡng mật độ).

### Quality stack (Phases A–E)

| Env | Default (bulk script) | Role |
|-----|----------------------|------|
| `ENTITY_PLACEHOLDERS` | `1` | NovelTrans lock `__ENT_<id>__` around LLM; retry w/o on fail |
| `QUALITY_VERIFIER` | `warn` | Post-pass verifier (placeholders block; register/soft warn) |
| `BACKTRANSLATE_EVERY_N` | `0` | Sample VI→EN entity presence (set `25` to enable) |

```bash
# Series dictionary coverage
viterbox/venv/bin/python scripts/story_pipeline/audit_series_dictionary.py \
  --genre korean_cultivation --story-id 1a1af87a-e85e-476f-87b7-1aeac2dadb1d

# Optional sample back-translate QA
BACKTRANSLATE_EVERY_N=25 viterbox/venv/bin/python \
  scripts/story_pipeline/sample_backtranslate_qa.py --from-chapter 1 --to-chapter 50

# Monitor chất lượng cửa sổ đã polish (gợi ý mop khi cần)
PYTHONPATH=. viterbox/venv/bin/python scripts/story_pipeline/monitor_regressor_quality.py \
  --from-chapter 30 --to-chapter 80 --since-hours 24

# Scan mật độ (+ relation hits)
viterbox/venv/bin/python scripts/story_pipeline/mop_rough_pronouns.py \
  --from-chapter 1 --to-chapter 50

# Sửa artifact + LLM mop chương quá nhiều mày/tao (kể cả relation hits)
APPLY=1 LLM=1 viterbox/venv/bin/python scripts/story_pipeline/mop_rough_pronouns.py \
  --from-chapter 1 --to-chapter 50
```

Disable placeholders for debug: `ENTITY_PLACEHOLDERS=0 bash scripts/run_regressor_bulk_auto.sh`

Supervisor bulk đã chạy improve định kỳ; lệnh mop dùng khi muốn mop tay cửa sổ vừa polish.

### Term / glossary (Hán Việt khóa tên)

```bash
# QA scan deterministic (chỉnh from/to)
$PY scripts/story_pipeline/check_translation_quality.py \
  --story-id 1a1af87a-e85e-476f-87b7-1aeac2dadb1d \
  --from-chapter 25 --to-chapter 40

# Sửa surface đã biết trong seed glossary (file)
#   story_data/seed_glossaries/korean_cultivation.json
#   story_data/seed_glossaries/soft_voice_surfaces.json
```

**Policy khóa:**

- Tên công pháp / tông môn / cảnh giới → **Hán Việt phát âm**, không dịch nghĩa  
  (vd: Đoạn Sơn, Việt Tu Cùng Võ Lục, Điều Tu Việt Võ Lục, Tam Hoa, Ảnh Vệ, Sơn Điểu, Kim Đan)
- **Không** blanket-replace bare `đỉnh phong` / `Năng lượng` / `Kỹ năng`
- Dialog `hắn` thường OK cho genre này — đừng mass-fix

### Char map tụt hậu

Nếu `char_map_to_ch` lệch xa `max(polished)` (>~10), để worker tự extract hoặc chạy extract theo script pipeline (không sửa JSON char map tay trừ khi debug).

### Audio

**Chưa** enqueue TTS cho đến khi cửa sổ polish + soft mop ổn.

---

## 4. Cấm trong bulk (trừ khi bạn **cố ý** ép)

Đã từng wipe polished text (xem `.agent/INVESTIGATE_BULK_WIPE_LOOPS.md`).

```bash
# ❌ Không chạy khi bulk đang chạy
$PY scripts/story_pipeline/regressor_quality_pilot.py improve --repair
$PY scripts/story_pipeline/regressor_quality_pilot.py verify --apply ...
bash scripts/start_regressor_phase1_worker.sh   # thiếu BULK_* env

# Chỉ khi user chủ động:
# FORCE_QUALITY_REPAIR=1 / VERIFY_FORCE_REPAIR=1
```

---

## 5. Troubleshooting nhanh

| Triệu chứng | Lệnh |
|---|---|
| Worker IDLE, còn chapter chưa polish | `status` → check job pending; restart bulk `SKIP_METADATA=1` |
| Job kẹt `running` | `reset_stale_running_jobs` (mục Stop) rồi resume bulk |
| Ollama down | `curl …/api/tags` → `ollama serve` |
| Log không lên | `tail -f $LOG_DIR/polish-worker.log` + `pgrep -af polish_worker` |
| Hole chapter (ví dụ ch30 raw có, polished không) | Để worker claim — novel pipeline tự translate→polish từ raw EN |

```bash
# Xem hole quanh max polished
$PY -c "
from story_db.story_pipeline_db.db import connect
SID='1a1af87a-e85e-476f-87b7-1aeac2dadb1d'
with connect() as c:
    r=c.execute('''
      SELECT max(chapter_number) FILTER (WHERE is_polished) max_pol,
             count(*) FILTER (WHERE is_polished) n_pol
      FROM chapters WHERE story_id=%s::uuid
    ''', (SID,)).fetchone()
    print(dict(r))
    holes=c.execute('''
      SELECT chapter_number, is_translated, is_polished,
             length(coalesce(raw_text_content,'')) raw_len
      FROM chapters
      WHERE story_id=%s::uuid
        AND chapter_number <= (SELECT max(chapter_number) FROM chapters
                               WHERE story_id=%s::uuid AND is_polished)
        AND NOT is_polished
      ORDER BY 1
    ''', (SID,SID,SID)).fetchall()
    print('holes', [dict(x) for x in holes])
"
```

---

## 6. Pilot staged (chỉ khi **chưa** bulk / window nhỏ)

Chỉ dùng cho ch1–2, 3–4, … khi cố ý quay lại pilot. Production hiện tại = bulk.

```bash
$PY scripts/story_pipeline/regressor_quality_pilot.py status
$PY scripts/story_pipeline/regressor_quality_pilot.py verify --from-chapter 1 --to-chapter 2
SKIP_PREPARE=1 bash scripts/start_regressor_phase1_worker.sh   # pilot restart
$PY scripts/story_pipeline/regressor_quality_pilot.py next-stage  # khi pass 100%
```

---

## 7. Cheat sheet 30 giây

```bash
# Resume
SKIP_METADATA=1 BULK_FROM=11 BULK_TO=862 AUTO_ENQUEUE_LIMIT=50 \
  bash scripts/run_regressor_bulk_auto.sh

# Watch
tail -f /tmp/betterbox-regressor/polish-worker.log

# Status
viterbox/venv/bin/python scripts/story_pipeline/regressor_quality_pilot.py status

# Soft mop tay
FROM_CHAPTER=30 TO_CHAPTER=50 MIN_COUNT=1 APPEND=1 APPLY=1 \
  bash scripts/run_regressor_soft_edit_improve.sh

# Stop
pkill -f "polish_worker.py.*1a1af87a-e85e-476f-87b7-1aeac2dadb1d"
pkill -f regressor_auto_supervisor.py
pkill -f "regressor_auto_verify.py.*watch"
pkill -f "run_regressor_watch.sh"
```

---

## Tham chiếu script

| File | Vai trò |
|------|---------|
| `scripts/run_regressor_bulk_auto.sh` | **Default** — bulk + supervisor + watch |
| `scripts/run_regressor_soft_edit_improve.sh` | Soft-voice scan / append / apply |
| `scripts/run_regressor_watch.sh` | Monitor-only |
| `scripts/start_regressor_phase1_worker.sh` | Pilot start (hoặc dưới bulk env) |
| `scripts/story_pipeline/regressor_quality_pilot.py` | status / verify / next-stage / analyze |
| `scripts/story_pipeline/regressor_auto_supervisor.py` | term-fix + soft-edit loop |
| `story_data/seed_glossaries/korean_cultivation.json` | Term lock |
| `story_data/seed_glossaries/soft_voice_surfaces.json` | Soft-voice pack |
| `story_data/seed_glossaries/relation_pronoun_matrix.json` | GalTransl relation + GPT-dict notes |
| `scripts/story_pipeline/relation_pronoun_matrix.py` | Load / presence-filter / mop helpers |
| `scripts/story_pipeline/entity_placeholders.py` | NovelTrans entity lock |
| `scripts/story_pipeline/chapter_quality_verifier.py` | Post-pass verifier |
| `scripts/story_pipeline/audit_series_dictionary.py` | Series pack coverage |
| `scripts/story_pipeline/sample_backtranslate_qa.py` | Sample back-translate QA |
| `scripts/story_pipeline/monitor_regressor_quality.py` | Scan polished window → mop suggestions |
| `scripts/story_pipeline/mop_rough_pronouns.py` | Rough pronoun mop |
