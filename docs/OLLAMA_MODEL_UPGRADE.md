# OLLAMA Model Upgrade — Phase 1 Audit

> Read-only audit của bề mặt chọn model trong pipeline translate/polish.
> Nguồn chân lý: source hiện tại (commit `acd8539`). Không sửa code trong phase này.
> Đi kèm brief: `.agent/BRIEF_MODEL_UPGRADE_v4.md`.

## 0. TL;DR

- Model mặc định `qwen3:14b` bị **lặp ở ~6 lớp** (argparse ×~30, `PipelineConfig.model`, `DEFAULT_MODEL`, adapter fallback, `quality_audit` defaults, env fallback) — **không có single source**.
- Pipeline **novel 7-pass + split-model CHỈ chạy cho raw English, non-repolish**. `vi-polish` và `zh/ko` đi đường **legacy**.
- Đã có per-stage `num_ctx`/timeout trong `PipelineConfig`; `with_think()` xử lý model-specific. **Thiếu**: resolver tập trung, log model/config effective, benchmark model-vs-model + baseline cho nhánh legacy vi-polish.
- **Config drift**: `keep_alive` 10m (PipelineConfig) vs 30m (worker); `judge_model` default `""` (worker) vs `qwen3:14b` (quality_audit).
- Models cài thật: `qwen3:14b`, `qwen3.5:9b`. `translategemma:12b` referenced nhưng chưa pull. GPU 16GB.

---

## 1. Bề mặt chọn model theo ROLE

Cột *Path*: **P** = production (polish_worker + DB queue + quality_audit_worker); **S** = script lẻ/debug/backfill.

| Role | Arg | Env | Default | Nguồn (file:line) | Path |
|---|---|---|---|---|---|
| Translate (legacy, non-vi) | `--translate-model` | `POLISH_TRANSLATE_MODEL` | `qwen3:14b` | polish_worker.py:2598 | P |
| Translate (novel, en) | — | — | ← `translate_model`\|polish\|qwen3:14b | novel_translation_adapter.py:60-68 | P (en) |
| Polish VI (legacy vi/repolish) | `--vi-model` | `POLISH_VI_MODEL` | `qwen3:14b` | polish_worker.py:2597 / dispatch 2015 | P |
| Polish (novel, en) | — | — | ← `vi_model`\|qwen3:14b | novel_translation_adapter.py:60,69 | P (en) |
| QA judge | `--judge-model` | `QUALITY_JUDGE_MODEL` | `""` (worker) / `qwen3:14b` (quality_audit) | polish_worker.py:2678; chapter_save_guard.py:156; quality_audit.py:144 | P |
| Editor pass | `--editor-model` | `QUALITY_EDITOR_MODEL` | `""` → fallback judge | quality_audit.py:269; `_apply_editor_pass_after_gate` | P |
| Recap | — | (dùng judge/translate) | `judge_model`\|`translate_model`\|qwen3:14b | polish_worker.py:797 | P |
| Char map build | `--char-map-model` | `CHAR_MAP_MODEL` | `""` → `vi_model` | polish_worker.py:2823 | P (định kỳ) |
| Story title/desc | `--story-model` | — | `""` → `translate_model` | polish_worker.py:2599 | P |
| Soft edit | `--model`/`--soft-edit-model` | `SOFT_EDIT_MODEL` → `POLISH_VI_MODEL` → qwen3:14b | — | quality_remediation.py:212; compare_docln_regressor_style.py:401; beat_docln_gate.py:208 | P/S |
| Soft edit (Gemini) | — | `SOFT_EDIT_GEMINI_MODEL` | — | quality_remediation.py; compare_docln | S (cloud opt-in) |
| Alias / crawlers / backfill | `--translate-model`/`--vi-model`/`--model`/`--alias-model` | — | `qwen3:14b` (hoặc `translategemma:12b` ở backfill_metadata_titles) | ~30 chỗ (crawl_*, auto_crawl_alternate_sources, backfill_*) | S |

**Adapter mapping (novel path)** — `build_pipeline_config` (novel_translation_adapter.py:60-69):
```
polish    = vi_model | translate_model | "qwen3:14b"
translate = translate_model | polish | "qwen3:14b"
PipelineConfig(model=polish, translate_model=translate, polish_model=polish)
```
⇒ novel: **translate←translate_model, polish←vi_model**. `uses_split_models` khi hai tag khác nhau (pipeline.py:137).

---

## 2. Cấu hình inference effective (per-stage)

`PipelineConfig` (novel_translation/pipeline.py:95-140) đã có per-stage:

| Stage | timeout (s) | num_ctx |
|---|---|---|
| resolver | 120 | 8192 |
| translator | 300 | 16384 |
| qa | 180 | 16384 |
| polisher | 300 | 16384 |
| final_qa | 300 | 16384 |

