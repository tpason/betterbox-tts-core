#!/usr/bin/env python3
"""TP Register Canary — candidate-first runner (Generate -> Validate -> Publish).

Design per GPT review: generate a chapter candidate to an ISOLATED FILE, validate it
against the production quality gate, and NEVER touch production DB content or jobs during
generation. Production publish is a SEPARATE, explicitly-authorized step (see
`guarded_publish` in the preflight doc) and re-uses the exact reviewed bytes (no LLM re-run).

No-write safety (requirement A) is guaranteed by CONSTRUCTION, not by filename matching:
  1. This module never imports/calls `sync_polished_to_db`, `update_chapter_text_outputs`,
     `update_chapter_polished_by_raw_path`, or any `enqueue_*` function.
  2. `install_no_write_guard()` monkeypatches every known chapter-write / job-enqueue entry
     point to raise, so any accidental write path fails LOUDLY (tested persistence
     interception). The guard is installed before any pipeline code runs.
  3. The only DB access used here is read-only SELECT (fetch ch source + char map) and the
     read-only `get_story_by_id` that polish_file uses for author-voice.

GPU note: `--preflight` is CPU-only (validates input/config/genre/char-map + installs and
self-tests the no-write guard; NO model call). `--run` performs the model polish and is GPU —
run it only under explicit user authorization.
"""
from __future__ import annotations

import argparse
import contextlib
import difflib
import hashlib
import io
import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for p in (ROOT, ROOT / "scripts" / "story_pipeline",
          ROOT / "scripts" / "story_pipeline" / "novel_translation", ROOT / "story_db"):
    sp = str(p)
    if sp not in sys.path:
        sys.path.insert(0, sp)

REGRESSOR_CH3 = "4b270508-8151-4ce9-9b6d-8eccf16ebc45"
REGRESSOR_CH9 = "eeb79bdd-fdaf-48d9-97a6-52669dd328dd"
REGRESSOR_STORY = "1a1af87a-e85e-476f-87b7-1aeac2dadb1d"


# --------------------------------------------------------------------------- no-write guard
_WRITE_FUNCS = [
    ("story_db.story_pipeline_db.repository", "update_chapter_text_outputs"),
    ("story_db.story_pipeline_db.repository", "update_chapter_polished_by_raw_path"),
    ("story_db.story_pipeline_db.repository", "enqueue_chapter_job"),
    ("story_db.story_pipeline_db.repository", "enqueue_polish"),
]


class ProductionWriteBlocked(RuntimeError):
    pass


def install_no_write_guard() -> list[str]:
    """Monkeypatch every chapter-write / enqueue entry point to raise. Returns names guarded."""
    guarded: list[str] = []
    import importlib

    for mod_name, fn_name in _WRITE_FUNCS:
        try:
            mod = importlib.import_module(mod_name)
        except Exception:
            continue
        if hasattr(mod, fn_name):
            def _blocked(*_a, _fn=fn_name, **_k):
                raise ProductionWriteBlocked(
                    f"no-write guard: {_fn} is blocked during candidate generation")
            setattr(mod, fn_name, _blocked)
            guarded.append(f"{mod_name.split('.')[-1]}.{fn_name}")
    return guarded


def selftest_no_write_guard() -> bool:
    """Confirm the guard actually raises (tested interception, not an assumption)."""
    try:
        from story_db.story_pipeline_db import repository as repo
    except Exception:
        return False
    try:
        repo.update_chapter_text_outputs("x", polished_text_content="y")  # type: ignore[call-arg]
    except ProductionWriteBlocked:
        return True
    except Exception:
        return False
    return False


# --------------------------------------------------------------------------- read-only fetch
def fetch_chapter(chapter_id: str) -> dict:
    from story_db.story_pipeline_db.db import connect

    with connect() as c, c.cursor() as cur:
        cur.execute(
            """select ch.id, ch.story_id, ch.chapter_number, ch.raw_language,
                      ch.translated_text_content, ch.polished_text_content,
                      (s.metadata->>'char_map_content') char_map,
                      s.metadata story_metadata, s.title
               from chapters ch join stories s on s.id = ch.story_id
               where ch.id = %s""",
            (chapter_id,),
        )
        row = cur.fetchone()
    if not row:
        raise SystemExit(f"chapter {chapter_id} not found")
    return dict(row)


# --------------------------------------------------------------------------- validation
def count_signals(text: str) -> dict:
    import re

    cjk = len(re.findall(r"[\u4e00-\u9fff\u3400-\u4dbf]", text))
    en_leak = {}
    for w in ("Manager", "Director", "Chief", "Mr.", "Ms."):
        n = len(re.findall(rf"\b{re.escape(w)}\b", text))
        if n:
            en_leak[w] = n
    may = len(re.findall(r"\bmày\b", text, re.IGNORECASE))
    nguoi = len(re.findall(r"\bngươi\b", text, re.IGNORECASE))
    return {"cjk_chars": cjk, "en_title_leak": en_leak, "may": may, "nguoi": nguoi,
            "chars": len(text)}


