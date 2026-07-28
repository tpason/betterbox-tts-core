# Pipeline Gotchas

Durable lessons for BetterBox story pipeline (translate / polish / QA / workers).
Plain-text + keyword search — no vector DB. Agents search before fixing pipeline code.

```bash
viterbox/venv/bin/python scripts/story_pipeline/pipeline_gotchas.py search --query "pronoun"
```

Format for new entries (appended by `pipeline_gotchas.py record` or agents):

```
## [tags] Short title
Added: YYYY-MM-DD | Source: regressor_auto_verify | Hits: 3

Context: ...
Guidance: (one actionable rule per gotcha)
Evidence: ...
```

---

## [pipeline,db] DB-only text — do not write legacy txt files
Added: 2026-07-07 | Source: seed | Hits: 0

Context: Normal translate/polish runs.
Guidance: Source of truth is `chapters.*_text_content` and `stories.metadata.char_map_content`. Do not add new txt output paths or pass `--no-save-files` unless debugging.
Evidence: `CLAUDE.md`, `betterbox-orientation.mdc`.

---

## [polish,genre] Do not pass --genre for normal runs
Added: 2026-07-07 | Source: seed | Hits: 0

Context: polish_worker, repolish, translate from DB.
Guidance: Genre is inferred from DB metadata, source, language, and char map. Only pass `--genre` when explicitly debugging an override.
Evidence: `betterbox-pipeline-ops` skill, `genre_prompts.resolve_genre_from_context`.

---

## [polish,gpu] Polish/translate + CUDA audio — prefer local terminal
Added: 2026-07-07 | Source: seed | Hits: 0

Context: GPU workloads on dev machine.
Guidance: Run polish_worker and VieNeu audio workers in local terminal with GPU, not inside default Docker polish-worker container.
Evidence: `.agents/skills/betterbox-pipeline-ops/SKILL.md`.

---

## [audio] Audio is not auto-enqueued after polish
Added: 2026-07-07 | Source: seed | Hits: 0

Context: After chapter is polished.
Guidance: Enqueue audio manually via `enqueue_audio_jobs_from_db.py` when ready. Avoid filling disk with unintended TTS jobs.
Evidence: `CLAUDE.md` audio section.

---

## [regressor,pronoun] Office-scene pronoun matrix (Korean pre-transmigration)
Added: 2026-07-07 | Source: seed | Hits: 0

Context: Regressor ch1 office scenes; repeated chunk_qa / PRONOUN_RESOLUTION failures.
Guidance: Director Kim / Elder Kim — self: tôi. Jeon → Seo: tôi/anh, never bạn or Tiểu thư for male. Chairman Oh → Jeon: tôi/anh or ngài/anh. Colleagues: chúng tôi when speaking for the group. Match PRONOUN_RESOLUTION JSON in translation.
Evidence: `scripts/story_pipeline/regressor_office_context.py`.

---

## [regressor,terms] Common Regressor term drift replacements
Added: 2026-07-07 | Source: seed | Hits: 0

Context: FINAL_QUALITY warnings on Regressor pilot.
Guidance: Thế Giới Võ Thuật → Võ Lâm; thảo dược tinh thần → Linh Thảo; Trọng Sinh/Hồi Phục/khôi phục/quay lại → hồi quy (story-specific); Đời Trước → Kiếp Trước; Phương Pháp Tu Luyện → Công Pháp.
Evidence: `regressor_office_context.TERM_REPLACEMENTS`.

---

## [qa,repair] Failed verify → retranslate (pilot/staged only)
Added: 2026-07-07 | Source: seed | Hits: 0

Context: `regressor_auto_verify` / quality_improvement_flow after blocking QA **in staged pilot** (small chapter window).
Guidance: On fail in **pilot**, learn glossary/char-map then enqueue retranslate. Do not repolish without fixing translation layer when blocking issues are term/register/pronoun drift.
**Bulk exception:** When `BULK_MODE=1` or `quality_pilot_status=bulk`, do **not** auto-retranslate — monitor only (`VERIFY_REPAIR=0`, `POLISH_AUTO_QUALITY_REPAIR=0`). Override only with explicit `FORCE_QUALITY_REPAIR=1` / `VERIFY_FORCE_REPAIR=1`.
Evidence: `regressor_auto_verify.py`, `quality_remediation._bulk_mode_blocks_repair()`, `.agent/INVESTIGATE_BULK_WIPE_LOOPS.md`.