Knob khác:
- `num_ctx` (legacy worker): `--num-ctx` default **16384**; env `POLISH_NUM_CTX`, `OLLAMA_CONTEXT_LENGTH`; `resolve_num_ctx(default=16384)` (ollama_context.py:55).
- `keep_alive`: PipelineConfig **10m** vs worker `--keep-alive` **30m** → ⚠️ **DRIFT**.
- `think`: `with_think(payload, think)` set cờ `think` (ollama_context.py:19) — qwen3.5 nuốt `/no_think` nên phải set cờ; QA/resolver muốn reasoning → think=True, prose cuối → think=False.
- sampling (`temperature` v.v.): rải rác trong `translate_chapters_from_db.py` (0.1–0.25), `polish_worker.py` recap `temperature:0` — chưa tập trung.

**Lưu ý capture (cho Compatibility):** phải ghi *nguồn* mỗi giá trị (CLI/env/default), phân biệt config-value vs runtime-observed; prompt dùng **template version/hash** (không log instance chứa raw chapter); digest/quant chỉ ghi khi `/api/ps`/`/api/show` trả — else "unavailable".

---

## 3. Routing legacy vs novel (theo `raw_language`)

`resolve_translation_engine(args, raw_language)` (novel_translation_adapter.py:19-29):
```
engine = --translation-engine | POLISH_TRANSLATION_ENGINE | "auto"
auto → "novel" nếu raw_language == "en", else "legacy"
```

Dispatch trong `polish_worker.py` (≈1959):

| Điều kiện | Engine thực | Model | Flow |
|---|---|---|---|
| `engine==novel` **và** `raw_language=="en"` **và** không repolish | **novel** | translate_model / vi_model (split) | `run_novel_translation_for_job` (7-pass) → postfix polish (1961-2009) |
| `raw_language=="vi"` **hoặc** repolish | legacy | `job.model` \| `vi_model` | `polish_file` + gate + editor pass (2015+) |
| còn lại (non-en, non-vi raw: zh/ko…) | legacy | translate_model → vi_model | legacy translate + polish |

⇒ **Chỉ en-raw non-repolish chạm novel/split.** vi-polish (`truyenfull_today`, workload production chính) và zh/ko luôn **legacy**. Bật novel cho ngôn ngữ khác = **đổi hành vi**, không phải chỉ resolve model.

---

## 4. Benchmark hiện có (inventory)

| Script | Làm gì | Giới hạn | Git |
|---|---|---|---|
| `benchmark_translate_profiles.py` | So **pipeline profile** (spine/hybrid/full) qua `novel_translation.pipeline.translate_chapter()` (dòng 524), dry-run, `skip_memory_settlement=True`, không ghi DB | **Chỉ novel path**; so profile chứ chưa so **candidate model tag**; KHÔNG chạy legacy polish_worker | `??` untracked |
| `benchmark_sbp_quality.py` | Offline before/after snapshot scorer | Offline, không phải model-vs-model | `??` untracked |

**Hệ quả:** chưa có harness model-vs-model đóng băng; **chưa có đường baseline cho nhánh legacy vi-polish** (workload production thật). Hai file **có ở checkout chính, KHÔNG có trong worktree này** (worktree không mang file untracked).

---

## 5. Retry / timeout / resume

- Per-call: `--timeout`, `--retries`, `max_quality_retries` (default 2) (polish_worker.py:135-152).
- Char map: retry + cooldown, timeout nhân hệ số (polish_worker.py:284-509).
- Resource gate: `_check_resources` đọc `/api/ps` chờ VRAM (polish_worker.py:556-630).
- Queue: `story_jobs.status` pending/running/done/failed (CLAUDE.md schema); resume = **skip theo `is_polished`/status + memory settlement**.
- **KHÔNG có model-result cache** — chỉ job resume/skip. (⇒ Phase 9 = idempotency/resume invariants, không xây cache.)

---

## 6. Findings → đề xuất Phase 2

| # | Finding | Đề xuất |
|---|---|---|
| F1 | `qwen3:14b` default lặp ~6 lớp, không single source | Resolver tập trung + 1 nguồn default; profile override |
| F2 | Novel/split chỉ en-raw; vi/zh/ko legacy | Tách "chọn model cho legacy" (2a) khỏi "migrate engine" (2b) |
| F3 | Không log model/config/engine effective mỗi job | Thêm log bắt buộc (model+quant+digest nếu có, profile, engine, num_ctx, keep_alive) |
| F4 | `keep_alive` 10m vs 30m; `judge_model` ""/qwen3:14b tùy caller | Reconcile; Compatibility = capture effective per-role (không ép 1 tag) |
| F5 | Benchmark chỉ novel path, untracked, thiếu baseline legacy vi-polish | Mang + mở rộng runner + thêm entry point legacy polish-only (DB off) |
| F6 | Sampling params rải rác | Gom vào inference layer per-role (Phase 3) khi audit thấy cần |

---

## Phụ lục — lệnh verify đã chạy

```
ollama list                     # qwen3:14b, qwen3.5:9b
nvidia-smi                      # RTX 4070 Ti SUPER, 16376 MiB
grep add_argument.*model        # ~30 argparse defaults
grep os.environ.*MODEL|ENGINE   # env knobs
sed -n pipeline.py / polish_worker.py / novel_translation_adapter.py
```
