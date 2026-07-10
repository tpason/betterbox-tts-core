# Regressor pilot — command line

Story: **A Regressor's Tale of Cultivation**  
`story_id`: `1a1af87a-e85e-476f-87b7-1aeac2dadb1d`

Luôn chạy từ repo root:

```bash
cd /home/yuki/Desktop/python/BetterBox-TTS
export PYTHONPATH="$PWD:${PYTHONPATH:-}"
PY=viterbox/venv/bin/python
LOG_DIR=/tmp/betterbox-regressor
```

---

## Kiểm tra nhanh

```bash
# Tiến độ pilot + stage hiện tại (đọc quality_pilot_from/to trong DB)
$PY scripts/story_pipeline/regressor_quality_pilot.py status

# Chất lượng: blocking, pending, ctx
$PY scripts/story_pipeline/regressor_quality_pilot.py verify --from-chapter 1 --to-chapter 2

# Thêm chapter tham chiếu (đã pass trước đó)
$PY scripts/story_pipeline/regressor_quality_pilot.py verify \
  --from-chapter 1 --to-chapter 2 --also-chapters 13 15

# Infra trước khi báo ready: char-map, process, term gate, pytest
$PY scripts/story_pipeline/regressor_quality_pilot.py preflight

# Chỉ infra, không chạy pytest
$PY scripts/story_pipeline/regressor_quality_pilot.py preflight --skip-tests

# Job treo / log không cập nhật (đổi from/to theo stage)
$PY scripts/story_pipeline/pipeline_watchdog.py \
  --story-id 1a1af87a-e85e-476f-87b7-1aeac2dadb1d \
  --from-chapter 7 --to-chapter 8 \
  --worker-log "$LOG_DIR/polish-worker.log"

# Process
pgrep -af "polish_worker|regressor_auto_supervisor|regressor_auto_verify"

# Log
tail -f "$LOG_DIR/polish-worker.log"
tail -f "$LOG_DIR/supervisor.log"
tail -f "$LOG_DIR/verify.log"
```

---

## Start / restart worker (lệnh thường dùng)

```bash
# Sau khi sửa code — GIỮ chapter đã polish.
# Tự lấy pilot range từ DB metadata (quality_pilot_from/to).
SKIP_PREPARE=1 bash scripts/start_regressor_phase1_worker.sh
```

Script này start:

- `polish_worker` (1 worker, quality-gate block, novel 7-pass)
- `regressor_auto_verify.py --watch --no-repair` (khi `START_VERIFY=1`)
- `regressor_auto_supervisor.py` (pilot: verify → repair; **bulk: skip auto-repair** khi worker active)
- preflight post-start

**Pilot:** supervisor có thể repair/retranslate chapter fail trong window nhỏ.  
**Bulk:** dùng `run_regressor_bulk_auto.sh` — không repair tự động (xem mục Bulk bên dưới).

```bash
# Lần đầu stage hoặc reset có chủ đích (repair context + reset chapter trong range)
bash scripts/start_regressor_phase1_worker.sh

# Ép range cụ thể (override DB)
SKIP_PREPARE=1 PILOT_FROM=7 PILOT_TO=8 bash scripts/start_regressor_phase1_worker.sh
```

**Quy tắc:** restart hàng ngày dùng `SKIP_PREPARE=1`. Chỉ bỏ khi muốn `prepare` reset stage.

---

## Bulk polish (ch11–835 production)

Khi `quality_pilot_status=bulk` trong DB metadata — **không** dùng pilot repair loop.

```bash
# Start / restart sau shutdown (giữ chapter đã polish)
BULK_FROM=11 BULK_TO=835 AUTO_ENQUEUE_LIMIT=50 SKIP_METADATA=1 \
  bash scripts/run_regressor_bulk_auto.sh
```

Env bắt buộc (bulk script tự set):

```bash
BULK_MODE=1
VERIFY_REPAIR=0              # watch/verify chỉ monitor
POLISH_AUTO_QUALITY_REPAIR=0 # worker không auto-retranslate khi gate fail
```

**Cấm trong bulk** (trừ khi user ép `FORCE_QUALITY_REPAIR=1` / `VERIFY_FORCE_REPAIR=1`):

- `regressor_quality_pilot.py improve --repair`
- `regressor_quality_pilot.py verify --apply`
- `prepare` reset range
- Restart bằng `start_regressor_phase1_worker.sh` **không** có bulk env

Theo dõi:

```bash
tail -f "$LOG_DIR/polish-worker.log" "$LOG_DIR/supervisor.log" "$LOG_DIR/watch.log"
$PY scripts/story_pipeline/regressor_quality_pilot.py status --from-chapter 1 --to-chapter 30
```