---

## [polish,qa,bulk] Regressor bulk: never auto-retranslate / wipe polished text
Added: 2026-07-09 | Source: cursor | Hits: 0

Context: Bulk polish ch11–835; `request_chapter_repair(retranslate)` NULLs `polished_text_content` and caused ch13↔ch15 wipe loop when watch/verify auto-repaired.
Guidance: Use `bash scripts/run_regressor_bulk_auto.sh` with `SKIP_METADATA=1` to restart. Required env: `BULK_MODE=1`, `VERIFY_REPAIR=0`, `POLISH_AUTO_QUALITY_REPAIR=0`. Never run `improve --repair`, `verify --apply`, or pilot `prepare` during bulk unless user forces repair env vars. Job FIFO: `priority = chapter_number`.
Evidence: `run_regressor_watch.sh`, `run_regressor_bulk_auto.sh`, `tests/story_pipeline/test_bulk_repair_guards.py`.

---

## [ollama] Default model split: translate 14b + polish qwen3.5:9b
Added: 2026-07-13 | Source: qwen35_rollout | Hits: 0

Context: Ollama pipeline after local A/B.
Guidance: Production defaults stay `POLISH_VI_MODEL=qwen3:14b` and `POLISH_TRANSLATE_MODEL=qwen3:14b`. Opt-in `qwen3.5:9b` only for soft-edit / explicit A/B (`--vi-model`). Do not remove `qwen3:14b` until soft-edit taste passes.
Evidence: Codex review 2026-07-13; `docker/env.example`, soft_edit_pass.py.

---

## [ollama,qwen3.5] think:false required — /no_think alone is empty
Added: 2026-07-13 | Source: qwen35_ab_2026-07-13 | Hits: 1

Context: `qwen3.5:9b` chat calls with only `/no_think` in the user prompt.
Guidance: Set Ollama payload `think: false` via `ollama_context.with_think(payload, False)` for polish/translate/term-fix/judge/editor/recap. Use `think: true` for novel QA/resolver/final_qa. Without this, content is empty and thinking burns thousands of tokens.
Evidence: Smoke 2026-07-13 — `/no_think` → empty content + eval_count~3500; `think:false` → real prose.

---

## [qa,auto] golden:forbidden
Added: 2026-07-07 | Source: polish_worker | Hits: 3

Context: Auto-recorded after 3 occurrences (polish_worker).
Guidance: Investigate and fix root cause; check quality_catchup / char map if term or register drift.
Evidence: story=story-uuid-1 ch=3

---

## [qa,auto] chunk_qa:length_ratio:Translation is too short (1% of source)
Added: 2026-07-07 | Source: polish_worker | Hits: 3

Context: Auto-recorded after 3 occurrences (polish_worker).
Guidance: Investigate and fix root cause; check quality_catchup / char map if term or register drift.
Evidence: story=1a1af87a-e85e-476f-87b7-1aeac2dadb1d ch=9

---

## [qa,auto] no_polished_text
Added: 2026-07-07 | Source: polish_worker | Hits: 3

Context: Auto-recorded after 3 occurrences (polish_worker).
Guidance: Investigate and fix root cause; check quality_catchup / char map if term or register drift.
Evidence: story=1a1af87a-e85e-476f-87b7-1aeac2dadb1d ch=9

---

## [qa,auto] term_alignment:h_i_quy:'quay lại'
Added: 2026-07-08 | Source: regressor_auto_verify | Hits: 3

Context: Auto-recorded after 3 occurrences (regressor_auto_verify).
Guidance: Investigate and fix root cause; check quality_catchup / char map if term or register drift.
Evidence: story=1a1af87a-e85e-476f-87b7-1aeac2dadb1d ch=15

---

## [qa,auto] judge:mistranslation
Added: 2026-07-08 | Source: regressor_auto_verify | Hits: 3

Context: Auto-recorded after 3 occurrences (regressor_auto_verify).
Guidance: Investigate and fix root cause; check quality_catchup / char map if term or register drift.
Evidence: story=1a1af87a-e85e-476f-87b7-1aeac2dadb1d ch=13

---

## [qa,auto] chunk_qa:cjk_leakage:CJK characters found in Vietnamese output
Added: 2026-07-08 | Source: polish_worker | Hits: 3