def run_quality_gate(polished: str, *, source_text: str, genre: str, story_id: str,
                     char_map: str, source_language: str) -> dict:
    from chapter_save_guard import verify_chapter_save_allowed

    try:
        blocking, warnings = verify_chapter_save_allowed(
            polished, source_text=source_text, genre=genre, story_id=story_id,
            char_map=char_map or "", source_language=source_language, slug="")
        return {"gate": "PASS" if not blocking else "FAIL",
                "blocking": blocking, "warnings": warnings[:20]}
    except Exception as exc:  # SaveGateError etc.
        return {"gate": "FAIL", "blocking": [str(exc)], "warnings": []}


# --------------------------------------------------------------------------- candidate gen
def build_model_args(args, genre: str, story_id: str, char_map_file: str):
    return argparse.Namespace(
        ollama_url=args.ollama_url, model=args.model, temperature=0.3,
        num_ctx=args.num_ctx, timeout=args.timeout, retries=2, keep_alive="10m",
        max_chars_per_chunk=1800, prompt_profile="full", polish_mode="llm",
        min_output_ratio=0.70, genre=genre, story_id=story_id, story_slug="",
        char_map_file=char_map_file, story_memory_dir="",
        fail_on_story_memory_issues=False,
    )


def apply_production_soft_fixes(polished: str, *, genre: str, story_id: str,
                   char_map_file: str, apply_golden: bool = True) -> str:
    """Replicate repolish post-polish soft-fixes CORRECTLY (no `story` NameError) +
    guarded-save golden auto-fix, so the candidate == exactly what publish will write."""
    from story_memory import (apply_seed_glossary_replacements,
                              apply_story_memory_replacements, load_story_memory)
    from soft_voice import apply_post_polish_deterministic_fixes

    mem = apply_seed_glossary_replacements(
        load_story_memory(story_id=story_id, slug="", char_map_file=char_map_file), genre)
    if genre == "korean_cultivation":
        mem = apply_seed_glossary_replacements(mem, "western_fantasy")
    polished = apply_story_memory_replacements(polished, mem)
    polished, _ = apply_post_polish_deterministic_fixes(
        polished, genre=genre, story_id=str(story_id or ""))

    # Match guarded-save: golden auto-fix is applied at publish; include it now so the
    # stored hash equals the bytes publish will persist (golden fix is idempotent).
    from golden_term_checklist import apply_golden_auto_fixes
    from story_quality_common import resolve_golden_profile

    profile = resolve_golden_profile(
        {"id": story_id, "language": "en", "title": ""}, genre=genre)
    if apply_golden:
        polished, _ = apply_golden_auto_fixes(polished, profile=profile)
    return polished


def configure_mode(mode: str) -> dict[str, str]:
    """Set a mutually exclusive mop mode and clear other experimental toggles."""
    if mode not in {"register", "terminology"}:
        raise ValueError(f"unsupported mode: {mode}")
    keys = ("POLISH_SAFE_REGISTER_MOP", "POLISH_SAFE_TERMINOLOGY_MOP",
            "GENDER_BINDING_OVERLAY", "CONSERVATIVE_REGISTER", "ENTITY_PLACEHOLDERS")
    for key in keys:
        os.environ.pop(key, None)
    active = "POLISH_SAFE_REGISTER_MOP" if mode == "register" else "POLISH_SAFE_TERMINOLOGY_MOP"
    os.environ[active] = "1"
    return {key: os.environ.get(key, "OFF") for key in keys}


def capture_pre_golden_snapshot(text: str, out_dir: Path) -> Path:
    """Persist exact text bytes before any golden auto-fix can mutate them."""
    path = out_dir / "pre_golden_snapshot.txt"
    path.write_bytes(text.encode("utf-8"))
    meta = {"path": path.name, "encoding": "utf-8", "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
            "bytes": len(text.encode("utf-8"))}
    (out_dir / "pre_golden_snapshot.meta.json").write_text(
        json.dumps(meta, indent=2), encoding="utf-8")
    return path


