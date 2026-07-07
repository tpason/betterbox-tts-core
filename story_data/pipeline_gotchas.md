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

## [qa,repair] Failed verify → retranslate, not repolish-only
Added: 2026-07-07 | Source: seed | Hits: 0

Context: `regressor_auto_verify` / quality_improvement_flow after blocking QA.
Guidance: On fail, learn glossary/char-map then enqueue retranslate. Do not repolish without fixing translation layer when blocking issues are term/register/pronoun drift.
Evidence: `regressor_auto_verify.py` docstring, `quality_remediation.route_repair_action`.

---

## [ollama] Default model qwen3:14b for translate + polish
Added: 2026-07-07 | Source: seed | Hits: 0

Context: Ollama pipeline.
Guidance: Use `qwen3:14b` for translate and polish unless user explicitly requests another model. Ollama at `http://127.0.0.1:11434`.
Evidence: `CLAUDE.md` Models section.