Context: Auto-recorded after 3 occurrences (polish_worker).
Guidance: Investigate and fix root cause; check quality_catchup / char map if term or register drift.
Evidence: story=1a1af87a-e85e-476f-87b7-1aeac2dadb1d ch=14

---

## [qa,auto] chunk_qa:length_ratio:Translation is too short (2% of source)
Added: 2026-07-09 | Source: polish_worker | Hits: 3

Context: Auto-recorded after 3 occurrences (polish_worker).
Guidance: Investigate and fix root cause; check quality_catchup / char map if term or register drift.
Evidence: story=1a1af87a-e85e-476f-87b7-1aeac2dadb1d ch=25

---

## [qa,auto] pipeline_error:HTTPConnectionPool(host='127.0.0.1', port=11434): Max retries exceeded with url: /api…
Added: 2026-07-09 | Source: polish_worker | Hits: 3

Context: Auto-recorded after 3 occurrences (polish_worker).
Guidance: Investigate and fix root cause; check quality_catchup / char map if term or register drift.
Evidence: story=1a1af87a-e85e-476f-87b7-1aeac2dadb1d ch=28

---

## [qa,auto] term_alignment:s_ph_:'Thầy'
Added: 2026-07-10 | Source: regressor_auto_verify | Hits: 3

Context: Auto-recorded after 3 occurrences (regressor_auto_verify).
Guidance: Investigate and fix root cause; check quality_catchup / char map if term or register drift.
Evidence: story=1a1af87a-e85e-476f-87b7-1aeac2dadb1d ch=31

---

## [worker,auto] dead_job: novel pipeline: large_en_block:1, chunk_qa:cjk_leakage:CJK characters found in Vietnamese …
Added: 2026-07-10 | Source: pipeline_watchdog | Hits: 3

Context: Auto-recorded after 3 occurrences (pipeline_watchdog).
Guidance: Investigate and fix root cause; check quality_catchup / char map if term or register drift.
Evidence: story=1a1af87a-e85e-476f-87b7-1aeac2dadb1d ch=30

---

## [soft_voice,glossary,quality] Soft quality: glossary EN titles are a no-op
Added: 2026-07-10 | Source: cursor | Hits: 0

Manager/Director left in VI; glossary wrong_translations do not fix/gate because is_overbroad_glossary_surface strips ASCII EN→VI. CTX_COMPACT→fast also dropped soft SYSTEM rules. Fix: soft_voice.py + soft_voice_surfaces.json; inject soft rules into FAST; apply_post_polish_deterministic_fixes on every save. Do not keep adding Manager rows to story glossary.

---

## [qa,auto] repeated_content
Added: 2026-07-13 | Source: quality_audit | Hits: 3

Context: Auto-recorded after 3 occurrences (quality_audit).
Guidance: Investigate and fix root cause; check quality_catchup / char map if term or register drift.
Evidence: story=1a1af87a-e85e-476f-87b7-1aeac2dadb1d ch=4

---

## [qa,auto] golden:forbidden:'hồi phục'
Added: 2026-07-13 | Source: quality_audit | Hits: 3

Context: Auto-recorded after 3 occurrences (quality_audit).
Guidance: Investigate and fix root cause; check quality_catchup / char map if term or register drift.
Evidence: story=1a1af87a-e85e-476f-87b7-1aeac2dadb1d ch=4

---

## [qa,auto] term_alignment:h_i_quy:'hồi phục'
Added: 2026-07-13 | Source: quality_audit | Hits: 3

Context: Auto-recorded after 3 occurrences (quality_audit).
Guidance: Investigate and fix root cause; check quality_catchup / char map if term or register drift.
Evidence: story=1a1af87a-e85e-476f-87b7-1aeac2dadb1d ch=6

---

## [qa,auto] wrong_pronoun:4
Added: 2026-07-13 | Source: quality_audit | Hits: 3

Context: Auto-recorded after 3 occurrences (quality_audit).
Guidance: Investigate and fix root cause; check quality_catchup / char map if term or register drift.
Evidence: story=1a1af87a-e85e-476f-87b7-1aeac2dadb1d ch=10

---

## [qa,auto] wrong_pronoun:3
Added: 2026-07-13 | Source: quality_audit | Hits: 3

