#!/usr/bin/env python3
"""Phase 0: compare translate/polish profiles (dry-run, DB-safe).

Runs spine / hybrid / full on the same chapters without --save.
Scores artifact text with the same offline checks as monitor (no DB read of output).

Usage:
  PYTHONPATH=. viterbox/venv/bin/python scripts/story_pipeline/benchmark_translate_profiles.py preflight \\
    --story-id 1a1af87a-e85e-476f-87b7-1aeac2dadb1d

  PYTHONPATH=. viterbox/venv/bin/python scripts/story_pipeline/benchmark_translate_profiles.py run \\
    --story-id 1a1af87a-e85e-476f-87b7-1aeac2dadb1d --from-chapter 30 --to-chapter 30 \\
    --profiles spine,hybrid
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import logging
import os
import re
import sys
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = Path(__file__).resolve().parent
for p in (str(ROOT), str(SCRIPT_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from story_db.story_pipeline_db import db, repository as repo

from novel_translation.pipeline import (
    PipelineConfig,
    PipelineResult,
    collect_pipeline_blocking_issues,
    translate_chapter,
)
from novel_translation.spine_profile import apply_spine_env_to_config

log = logging.getLogger(__name__)

DEFAULT_STORY_ID = "1a1af87a-e85e-476f-87b7-1aeac2dadb1d"
DEFAULT_OLLAMA = "http://127.0.0.1:11434"
DEFAULT_MODEL = "qwen3:14b"
BENCHMARK_ROOT = Path(os.environ.get("BENCHMARK_ROOT", "/tmp/betterbox-benchmark"))


@dataclass
class ProfileSpec:
    name: str
    skip_polish: bool
    skip_final_qa: bool
    llm_qa_risks: set[str]
    resolver_risks: set[str]
    tar_max_iterations: int
    description: str = ""


PROFILES: dict[str, ProfileSpec] = {
    "fast": ProfileSpec(
        name="fast",
        skip_polish=True,
        skip_final_qa=True,
        llm_qa_risks=set(),
        resolver_risks={"medium", "high"},
        tar_max_iterations=1,
        description=(
            "Latency E1 — voice_draft, no polish/LLM-QA/FinalQA, TAR×1 det, "
            "stiff_only rewrite, resolver medium+high; det gates on"
        ),
    ),
    "spine": ProfileSpec(
        name="spine",
        skip_polish=True,
        skip_final_qa=True,
        llm_qa_risks=set(),
        resolver_risks={"high"},
        tar_max_iterations=1,
        description="Bulk default — voice_draft + stiff_only rewrite, no polish/LLM QA/FinalQA",
    ),
    "rlp": ProfileSpec(
        name="rlp",
        skip_polish=True,
        skip_final_qa=True,
        llm_qa_risks=set(),
        resolver_risks={"medium", "high"},
        tar_max_iterations=1,
        description="Register Lock P0 — relation mop+block, voice stiff_only, resolver medium+high",
    ),
    "sbp": ProfileSpec(
        name="sbp",
        skip_polish=False,
        skip_final_qa=True,
        llm_qa_risks=set(),
        resolver_risks={"medium", "high"},
        tar_max_iterations=1,
        description=(
            "Story-Bound quality — polish on, voice_draft+stiff_only rewrite, "
            "relation lock/mop, story-scoped soft mop"
        ),
    ),
    "hybrid": ProfileSpec(
        name="hybrid",
        skip_polish=True,
        skip_final_qa=True,
        llm_qa_risks={"high"},
        resolver_risks={"high"},
        tar_max_iterations=1,
        description="Spine + LLM QA on high-risk chunks only",
    ),
    "full": ProfileSpec(
        name="full",
        skip_polish=False,
        skip_final_qa=False,
        llm_qa_risks={"high"},
        resolver_risks={"medium", "high"},
        tar_max_iterations=2,
        description="Polish + FinalQA + TAR×2 (repair-lane class)",
    ),
}


@dataclass
class ChapterScore:
    chapter_number: int
    profile: str
    elapsed_s: float
    success: bool
    blocking_count: int
    warning_count: int
    rough_may: int = 0
    rough_tao: int = 0
    relation_rough_hits: int = 0
    soft_voice_hits: int = 0
    verifier_blocking: list[str] = field(default_factory=list)
    verifier_warnings: list[str] = field(default_factory=list)
    pipeline_blocking: list[str] = field(default_factory=list)
    llm_tags: dict[str, int] = field(default_factory=dict)
    polished_len: int = 0
    raw_len: int = 0


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _ollama_ok(url: str) -> tuple[bool, str]:
    try:
        r = requests.get(f"{url.rstrip('/')}/api/tags", timeout=5)
        if r.status_code != 200:
            return False, f"HTTP {r.status_code}"
        names = [m.get("name", "") for m in r.json().get("models", [])]
        return True, f"{len(names)} models"
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)


def _find_story(story_id: str) -> dict[str, Any]:
    with db.connect() as conn:
        with conn.cursor(row_factory=__import__("psycopg").rows.dict_row) as cur:
            cur.execute(
                "SELECT * FROM stories WHERE id = %s OR source_story_id = %s LIMIT 1",
                (story_id, story_id),
            )
            row = cur.fetchone()
    if not row:
        raise SystemExit(f"[ERROR] story not found: {story_id}")
    return dict(row)


def _detect_genre(story: dict[str, Any], char_map_raw: str, override: str) -> str:
    from genre_prompts import resolve_genre_from_context

    if override:
        return override
    meta = story.get("metadata") or {}
    if meta.get("genre"):
        return str(meta["genre"])
    return resolve_genre_from_context(
        category=str(story.get("category") or ""),
        raw_language=str(story.get("language") or ""),
        source_code=str(story.get("source_code") or ""),
        char_map=char_map_raw,
        title=str(story.get("title") or story.get("display_title") or ""),
        description=str(
            meta.get("source_description")
            or meta.get("original_description_before_vi_translate")
            or story.get("description")
            or ""
        ),
    ) or "korean_cultivation"


def _find_memory_dir(story: dict[str, Any]) -> Path | None:
    from novel_translation_adapter import find_memory_dir

    sid = str(story.get("id") or "")
    slug = str(story.get("source_story_id") or story.get("slug") or "")
    title = str(story.get("title") or "")
    return find_memory_dir(sid, slug, title)


_PROFILE_ENV_KEYS = (
    "NOVEL_SKIP_POLISH",
    "NOVEL_SKIP_FINAL_QA",
    "NOVEL_SKIP_LLM_QA",
    "NOVEL_SPINE_PROFILE",
    "NOVEL_RLP_PROFILE",
    "NOVEL_FAST_PROFILE",
    "NOVEL_TAR_MAX_ITER",
    "NOVEL_SKIP_TAR",
    "NOVEL_RESOLVER_RISKS",
    "QUALITY_BLOCK_RELATION_REGISTER",
    "NOVEL_VOICE_REWRITE",
    "NOVEL_VOICE_REWRITE_MODE",
    "NOVEL_TRANSLATE_MODE",
    "NOVEL_RELATION_FORBIDDEN_MOP",
    "VOICE_REWRITE_MAX_EDIT_RATIO",
)


def _profile_env(profile: ProfileSpec) -> dict[str, str]:
    """Complete env contract per profile (Codex: no leak / no inherited override)."""
    if profile.name == "fast":
        # Latency E1: cut LLM passes; keep det TAR (SKIP_TAR=0); resolver medium+high.
        return {
            "NOVEL_FAST_PROFILE": "1",
            "NOVEL_VOICE_REWRITE": "1",
            "NOVEL_VOICE_REWRITE_MODE": "stiff_only",
            "NOVEL_TRANSLATE_MODE": "voice_draft",
            "NOVEL_SPINE_PROFILE": "1",
            "NOVEL_SKIP_POLISH": "1",
            "NOVEL_SKIP_FINAL_QA": "1",
            "NOVEL_SKIP_LLM_QA": "1",
            "NOVEL_TAR_MAX_ITER": "1",
            "NOVEL_SKIP_TAR": "0",
            "NOVEL_RESOLVER_RISKS": "medium,high",
            "QUALITY_BLOCK_RELATION_REGISTER": "1",
            "NOVEL_RELATION_FORBIDDEN_MOP": "1",
            "VOICE_REWRITE_MAX_EDIT_RATIO": "0.42",
        }
    if profile.name == "rlp":
        return {
            "NOVEL_RLP_PROFILE": "1",
            "QUALITY_BLOCK_RELATION_REGISTER": "1",
            "NOVEL_VOICE_REWRITE": "1",
            "NOVEL_VOICE_REWRITE_MODE": "stiff_only",
            "NOVEL_TRANSLATE_MODE": "voice_draft",
            "NOVEL_SPINE_PROFILE": "1",
            "NOVEL_SKIP_POLISH": "1",
            "NOVEL_SKIP_FINAL_QA": "1",
            "NOVEL_SKIP_LLM_QA": "1",
            "NOVEL_TAR_MAX_ITER": "1",
            "NOVEL_SKIP_TAR": "0",
            "NOVEL_RESOLVER_RISKS": "medium,high",
            "NOVEL_RELATION_FORBIDDEN_MOP": "1",
            "VOICE_REWRITE_MAX_EDIT_RATIO": "0.42",
        }
    if profile.name == "sbp":
        return {
            "NOVEL_VOICE_REWRITE": "1",
            "NOVEL_VOICE_REWRITE_MODE": "stiff_only",
            "NOVEL_TRANSLATE_MODE": "voice_draft",
            "QUALITY_BLOCK_RELATION_REGISTER": "1",
            "NOVEL_RELATION_FORBIDDEN_MOP": "1",
            "VOICE_REWRITE_MAX_EDIT_RATIO": "0.60",
            "NOVEL_SPINE_PROFILE": "0",
            "NOVEL_SKIP_POLISH": "0",
            "NOVEL_SKIP_FINAL_QA": "1",
            "NOVEL_SKIP_LLM_QA": "1",
            "NOVEL_TAR_MAX_ITER": "1",
            "NOVEL_SKIP_TAR": "0",
            "NOVEL_RESOLVER_RISKS": "medium,high",
        }
    if profile.name == "full":
        # Repair-lane control — preserve pre-E1 rewrite=always behavior
        env = {
            "NOVEL_VOICE_REWRITE": "1",
            "NOVEL_VOICE_REWRITE_MODE": "always",
            "NOVEL_TRANSLATE_MODE": "voice_draft",
            "NOVEL_SPINE_PROFILE": "0",
            "VOICE_REWRITE_MAX_EDIT_RATIO": "0.42",
            "NOVEL_TAR_MAX_ITER": str(profile.tar_max_iterations),
            "NOVEL_SKIP_TAR": "0",
            "NOVEL_RESOLVER_RISKS": ",".join(sorted(profile.resolver_risks)) or "high",
            "NOVEL_SKIP_POLISH": "0",
            "NOVEL_SKIP_FINAL_QA": "0",
        }
        return env
    # spine / hybrid — stiff_only (latency E1 adjacent; not production bulk default)
    env = {
        "NOVEL_VOICE_REWRITE": "1",
        "NOVEL_VOICE_REWRITE_MODE": "stiff_only",
        "NOVEL_TRANSLATE_MODE": "voice_draft",
        "NOVEL_SPINE_PROFILE": "1",
        "VOICE_REWRITE_MAX_EDIT_RATIO": "0.42",
        "NOVEL_TAR_MAX_ITER": str(profile.tar_max_iterations),
        "NOVEL_SKIP_TAR": "0",
        "NOVEL_RESOLVER_RISKS": ",".join(sorted(profile.resolver_risks)) or "high",
    }
    if profile.skip_polish:
        env["NOVEL_SKIP_POLISH"] = "1"
    if profile.skip_final_qa:
        env["NOVEL_SKIP_FINAL_QA"] = "1"
    if not profile.llm_qa_risks:
        env["NOVEL_SKIP_LLM_QA"] = "1"
    return env


@contextlib.contextmanager
def _scoped_profile_env(profile: ProfileSpec):
    """Apply profile env then restore caller environment (order-independent A/B)."""
    saved = {k: os.environ.get(k) for k in _PROFILE_ENV_KEYS}
    for k in _PROFILE_ENV_KEYS:
        os.environ.pop(k, None)
    for k, v in _profile_env(profile).items():
        os.environ[k] = v
    try:
        yield dict(os.environ)
    finally:
        for k in _PROFILE_ENV_KEYS:
            os.environ.pop(k, None)
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def _build_cfg(
    profile: ProfileSpec,
    *,
    ollama_url: str,
    model: str,
    chunk_size: int,
    source_language: str,
    translate_model: str = "",
    polish_model: str = "",
) -> PipelineConfig:
    cfg = PipelineConfig(
        ollama_url=ollama_url,
        model=model,
        translate_model=(translate_model or model).strip(),
        polish_model=(polish_model or model).strip(),
        chunk_size=chunk_size,
        source_language=source_language,
        skip_polish=profile.skip_polish,
        skip_final_qa=profile.skip_final_qa,
        llm_qa_risks=set(profile.llm_qa_risks),
        resolver_risks=set(profile.resolver_risks),
        tar_max_iterations=profile.tar_max_iterations,
        use_entity_placeholders=True,
        skip_memory_settlement=True,  # Codex: A/B must not mutate story_memory
    )
    apply_spine_env_to_config(cfg)
    # Re-apply profile after spine (benchmark controls profile explicitly)
    cfg.skip_polish = profile.skip_polish
    cfg.skip_final_qa = profile.skip_final_qa
    cfg.llm_qa_risks = set(profile.llm_qa_risks)
    cfg.resolver_risks = set(profile.resolver_risks)
    cfg.tar_max_iterations = profile.tar_max_iterations
    cfg.skip_memory_settlement = True
    return cfg


def _score_artifact(
    *,
    chapter_number: int,
    profile: str,
    result: PipelineResult,
    raw_text: str,
    genre: str,
    story_id: str,
) -> ChapterScore:
    from chapter_quality_verifier import verify_chapter_text
    from entity_placeholders import save_blocking_placeholder_issues
    from relation_pronoun_matrix import (
        find_forbidden_pronoun_violations,
        merge_seed_and_override,
        relevant_relations,
    )
    from soft_voice import count_rough_pronouns, soft_voice_quality_issues

    text = result.polished_text or ""
    if (os.environ.get("FLEET_SNAPSHOT_MODE") or "").strip() == "1":
        # Snapshot mode: do not reload live relation matrix / seed overrides.
        matrix = {"relations": []}
        may_n, tao_n = count_rough_pronouns(text)
        rel_viol = []
    else:
        matrix = merge_seed_and_override(genre=genre, story_id=story_id)
        may_n, tao_n = count_rough_pronouns(text)
        active = relevant_relations(matrix, text)
        rel_viol = [
            v for v in find_forbidden_pronoun_violations(text, active)
            if v.startswith("relation_rough_pronoun:")
        ]
    soft = soft_voice_quality_issues(text, genre=genre)
    v = verify_chapter_text(
        text,
        source_text=raw_text,
        genre=genre,
        story_id=story_id,
    )
    blocking = collect_pipeline_blocking_issues(result)
    return ChapterScore(
        chapter_number=chapter_number,
        profile=profile,
        elapsed_s=round(result.total_elapsed_s, 2),
        success=result.success,
        blocking_count=len(blocking) + len(v.blocking),
        warning_count=len(v.warnings) + len(soft),
        rough_may=may_n,
        rough_tao=tao_n,
        relation_rough_hits=len(rel_viol) if (may_n + tao_n) >= 1 else 0,
        soft_voice_hits=len(soft),
        verifier_blocking=list(v.blocking),
        verifier_warnings=list(v.warnings)[:12],
        pipeline_blocking=blocking[:20],
        polished_len=len(text),
        raw_len=len(raw_text),
    )


def _count_llm_tags(log_text: str) -> dict[str, int]:
    tags = ("TRANSLATOR", "QA_LLM", "POLISH", "VOICE_REWRITE", "FINAL_QA", "RESOLVER", "TAR")
    out: dict[str, int] = {}
    for tag in tags:
        out[tag] = len(re.findall(rf"\[{tag}\]", log_text))
    return out


def run_profile_chapter(
    *,
    story: dict[str, Any],
    chapter_number: int,
    profile: ProfileSpec,
    ollama_url: str,
    model: str,
    chunk_size: int,
    genre: str,
    out_dir: Path,
    translate_model: str = "",
    polish_model: str = "",
) -> dict[str, Any]:
    story_id = str(story["id"])
    meta = story.get("metadata") or {}
    char_map_raw = str(meta.get("char_map_content") or "")
    memory_dir = _find_memory_dir(story)

    snap_cell = (os.environ.get("FLEET_SNAPSHOT_CELL_DIR") or "").strip()
    snap_hashes: dict[str, str] = {}
    slug = str(story.get("source_story_id") or "")
    source_language = str(story.get("language") or "en")
    if snap_cell:
        from fleet_en_quality import load_context_snapshot_cell

        os.environ["FLEET_SNAPSHOT_MODE"] = "1"
        raw_text, bundle, snap_hashes = load_context_snapshot_cell(Path(snap_cell))
        char_map_raw = str(bundle.get("char_map_content") or "")
        genre = str(bundle.get("genre") or genre or "")
        slug = str(bundle.get("slug") or slug)
        source_language = str(bundle.get("source_language") or source_language or "en")
        memory_dir = None  # context comes exclusively from snapshot bundle
        if str(bundle.get("story_id") or "") and str(bundle.get("story_id")) != story_id:
            raise SystemExit(
                f"[ERROR] snapshot story_id mismatch {bundle.get('story_id')} != {story_id}"
            )
    else:
        with db.connect() as conn:
            with conn.cursor(row_factory=__import__("psycopg").rows.dict_row) as cur:
                cur.execute(
                    """SELECT id, chapter_number, raw_text_content
                       FROM chapters WHERE story_id = %s AND chapter_number = %s LIMIT 1""",
                    (story_id, chapter_number),
                )
                ch = cur.fetchone()
        if not ch:
            raise SystemExit(f"[ERROR] chapter {chapter_number} not found")
        raw_text = str(ch.get("raw_text_content") or "")
    if not raw_text.strip():
        raise SystemExit(f"[ERROR] ch{chapter_number} has no raw_text_content")

    if not slug:
        import re as _re

        title = str(story.get("title") or "")
        slug = _re.sub(r"[^a-z0-9-]+", "-", title.lower()).strip("-")

    # Capture log tags via handler
    log_buffer: list[str] = []

    class _Buf(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            log_buffer.append(self.format(record))

    handler = _Buf()
    handler.setFormatter(logging.Formatter("%(message)s"))
    root_log = logging.getLogger()
    root_log.addHandler(handler)

    t0 = time.monotonic()
    effective_env = _profile_env(profile)
    try:
        with _scoped_profile_env(profile):
            cfg = _build_cfg(
                profile,
                ollama_url=ollama_url,
                model=model,
                chunk_size=chunk_size,
                source_language=source_language,
                translate_model=translate_model,
                polish_model=polish_model,
            )
            result = translate_chapter(
                source_text=raw_text,
                story_id=story_id,
                slug=slug,
                genre=genre,
                chapter_number=chapter_number,
                memory_dir=memory_dir,
                char_map_raw=char_map_raw,
                cfg=cfg,
            )
    finally:
        root_log.removeHandler(handler)

    log_text = "\n".join(log_buffer)
    score = _score_artifact(
        chapter_number=chapter_number,
        profile=profile.name,
        result=result,
        raw_text=raw_text,
        genre=genre,
        story_id=story_id,
    )
    score.llm_tags = _count_llm_tags(log_text)

    artifact = {
        "story_id": story_id,
        "chapter_number": chapter_number,
        "profile": profile.name,
        "profile_description": profile.description,
        "raw_sha256": _sha256(raw_text),
        "elapsed_s": score.elapsed_s,
        "wall_s": round(time.monotonic() - t0, 2),
        "success": result.success,
        "score": asdict(score),
        "polished_text": result.polished_text or "",
        "translated_text": result.translated_text or "",
        "final_quality_blocking": result.final_quality_blocking,
        "final_quality_warnings": result.final_quality_warnings,
        "chunk_count": len(result.chunk_results),
        "log_tags": score.llm_tags,
        "effective_env": effective_env,
        "skip_memory_settlement": True,
        "snapshot_mode": bool(snap_cell),
        "snapshot_hashes": snap_hashes,
    }
    ch_dir = out_dir / profile.name
    ch_dir.mkdir(parents=True, exist_ok=True)
    art_path = ch_dir / f"ch{chapter_number:04d}.json"
    art_path.write_text(json.dumps(artifact, ensure_ascii=False, indent=2), encoding="utf-8")
    (ch_dir / f"ch{chapter_number:04d}.vi.txt").write_text(
        result.polished_text or "", encoding="utf-8"
    )
    (ch_dir / f"ch{chapter_number:04d}.en.txt").write_text(raw_text, encoding="utf-8")
    log_path = ch_dir / f"ch{chapter_number:04d}.log"
    log_path.write_text(log_text, encoding="utf-8")
    return artifact


def _recommendation(rows: list[ChapterScore], baseline: str = "spine") -> dict[str, Any]:
    by_profile: dict[str, list[ChapterScore]] = {}
    for r in rows:
        by_profile.setdefault(r.profile, []).append(r)

    base = by_profile.get(baseline, [])
    if not base:
        return {"verdict": "insufficient_data", "detail": f"no baseline profile {baseline}"}

    def _avg(scores: list[ChapterScore], attr: str) -> float:
        vals = [getattr(s, attr) for s in scores]
        return sum(vals) / len(vals) if vals else 0.0

    base_time = _avg(base, "elapsed_s")
    base_issues = _avg(base, "blocking_count") + _avg(base, "soft_voice_hits") + _avg(base, "relation_rough_hits")

    rec: dict[str, Any] = {"baseline": baseline, "profiles": {}, "verdict": "keep_spine"}
    for name, scores in by_profile.items():
        if name == baseline:
            continue
        t_ratio = (_avg(scores, "elapsed_s") / base_time) if base_time else 0.0
        issues = _avg(scores, "blocking_count") + _avg(scores, "soft_voice_hits") + _avg(scores, "relation_rough_hits")
        issue_delta = base_issues - issues  # positive = better quality
        rec["profiles"][name] = {
            "time_ratio_vs_spine": round(t_ratio, 3),
            "issue_score_delta": round(issue_delta, 2),
            "avg_elapsed_s": round(_avg(scores, "elapsed_s"), 1),
            "avg_blocking": round(_avg(scores, "blocking_count"), 2),
        }
        if name == "hybrid" and issue_delta >= 0.5 and t_ratio <= 1.25:
            rec["verdict"] = "enable_hybrid_in_bulk"
        elif name == "full" and issue_delta >= 2.0:
            rec["verdict"] = rec.get("verdict", "keep_spine")
            rec["repair_lane"] = "use_full_for_failed_chapters"

    return rec


def cmd_preflight(args: argparse.Namespace) -> int:
    story = _find_story(args.story_id)
    meta = story.get("metadata") or {}
    cm = str(meta.get("char_map_content") or "")
    ok, detail = _ollama_ok(args.ollama_url)

    chapters_ok: list[int] = []
    chapters_missing: list[int] = []
    for n in range(args.from_chapter, args.to_chapter + 1):
        ch = repo.get_chapter_by_story_number(args.story_id, n)
        if ch and (ch.get("raw_text_content") or "").strip():
            chapters_ok.append(n)
        else:
            chapters_missing.append(n)

    from cursor_context_bootstrap import audit_context_override_risks, char_map_is_rich

    audit = audit_context_override_risks(args.story_id)
    actions: list[str] = []
    if not ok:
        actions.append("START Ollama before benchmark")
    if not char_map_is_rich(cm):
        actions.append("Run: cursor_context_bootstrap.py --story-id ... bootstrap-auto --from-chapter 1 --to-chapter 30")
    else:
        actions.append("Char map rich — skip full bootstrap; optional: bootstrap-auto (catchup-only via Ollama)")
    if chapters_missing:
        actions.append(f"Missing raw text chapters: {chapters_missing}")
    if chapters_ok:
        actions.append(
            f"Ready to benchmark ch{min(chapters_ok)}-{max(chapters_ok)} with: "
            f"benchmark_translate_profiles.py run --profiles spine,hybrid"
        )

    report = {
        "story_id": args.story_id,
        "title": story.get("title"),
        "ollama": {"ok": ok, "detail": detail, "url": args.ollama_url},
        "char_map_len": len(cm),
        "char_map_rich": char_map_is_rich(cm),
        "chapters_ok": chapters_ok,
        "chapters_missing": chapters_missing,
        "recommended_actions": actions,
        "audit": audit,
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if ok and chapters_ok else 1


def cmd_run(args: argparse.Namespace) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    story = _find_story(args.story_id)
    meta = story.get("metadata") or {}
    char_map_raw = str(meta.get("char_map_content") or "")
    genre = _detect_genre(story, char_map_raw, args.genre)

    profile_names = [p.strip() for p in args.profiles.split(",") if p.strip()]
    for name in profile_names:
        if name not in PROFILES:
            raise SystemExit(f"[ERROR] unknown profile {name!r}; choose from {list(PROFILES)}")

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_dir = Path(args.output_dir) if args.output_dir else BENCHMARK_ROOT / stamp
    out_dir.mkdir(parents=True, exist_ok=True)
    BENCHMARK_ROOT.mkdir(parents=True, exist_ok=True)

    all_scores: list[ChapterScore] = []
    artifacts: list[dict[str, Any]] = []

    for ch in range(args.from_chapter, args.to_chapter + 1):
        for pname in profile_names:
            spec = PROFILES[pname]
            print(f"\n[BENCHMARK] profile={pname} chapter={ch} …", flush=True)
            art = run_profile_chapter(
                story=story,
                chapter_number=ch,
                profile=spec,
                ollama_url=args.ollama_url,
                model=args.model,
                translate_model=getattr(args, "translate_model", "") or "",
                polish_model=getattr(args, "polish_model", "") or "",
                chunk_size=args.chunk_size,
                genre=genre,
                out_dir=out_dir,
            )
            artifacts.append(art)
            sc = ChapterScore(**art["score"])
            all_scores.append(sc)
            print(
                f"  done {sc.elapsed_s}s success={sc.success} "
                f"block={sc.blocking_count} soft={sc.soft_voice_hits} tags={sc.llm_tags}",
                flush=True,
            )

    recommendation = _recommendation(all_scores, baseline="spine")
    summary = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "story_id": args.story_id,
        "genre": genre,
        "chapters": list(range(args.from_chapter, args.to_chapter + 1)),
        "profiles": profile_names,
        "scores": [asdict(s) for s in all_scores],
        "recommendation": recommendation,
        "output_dir": str(out_dir),
    }
    summary_path = out_dir / "summary.json"
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    md_lines = [
        f"# Benchmark Phase 0 — {story.get('title')}",
        f"Generated: {summary['generated_at']}",
        f"Chapters: {args.from_chapter}–{args.to_chapter}",
        "",
        "| Profile | Ch | Time(s) | Block | Soft | Rel rough | LLM tags |",
        "|---------|-----|---------|-------|------|-----------|----------|",
    ]
    for s in all_scores:
        md_lines.append(
            f"| {s.profile} | {s.chapter_number} | {s.elapsed_s} | {s.blocking_count} "
            f"| {s.soft_voice_hits} | {s.relation_rough_hits} | {s.llm_tags} |"
        )
    md_lines.extend(["", f"**Recommendation:** `{recommendation.get('verdict')}`", ""])
    for k, v in recommendation.get("profiles", {}).items():
        md_lines.append(f"- **{k}**: {v}")
    (out_dir / "SUMMARY.md").write_text("\n".join(md_lines) + "\n", encoding="utf-8")

    print(f"\n[BENCHMARK] summary → {summary_path}")
    print(f"[BENCHMARK] recommendation: {recommendation.get('verdict')}")
    # Codex: fail the run when any profile/chapter did not succeed
    if not all(s.success for s in all_scores):
        failed = [f"{s.profile}:ch{s.chapter_number}" for s in all_scores if not s.success]
        print(f"[BENCHMARK] FAILED profiles/chapters: {failed}", flush=True)
        return 1
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--story-id", default=DEFAULT_STORY_ID)
    p.add_argument("--ollama-url", default=DEFAULT_OLLAMA)
    p.add_argument("--model", default=DEFAULT_MODEL)
    p.add_argument(
        "--translate-model",
        default="",
        help="Override translate stage (default: --model)",
    )
    p.add_argument(
        "--polish-model",
        default="",
        help="Override polish stage (default: --model). Prefer unload between stages on 16GB GPUs.",
    )
    p.add_argument("--genre", default="")
    p.add_argument("--chunk-size", type=int, default=1800)
    sub = p.add_subparsers(dest="command", required=True)

    pre = sub.add_parser("preflight", help="Check Ollama, char map, chapter raw text")
    pre.add_argument("--from-chapter", type=int, default=30)
    pre.add_argument("--to-chapter", type=int, default=34)

    run = sub.add_parser("run", help="Run profile comparison (dry-run)")
    run.add_argument("--from-chapter", type=int, default=30)
    run.add_argument("--to-chapter", type=int, default=30)
    run.add_argument("--profiles", default="spine,hybrid", help="Comma-separated: fast,spine,rlp,sbp,hybrid,full")
    run.add_argument("--output-dir", default="")
    return p


def main() -> int:
    args = build_parser().parse_args()
    if args.command == "preflight":
        return cmd_preflight(args)
    if args.command == "run":
        return cmd_run(args)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