Chi tiết: `.agent/INVESTIGATE_BULK_WIPE_LOOPS.md`

---

## Stage pass → mở rộng

```bash
# Khi stage hiện tại qa=passed hết (vd 5-6 → 7-8)
$PY scripts/story_pipeline/regressor_quality_pilot.py next-stage

# Enqueue + worker với range mới
SKIP_PREPARE=1 bash scripts/start_regressor_phase1_worker.sh
```

Supervisor thường tự `next-stage` khi `passed N/N` và `running=0`. Nếu worker `[IDLE]` lâu, chạy tay 2 lệnh trên.

---

## Stop

```bash
pkill -f "polish_worker.py.*1a1af87a-e85e-476f-87b7-1aeac2dadb1d"
pkill -f regressor_auto_supervisor.py
pkill -f "regressor_auto_verify.py.*watch"
```

---

## Khi worker `[IDLE]` (không có job)

Nguyên nhân thường gặp:

1. Stage đã pass nhưng chưa `next-stage` / chưa enqueue chapter mới
2. Job kẹt `running` trong DB (restart worker giữa chừng)
3. Worker enqueue sai range (đã fix: start script đọc range từ DB)

```bash
# Reset job running ảo (worker không xử lý)
$PY -c "
from story_db.story_pipeline_db import repository as repo
print('stale_reset', repo.reset_stale_running_jobs('polish_chapter', stale_after_minutes=5))
"

# Xem chapter + job trong range
$PY -c "
from story_db.story_pipeline_db.db import connect
STORY='1a1af87a-e85e-476f-87b7-1aeac2dadb1d'
lo, hi = 7, 8  # đổi theo stage
with connect() as c:
    for r in c.execute('''
      SELECT c.chapter_number, c.is_polished, c.quality_status, j.status AS job_status
      FROM chapters c
      LEFT JOIN story_jobs j ON j.chapter_id=c.id AND j.job_type=''polish_chapter''
      WHERE c.story_id=%s::uuid AND c.chapter_number BETWEEN %s AND %s
      ORDER BY c.chapter_number
    ''', (STORY, lo, hi)):
        print(dict(r))
"

$PY scripts/story_pipeline/regressor_quality_pilot.py next-stage   # nếu stage cũ đã pass
SKIP_PREPARE=1 bash scripts/start_regressor_phase1_worker.sh
```

---

## Repair / learn (chất lượng) — **pilot only**

Không chạy repair/retranslate tự động khi đang **bulk** (`quality_pilot_status=bulk`). Xem mục Bulk polish.

```bash
# Phân tích issue glossary/char-map
$PY scripts/story_pipeline/regressor_quality_pilot.py analyze

# Sửa context + có thể repair enqueue
$PY scripts/story_pipeline/regressor_quality_pilot.py improve --repair

# Verify + enqueue lại chapter fail (không start worker)
$PY scripts/story_pipeline/regressor_quality_pilot.py verify \
  --from-chapter 7 --to-chapter 8 --apply --no-worker
```

---

## Ollama

```bash
curl -sf http://127.0.0.1:11434/api/tags && echo "Ollama OK"

# Host default
export OLLAMA_URL=http://127.0.0.1:11434
```

---

## Quy trình gợi ý

| Bước | Lệnh |
|------|------|
| Xem tiến độ | `regressor_quality_pilot.py status` |
| Sửa code xong | `SKIP_PREPARE=1 bash scripts/start_regressor_phase1_worker.sh` |
| Theo dõi | `tail -f $LOG_DIR/polish-worker.log` |
| Stage pass | `next-stage` → restart worker |
| Trước báo done | `preflight` + `verify` |
| Worker IDLE | `watchdog` → `reset_stale` → `next-stage` → restart |

---

## Tham chiếu

| File | Vai trò |
|------|---------|
| `scripts/start_regressor_phase1_worker.sh` | Start worker + supervisor (pilot) |
| `scripts/run_regressor_bulk_auto.sh` | Bulk ch11–835 + supervisor + watch |
| `scripts/run_regressor_watch.sh` | Monitor-only (verify `--no-repair`) |
| `scripts/story_pipeline/regressor_quality_pilot.py` | status, prepare, verify, next-stage |
| `scripts/story_pipeline/regressor_auto_supervisor.py` | Vòng kín tự động |
| `scripts/story_pipeline/pipeline_watchdog.py` | Phát hiện job/log treo |
| `STORY_PIPELINE_RUNBOOK.md` | Runbook pipeline tổng |

Logs mặc định: `/tmp/betterbox-regressor/`