Context: Auto-recorded after 3 occurrences (quality_audit).
Guidance: Investigate and fix root cause; check quality_catchup / char map if term or register drift.
Evidence: story=1a1af87a-e85e-476f-87b7-1aeac2dadb1d ch=5

---

## [qa,auto] stiff_calque:các mày
Added: 2026-07-14 | Source: regressor_auto_verify | Hits: 3

Context: Auto-recorded after 3 occurrences (regressor_auto_verify).
Guidance: Investigate and fix root cause; check quality_catchup / char map if term or register drift.
Evidence: story=1a1af87a-e85e-476f-87b7-1aeac2dadb1d ch=1

---

## [chapter-title,db,crawl] Duplicate chapter titles Chương N: Chương N
Added: 2026-07-14 | Source: manual | Hits: 0

Symptom: TOC/metadata showed Chương 1: Chương 1 (sometimes triple with UI prefix). Cause: crawl/import stored duplicated prefixes (~2.1k rows). Fix: scripts/story_pipeline/normalize_duplicate_chapter_titles.py --apply (only when marker appears ≥2×). Reader also normalizes on mapChapter / formatChapterLabel. Do not blindly rewrite Chapter→Chương for healthy EN titles.

---

## [qa,auto] stiff_calque:Động N→Thức thứ (chiêu thức)
Added: 2026-07-15 | Source: regressor_auto_verify | Hits: 3

Context: Auto-recorded after 3 occurrences (regressor_auto_verify).
Guidance: Investigate and fix root cause; check quality_catchup / char map if term or register drift.
Evidence: story=1a1af87a-e85e-476f-87b7-1aeac2dadb1d ch=27

---

## [soft_voice,regressor,docln,polish] DocLN Hồi Quy as soft-edit style reference (not chapter paste)
Added: 2026-07-15 | Source: manual | Hits: 0

Use https://docln.net/ai-dich/23471-hoi-quy-tu-tien-truyen as style + realm/arc *reference* only.
Pack: story_data/seed_glossaries/regressor_docln_style_reference.json (merged into soft_prompt_rules_block).
Do not scrape/paste DocLN chapter text into DB. Soft-edit defaults max_edit_ratio=0.15 for korean_cultivation.
ART Luyện Khí stages = Tinh (not Tầng). Conflicts: Triều vs Hướng Nguyên, Kết Đan vs Kim Đan — accept both, no bulk rewrite.
Audit: scripts/story_pipeline/audit_docln_style_reference.py

---

## [qa,auto] stiff_calque:Luyện Khí Tầng N→Tinh
Added: 2026-07-15 | Source: regressor_auto_verify | Hits: 3

Context: Auto-recorded after 3 occurrences (regressor_auto_verify).
Guidance: Investigate and fix root cause; check quality_catchup / char map if term or register drift.
Evidence: story=1a1af87a-e85e-476f-87b7-1aeac2dadb1d ch=22

---

## [qa,auto] term_alignment:luy_n_kh_:'luyện khí Tầng 1'
Added: 2026-07-15 | Source: regressor_auto_verify | Hits: 3

Context: Auto-recorded after 3 occurrences (regressor_auto_verify).
Guidance: Investigate and fix root cause; check quality_catchup / char map if term or register drift.
Evidence: story=1a1af87a-e85e-476f-87b7-1aeac2dadb1d ch=22

---

## [qa,auto] dry_rhythm:low_breaks:11.2/1k
Added: 2026-07-16 | Source: regressor_auto_verify | Hits: 3

Context: Auto-recorded after 3 occurrences (regressor_auto_verify).
Guidance: Investigate and fix root cause; check quality_catchup / char map if term or register drift.
Evidence: story=1a1af87a-e85e-476f-87b7-1aeac2dadb1d ch=21

---

## [qa,auto] dry_rhythm:low_breaks:11.8/1k
Added: 2026-07-16 | Source: regressor_auto_verify | Hits: 3

Context: Auto-recorded after 3 occurrences (regressor_auto_verify).
Guidance: Investigate and fix root cause; check quality_catchup / char map if term or register drift.
Evidence: story=1a1af87a-e85e-476f-87b7-1aeac2dadb1d ch=22

---

## [qa,auto] dry_rhythm:low_breaks:10.5/1k
Added: 2026-07-16 | Source: regressor_auto_verify | Hits: 3