def make_golden_stage_recorder(out_dir: Path):
    """Return opt-in recorder for every actual golden pass, without running one."""
    stages = []
    def record(stage, input_text, output_text, replacements, terminology_enabled):
        seq = len(stages) + 1
        stem = f"golden_stage_{seq:02d}"
        (out_dir / f"{stem}_input.txt").write_bytes(input_text.encode("utf-8"))
        (out_dir / f"{stem}_output.txt").write_bytes(output_text.encode("utf-8"))
        stages.append({"sequence": seq, "stage": stage,
                       "terminology_flag": "ON" if terminology_enabled else "OFF",
                       "input_sha256": hashlib.sha256(input_text.encode()).hexdigest(),
                       "output_sha256": hashlib.sha256(output_text.encode()).hexdigest(),
                       "replacement_count": replacements,
                       "mutated": input_text != output_text,
                       "input_file": f"{stem}_input.txt", "output_file": f"{stem}_output.txt"})
        (out_dir / "golden_stages.json").write_text(
            json.dumps({"schema_version": 1, "stages": stages}, indent=2), encoding="utf-8")
    return record


def main() -> None:
    ap = argparse.ArgumentParser(description="TP Register candidate-first runner (no-write).")
    ap.add_argument("--chapter-id", default=REGRESSOR_CH3)
    ap.add_argument("--mode", choices=("register", "terminology"), default="register")
    ap.add_argument("--genre", default="korean_cultivation")
    ap.add_argument("--num-ctx", type=int, default=16384)
    ap.add_argument("--model", default="qwen3:14b")
    ap.add_argument("--ollama-url", default="http://127.0.0.1:11434")
    ap.add_argument("--timeout", type=int, default=900)
    ap.add_argument("--out-dir", default=str(ROOT / ".agent" / "candidate_ch3"))
    ap.add_argument("--preflight", action="store_true",
                    help="CPU-only: validate input/config + self-test no-write guard; NO model call.")
    ap.add_argument("--run", action="store_true",
                    help="Perform the model polish (GPU). Requires explicit authorization.")
    args = ap.parse_args()

    flags = configure_mode(args.mode)

    guarded = install_no_write_guard()
    ok = selftest_no_write_guard()
    print(f"[NO-WRITE] guarded={guarded} selftest={'PASS' if ok else 'FAIL'}")
    if not ok:
        raise SystemExit("no-write guard self-test FAILED — aborting")

    row = fetch_chapter(args.chapter_id)
    source_text = row.get("translated_text_content") or ""
    print(f"[INPUT] ch{row['chapter_number']} translated_len={len(source_text)} "
          f"raw_lang={row['raw_language']} genre={args.genre} "
          f"char_map={'yes' if row.get('char_map') else 'no'}")
    print(f"[FLAGS] mode={args.mode} {flags}")
    print(f"[CONFIG] model={args.model} num_ctx={args.num_ctx} profile=full")
    if not source_text:
        raise SystemExit("no translated_text_content — cannot generate candidate")

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    cmap_file = ""
    if row.get("char_map"):
        cmf = out_dir / "char_map.txt"
        cmf.write_text(row["char_map"], encoding="utf-8")
        cmap_file = str(cmf)

    if args.preflight and not args.run:
        print("[PREFLIGHT] CPU-only checks complete. GPU polish NOT run (needs --run + authorization).")
        return

    if not args.run:
        raise SystemExit("pass --preflight (CPU) or --run (GPU, authorized) explicitly")

    # ---- GPU polish (authorized) ----
    from polish_chapter_texts_ollama import polish_file

    model_args = build_model_args(args, args.genre, str(row["story_id"]), cmap_file)
    t0 = time.monotonic()
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as fi:
        fi.write(source_text)
        tmp_in = Path(fi.name)
    tmp_out = out_dir / "candidate_raw_polish.txt"

    # Install telemetry only for this candidate run. Production callers do not set a hook.
    import soft_voice as _soft_voice
    golden_recorder = make_golden_stage_recorder(out_dir)
    _soft_voice.set_golden_stage_observer(golden_recorder)

    # Capture polish stdout to detect effective prompt-profile / context-compaction.
    cap = io.StringIO()
    with contextlib.redirect_stdout(cap):
        polish_file(tmp_in, tmp_out, model_args)
    polish_log = cap.getvalue()
    sys.stdout.write(polish_log)
    (out_dir / "polish_stdout.log").write_text(polish_log, encoding="utf-8")
    fell_to_fast = bool(re.search(r"profile=fast|CTX_COMPACT|compact", polish_log))
    effective_profile = "fast" if fell_to_fast else "full"

    # Post-polish soft-fixes + golden, with explicit SOFT_FIX error capture (not swallowed).
    soft_fix_error = None
    polished = tmp_out.read_text(encoding="utf-8")
    try:
        if args.mode == "terminology":
            # Kept as post-polish checkpoint; first actual golden input/output is
            # recorded at the soft_voice call-site above.
            capture_pre_golden_snapshot(polished, out_dir)
        polished = apply_production_soft_fixes(
            polished, genre=args.genre, story_id=str(row["story_id"]), char_map_file=cmap_file,
            apply_golden=args.mode != "terminology")
        if args.mode == "terminology":
            from golden_term_checklist import apply_golden_auto_fixes
            from story_quality_common import resolve_golden_profile
            profile = resolve_golden_profile({"id": row["story_id"], "language": "en", "title": row.get("title") or ""}, genre=args.genre)
            golden_input = polished
            polished, n_golden = apply_golden_auto_fixes(golden_input, profile=profile)
            golden_recorder("runner.final", golden_input, polished, n_golden,
                            os.environ.get("POLISH_SAFE_TERMINOLOGY_MOP", "").strip().lower() in {"1", "true", "yes", "on"})
    except Exception as exc:  # noqa: BLE001
        soft_fix_error = f"{type(exc).__name__}: {exc}"

    # Deterministic entity-placeholder restore: a corrupted translated input can carry leftover
    # `__ENT_<id>__` tokens that the LLM echoes; restore them via the authoritative seed-glossary
    # map (no guessing, no stripping; unresolved ids are reported, never deleted).
    unresolved_entities: list[str] = []
    try:
        import entity_placeholders as _ep
        _ents = _ep.load_entities(genre=args.genre, story_id=str(row["story_id"]))
        polished, unresolved_entities = _ep.force_restore_residuals(polished, _ents)
    except Exception as exc:  # noqa: BLE001
        unresolved_entities = [f"restore_error:{type(exc).__name__}:{exc}"]
    elapsed = time.monotonic() - t0

    final = polished.strip() + "\n"
    cand_file = out_dir / (f"candidate_ch{row['chapter_number']}.txt")
    cand_file.write_text(final, encoding="utf-8")
    content_hash = hashlib.sha256(final.encode("utf-8")).hexdigest()

    signals = count_signals(final)
    gate = run_quality_gate(final, source_text=source_text, genre=args.genre,
                            story_id=str(row["story_id"]), char_map=row.get("char_map") or "",
                            source_language=row["raw_language"])

    # Comparison vs current production polished (content omission/duplication, register drift).
    prod = row.get("polished_text_content") or ""
    prod_sig = count_signals(prod)
    len_ratio_input = round(len(final) / max(1, len(source_text)), 3)
    len_ratio_prod = round(len(final) / max(1, len(prod)), 3) if prod else None
    if prod:
        diff = "\n".join(difflib.unified_diff(
            prod.splitlines(), final.splitlines(),
            fromfile="production_ch3", tofile="candidate_ch3", lineterm=""))
        (out_dir / "candidate_vs_production.diff").write_text(diff, encoding="utf-8")

    comparison = {
        "input_len": len(source_text), "candidate_len": len(final),
        "production_len": len(prod) or None,
        "len_ratio_vs_input": len_ratio_input, "len_ratio_vs_production": len_ratio_prod,
        "production_signals": {"may": prod_sig["may"], "nguoi": prod_sig["nguoi"],
                               "cjk_chars": prod_sig["cjk_chars"],
                               "en_title_leak": prod_sig["en_title_leak"]},
    }
    # Length-sanity: flag likely omission/duplication (outside 0.75–1.25 of production).
    length_ok = (len_ratio_prod is None) or (0.75 <= len_ratio_prod <= 1.25)

    # ACCEPT: GPT's expanded criteria. mày/ngươi are reported but NOT a sole acceptance signal;
    # overall reading quality is confirmed by human review before publish.
    import entity_placeholders as _ep2
    residual_placeholders_final = _ep2.residual_placeholders(final)
    accept = (gate["gate"] == "PASS" and signals["cjk_chars"] == 0
              and not signals["en_title_leak"] and soft_fix_error is None
              and effective_profile == "full" and length_ok
              and not residual_placeholders_final and not unresolved_entities)
    meta = {
        "chapter_id": args.chapter_id, "content_sha256": content_hash,
        "candidate_file": str(cand_file), "elapsed_sec": round(elapsed, 1),
        "config": {"model": args.model, "num_ctx": args.num_ctx,
                   "requested_profile": "full", "effective_profile": effective_profile,
                   "mode": args.mode, "flags": flags},
        "signals": signals, "quality_gate": gate, "soft_fix_error": soft_fix_error,
        "residual_placeholders": residual_placeholders_final,
        "unresolved_entities": unresolved_entities,
        "comparison_vs_production": comparison, "length_ok": length_ok,
        "ACCEPT": accept, "no_write_guard": guarded,
        "NOTE": "mày/ngươi counts are evidence only; final acceptance needs human reading review.",
    }
    (out_dir / "candidate_ch3.meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(meta, ensure_ascii=False, indent=2))
    print(f"\n[RESULT] ACCEPT={accept} effective_profile={effective_profile} "
          f"soft_fix_error={soft_fix_error} hash={content_hash[:16]} "
          f"(candidate NOT published — publish is a separate authorized step)")


if __name__ == "__main__":
    main()