Context: Auto-recorded after 3 occurrences (regressor_auto_verify).
Guidance: Investigate and fix root cause; check quality_catchup / char map if term or register drift.
Evidence: story=1a1af87a-e85e-476f-87b7-1aeac2dadb1d ch=25

---

## [qa,auto] stiff_prose:viec_x_khong_phai
Added: 2026-07-16 | Source: regressor_auto_verify | Hits: 3

Context: Auto-recorded after 3 occurrences (regressor_auto_verify).
Guidance: Investigate and fix root cause; check quality_catchup / char map if term or register drift.
Evidence: story=1a1af87a-e85e-476f-87b7-1aeac2dadb1d ch=27

---

## [qa,auto] dry_rhythm:low_breaks:7.3/1k
Added: 2026-07-16 | Source: regressor_auto_verify | Hits: 3

Context: Auto-recorded after 3 occurrences (regressor_auto_verify).
Guidance: Investigate and fix root cause; check quality_catchup / char map if term or register drift.
Evidence: story=1a1af87a-e85e-476f-87b7-1aeac2dadb1d ch=35

---

## [qa,auto] dry_rhythm:low_breaks:10.0/1k
Added: 2026-07-16 | Source: regressor_auto_verify | Hits: 3

Context: Auto-recorded after 3 occurrences (regressor_auto_verify).
Guidance: Investigate and fix root cause; check quality_catchup / char map if term or register drift.
Evidence: story=1a1af87a-e85e-476f-87b7-1aeac2dadb1d ch=36

---

## [worker,auto] dead_job: novel pipeline: large_en_block:1, stiff_prose:duoc_thuc_hien, chunk_qa:length_ratio:Transl…
Added: 2026-07-16 | Source: pipeline_watchdog | Hits: 3

Context: Auto-recorded after 3 occurrences (pipeline_watchdog).
Guidance: Investigate and fix root cause; check quality_catchup / char map if term or register drift.
Evidence: story=1a1af87a-e85e-476f-87b7-1aeac2dadb1d ch=30

---

## [qa,auto] stiff_prose:khong_phai_la
Added: 2026-07-16 | Source: regressor_auto_verify | Hits: 3

Context: Auto-recorded after 3 occurrences (regressor_auto_verify).
Guidance: Investigate and fix root cause; check quality_catchup / char map if term or register drift.
Evidence: story=1a1af87a-e85e-476f-87b7-1aeac2dadb1d ch=13

---

## [qa,auto] stiff_prose:dung_vay
Added: 2026-07-16 | Source: regressor_auto_verify | Hits: 3

Context: Auto-recorded after 3 occurrences (regressor_auto_verify).
Guidance: Investigate and fix root cause; check quality_catchup / char map if term or register drift.
Evidence: story=1a1af87a-e85e-476f-87b7-1aeac2dadb1d ch=14

---

## [qa,auto] stiff_prose:dung_cach
Added: 2026-07-16 | Source: regressor_auto_verify | Hits: 3

Context: Auto-recorded after 3 occurrences (regressor_auto_verify).
Guidance: Investigate and fix root cause; check quality_catchup / char map if term or register drift.
Evidence: story=1a1af87a-e85e-476f-87b7-1aeac2dadb1d ch=24

---

## [qa,auto] stiff_prose:dung_vay_overuse:4
Added: 2026-07-16 | Source: regressor_auto_verify | Hits: 3

Context: Auto-recorded after 3 occurrences (regressor_auto_verify).
Guidance: Investigate and fix root cause; check quality_catchup / char map if term or register drift.
Evidence: story=1a1af87a-e85e-476f-87b7-1aeac2dadb1d ch=29

---

## [qa,auto] stiff_prose:dung_vay_overuse:6
Added: 2026-07-16 | Source: regressor_auto_verify | Hits: 3

Context: Auto-recorded after 3 occurrences (regressor_auto_verify).
Guidance: Investigate and fix root cause; check quality_catchup / char map if term or register drift.
Evidence: story=1a1af87a-e85e-476f-87b7-1aeac2dadb1d ch=15

---

## [qa,auto] monologue_misquote:11
Added: 2026-07-16 | Source: regressor_auto_verify | Hits: 3

Context: Auto-recorded after 3 occurrences (regressor_auto_verify).
Guidance: Investigate and fix root cause; check quality_catchup / char map if term or register drift.
Evidence: story=1a1af87a-e85e-476f-87b7-1aeac2dadb1d ch=24

---

## [qa,auto] monologue_misquote:7
Added: 2026-07-16 | Source: regressor_auto_verify | Hits: 3

Context: Auto-recorded after 3 occurrences (regressor_auto_verify).
Guidance: Investigate and fix root cause; check quality_catchup / char map if term or register drift.
Evidence: story=1a1af87a-e85e-476f-87b7-1aeac2dadb1d ch=26

---

## [qa,auto] monologue_misquote:12
Added: 2026-07-16 | Source: regressor_auto_verify | Hits: 3

Context: Auto-recorded after 3 occurrences (regressor_auto_verify).
Guidance: Investigate and fix root cause; check quality_catchup / char map if term or register drift.
Evidence: story=1a1af87a-e85e-476f-87b7-1aeac2dadb1d ch=28

---

## [qa,auto] monologue_misquote:2
Added: 2026-07-16 | Source: regressor_auto_verify | Hits: 3

Context: Auto-recorded after 3 occurrences (regressor_auto_verify).
Guidance: Investigate and fix root cause; check quality_catchup / char map if term or register drift.
Evidence: story=1a1af87a-e85e-476f-87b7-1aeac2dadb1d ch=29

---

## [qa,auto] stiff_prose:dung_vay_overuse:8
Added: 2026-07-16 | Source: regressor_auto_verify | Hits: 3

Context: Auto-recorded after 3 occurrences (regressor_auto_verify).
Guidance: Investigate and fix root cause; check quality_catchup / char map if term or register drift.
Evidence: story=1a1af87a-e85e-476f-87b7-1aeac2dadb1d ch=31

---

## [crawl,dedup,royalroad,downloaded_at] RR slug change creates duplicate stories; downloaded_at never set
Added: 2026-07-17 | Source: manual | Hits: 0

Symptom: Multiple royalroad rows share the same fiction id but different title slugs; downloaded_at stayed NULL while is_downloaded=true.
Cause: UNIQUE(source_id, source_url) only; discovery stable_source_story_id used last path segment (slug). upsert_chapter never wrote downloaded_at.
Fix: Extract /fiction/(d+)/ in discovery; upsert_story rematches STABLE_SOURCE_STORY_ID_CODES by source_story_id and updates URL; set downloaded_at on upsert; cleanup via deduplicate_stories.py --by-source-story-id. Do not apply source_story_id unique matching to truyenfull_today.

---

## [crawl,backoff,503,404] Failed crawls need exponential next_catalog_check_at
Added: 2026-07-17 | Source: manual | Hits: 0

Symptom: TF 503 / RR 404 stories were re-claimed every claim cooldown (~60m), thrashing the crawler.
Fix: release_story_claim increments crawl_fail_streak and sets next_catalog_check_at with base*2^(streak-1) capped; permanent errors (404, TF search page) deactivate is_active. Env: CRAWLER_FAILED_BACKOFF_HOURS / MAX.

---

## [worker,auto] dead_job: novel pipeline: stiff_prose:duoc_thuc_hien, stiff_prose:dung_cach
Added: 2026-07-18 | Source: pipeline_watchdog | Hits: 3

Context: Auto-recorded after 3 occurrences (pipeline_watchdog).
Guidance: Investigate and fix root cause; check quality_catchup / char map if term or register drift.
Evidence: story=1a1af87a-e85e-476f-87b7-1aeac2dadb1d ch=32

---

## [crawl,deploy,min_page,api-skew,vps] VPS crawler Up but no chapters: parse_catalog min_page API skew
Added: 2026-07-28 | Source: manual | Hits: 0

Symptom: story-crawler container Up for days; discovery upserts new=False; chapters_created_24h≈0; logs show TypeError: parse_catalog() unexpected keyword argument 'min_page', then SUMMARY ok=0 failed=0 after stories enter failed backoff.

Cause: commit a978ec0 added min_page= to crawl_stories_from_db caller without updating crawl_truyenfull_today_chapters.parse_catalog. Scripts are bind-mounted; docker compose Up only proves process alive. Failed backoff (up to 48h) + claim cooldown (120m) hide the outage after the first wave of failures.

Fix: ship caller+callee together; run test_crawl_parse_catalog_contracts.py; post-deploy check_public_crawl_health.sh. After fixing skew, clear next_catalog_check_at and last_crawl_finished_at on affected failed stories or recovery waits hours.
