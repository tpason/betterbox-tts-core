#!/usr/bin/env python3
"""Windowed novel translate/polish with persisted objective + ship-killer gates.

Codex-absorbed design (Soldier go-live / pre-TTS 2026-09-25):
- Candidates from DB (missing or objective-dirty), not JSONL
- After each child run: re-read DB (+ raw source) → saved_clean|saved_dirty|…
- Objective blockers include structure_drift:dialogue_lines vs source (bulk_objective_gate)
- Remake only when not saved_clean; shared budget = 1 remake per chapter
- Never enqueue audio; preflight blocks if audio jobs pending/running for story
- JSONL is append-only telemetry only
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, Protocol

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from bulk_objective_gate import evaluate_bulk_objective  # noqa: E402
from novel_translation.ship_killers import (  # noqa: E402
    POLICY_VERSION,
    QualityContext,
    build_quality_context,
)
from novel_translation.story_contract import load_story_contract_file  # noqa: E402

POLISHED_MIN = 50
OUTCOME_SAVED_CLEAN = "saved_clean"
OUTCOME_SAVED_DIRTY = "saved_dirty"
OUTCOME_NOT_SAVED = "not_saved"
OUTCOME_PROCESS_ERROR = "process_error"


@dataclass
class ChapterSnap:
    chapter_number: int
    chapter_id: str
    polished: str
    polished_at: str | None = None
    is_audio: bool = False
    is_polished: bool = False
    raw: str = ""
    source_language: str = "en"


@dataclass
class AttemptRecord:
    ch: int
    attempt: int
    child_exit: int | None
    outcome: str
    ship: list[str] = field(default_factory=list)
    policy_version: str = POLICY_VERSION
    ts: str = ""
    window_id: int = 0
    note: str = ""


class ChapterStore(Protocol):
    def fetch(self, ch: int) -> ChapterSnap | None: ...
    def list_numbers(self, from_chapter: int, to_chapter: int) -> list[int]: ...
    def active_audio_jobs(self, from_chapter: int, to_chapter: int) -> list[str]: ...


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def load_quality_context(
    story_id: str,
    genre: str = "",
    *,
    require_contract: bool = False,
) -> QualityContext:
    contract = load_story_contract_file(story_id)
    if require_contract:
        if contract is None:
            raise SystemExit(
                f"[STOP] require_contract: no contract file for story_id={story_id}"
            )
        cid = str(getattr(contract, "story_id", "") or "").strip()
        if cid and cid != story_id:
            raise SystemExit(
                f"[STOP] contract story_id mismatch file={cid} want={story_id}"
            )
        narr = [
            str(x).strip()
            for x in (getattr(contract, "forbidden_narrator", None) or [])
            if str(x).strip()
        ]
        if not narr:
            raise SystemExit(
                f"[STOP] require_contract: forbidden_narrator empty for story_id={story_id}"
            )
    return build_quality_context(story_id=story_id, genre=genre, contract=contract)


def ship_codes(
    text: str,
    qctx: QualityContext,
    *,
    source: str = "",
    source_language: str = "en",
) -> list[str]:
    """Objective (+ ship) codes for polished text; source enables dialogue completeness."""
    return evaluate_bulk_objective(
        text or "",
        source or "",
        source_language=source_language or "en",
        qctx=qctx,
        genre=str(getattr(qctx, "genre", "") or ""),
    )


def snap_objective_codes(snap: ChapterSnap, qctx: QualityContext) -> list[str]:
    return ship_codes(
        snap.polished,
        qctx,
        source=snap.raw or "",
        source_language=snap.source_language or "en",
    )


def classify_outcome(
    after: ChapterSnap | None,
    qctx: QualityContext,
    *,
    crashed: bool = False,
) -> tuple[str, list[str]]:
    """Classify persisted state after a child run. Exit code is ignored (Codex #3)."""
    if crashed or after is None:
        return OUTCOME_PROCESS_ERROR, []
    # Authoritative DB flag — stale polished text must not count as saved (Codex #5).
    if not after.is_polished:
        return OUTCOME_NOT_SAVED, []
    pol = (after.polished or "").strip()
    if not pol or len(pol) <= POLISHED_MIN:
        return OUTCOME_NOT_SAVED, []
    codes = snap_objective_codes(after, qctx)
    if codes:
        return OUTCOME_SAVED_DIRTY, codes
    return OUTCOME_SAVED_CLEAN, []


def candidate_from_snap(snap: ChapterSnap, qctx: QualityContext) -> bool:
    if not snap.is_polished:
        return True
    pol = (snap.polished or "").strip()
    if not pol or len(pol) <= POLISHED_MIN:
        return True
    return bool(snap_objective_codes(snap, qctx))


def lang_allowed(snap: ChapterSnap, cfg: "GatedConfig") -> tuple[bool, str]:
    """Return (ok, reason). Empty raw / wrong language → not ok for fleet translate."""
    lang = _norm_lang(snap.source_language or "en")
    if cfg.require_raw_text and not (snap.raw or "").strip():
        return False, "empty_raw"
    if cfg.require_raw_langs and lang not in cfg.require_raw_langs:
        return False, f"raw_lang={lang} not in {cfg.require_raw_langs}"
    if cfg.exclude_raw_langs and lang in cfg.exclude_raw_langs:
        return False, f"raw_lang={lang} excluded"
    return True, ""


class DbChapterStore:
    def __init__(self, story_id: str) -> None:
        self.story_id = story_id

    def _connect(self):
        import psycopg

        url = os.environ.get(
            "STORY_DATABASE_URL",
            "postgresql://betterbox:betterbox@127.0.0.1:54329/betterbox_story",
        )
        return psycopg.connect(url)

    def fetch(self, ch: int) -> ChapterSnap | None:
        with self._connect() as c, c.cursor() as cur:
            cur.execute(
                """
                SELECT id::text, coalesce(polished_text_content,''), polished_at::text,
                       coalesce(is_audio_generated,false), coalesce(is_polished,false),
                       coalesce(raw_text_content,''),
                       coalesce(nullif(raw_language,''), 'en')
                FROM chapters WHERE story_id=%s AND chapter_number=%s
                """,
                (self.story_id, ch),
            )
            row = cur.fetchone()
        if not row:
            return None
        return ChapterSnap(
            ch,
            row[0],
            row[1] or "",
            row[2],
            bool(row[3]),
            bool(row[4]),
            raw=row[5] or "",
            source_language=(row[6] or "en").strip() or "en",
        )

    def list_numbers(self, from_chapter: int, to_chapter: int) -> list[int]:
        with self._connect() as c, c.cursor() as cur:
            cur.execute(
                """
                SELECT chapter_number FROM chapters WHERE story_id=%s
                  AND (%s=0 OR chapter_number >= %s)
                  AND (%s=0 OR chapter_number <= %s)
                ORDER BY chapter_number
                """,
                (self.story_id, from_chapter, from_chapter, to_chapter, to_chapter),
            )
            return [int(r[0]) for r in cur.fetchall()]

    def active_audio_jobs(self, from_chapter: int, to_chapter: int) -> list[str]:
        with self._connect() as c, c.cursor() as cur:
            cur.execute(
                """
                SELECT j.status, coalesce(c.chapter_number, (j.payload->>'chapter_number')::int)
                FROM story_jobs j
                LEFT JOIN chapters c ON c.id = j.chapter_id
                WHERE j.story_id=%s
                  AND j.job_type IN ('audio_chapter','audio_chapter_segments')
                  AND j.status IN ('pending','running')
                """,
                (self.story_id,),
            )
            rows = cur.fetchall()
        bad: list[str] = []
        for status, ch in rows:
            ch_n = int(ch or 0)
            if from_chapter and ch_n and ch_n < from_chapter:
                continue
            if to_chapter and ch_n and ch_n > to_chapter:
                continue
            bad.append(f"audio_job status={status} ch={ch_n}")
        return bad


def list_candidates(store: ChapterStore, qctx: QualityContext, cfg: "GatedConfig") -> list[int]:
    out: list[int] = []
    skipped = 0
    for ch in store.list_numbers(cfg.from_chapter, cfg.to_chapter):
        snap = store.fetch(ch)
        if snap is None:
            continue
        ok_lang, reason = lang_allowed(snap, cfg)
        if not ok_lang:
            skipped += 1
            print(
                f"[{_now()}] ch{ch} SKIP_LANG {reason}",
                flush=True,
            )
            continue
        if candidate_from_snap(snap, qctx):
            out.append(ch)
    if skipped:
        print(
            f"[{_now()}] lang_filter skipped={skipped} "
            f"require={cfg.require_raw_langs or '-'} exclude={cfg.exclude_raw_langs or '-'}",
            flush=True,
        )
    if cfg.max_chapters > 0:
        out = out[: cfg.max_chapters]
    return out


def append_progress(path: Path, rec: AttemptRecord) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "ts": rec.ts or _now(),
        "ch": rec.ch,
        "attempt": rec.attempt,
        "child_exit": rec.child_exit,
        "outcome": rec.outcome,
        "ship": rec.ship,
        "policy_version": rec.policy_version,
        "window_id": rec.window_id,
        "note": rec.note,
    }
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(payload, ensure_ascii=False) + "\n")


def default_run_chapter(
    story_id: str,
    ch: int,
    *,
    model: str,
    ollama_url: str,
    translate_model: str = "",
    polish_model: str = "",
    profile: str = "",
    chunk_size: int = 0,
) -> int:
    from novel_translation.spine_profile import (
        DEFAULT_FLEET_PROFILE,
        normalize_profile_name,
    )

    cmd = [
        sys.executable,
        str(SCRIPT_DIR / "run_novel_translation.py"),
        "--story-id",
        story_id,
        "--chapter",
        str(ch),
        "--model",
        model,
        "--ollama-url",
        ollama_url,
        "--save",
        "-v",
    ]
    if (translate_model or "").strip():
        cmd.extend(["--translate-model", translate_model.strip()])
    if (polish_model or "").strip():
        cmd.extend(["--polish-model", polish_model.strip()])
    # Fleet default = fast; ship lane passes --profile sbp / NOVEL_PIPELINE_PROFILE.
    prof = normalize_profile_name(
        profile
        or os.environ.get("NOVEL_PIPELINE_PROFILE")
        or DEFAULT_FLEET_PROFILE
    )
    cmd.extend(["--profile", prof])
    if chunk_size > 0:
        cmd.extend(["--chunk-size", str(chunk_size)])
    elif (os.environ.get("NOVEL_CHUNK_SIZE") or "").strip():
        cmd.extend(["--chunk-size", os.environ["NOVEL_CHUNK_SIZE"].strip()])
    from novel_translation.spine_profile import named_profile_env

    env = os.environ.copy()
    for k, v in named_profile_env(prof).items():
        env[k] = v
    env["NOVEL_PIPELINE_PROFILE"] = prof
    py_path = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f".:{SCRIPT_DIR}:story_db" + (f":{py_path}" if py_path else "")
    print(f"[gated] profile={prof} ch={ch}", flush=True)
    proc = subprocess.run(cmd, cwd=str(ROOT), env=env)
    return int(proc.returncode)


def _norm_lang(value: str) -> str:
    raw = (value or "").strip().lower()
    aliases = {
        "vn": "vi",
        "vietnamese": "vi",
        "english": "en",
        "chinese": "zh",
        "cn": "zh",
        "kr": "ko",
        "korean": "ko",
        "japanese": "ja",
        "jp": "ja",
    }
    return aliases.get(raw, raw)


def parse_lang_csv(value: str) -> tuple[str, ...]:
    """Comma/space-separated language codes → normalized unique tuple."""
    out: list[str] = []
    seen: set[str] = set()
    for part in re.split(r"[\s,]+", (value or "").strip()):
        code = _norm_lang(part)
        if not code or code in seen:
            continue
        seen.add(code)
        out.append(code)
    return tuple(out)


@dataclass
class GatedConfig:
    story_id: str
    window: int = 5
    max_remake: int = 1
    from_chapter: int = 0
    to_chapter: int = 0
    max_chapters: int = 0
    model: str = "qwen3:14b"
    translate_model: str = ""
    polish_model: str = ""
    ollama_url: str = "http://127.0.0.1:11434"
    progress_jsonl: Path = Path("/tmp/novel_bulk_gated_progress.jsonl")
    genre: str = ""
    allow_audio_jobs: bool = False
    require_contract: bool = False
    set_audio_hold: bool = True
    # Local fleet: only translate chapters whose raw_language is in this set.
    # Empty = no filter (legacy). Production EN fleet should pass ("en",) or env.
    require_raw_langs: tuple[str, ...] = ()
    # Always skip these langs even when require_raw_langs empty (default: vi).
    exclude_raw_langs: tuple[str, ...] = ("vi",)
    require_raw_text: bool = True
    plan_only: bool = False
    # Pipeline profile: fast (fleet default) | spine | sbp (ship) | rlp | full
    profile: str = ""
    chunk_size: int = 0


def _run_one(
    *,
    store: ChapterStore,
    runner: Callable[[str, int], int],
    cfg: GatedConfig,
    qctx: QualityContext,
    ch: int,
    attempt: int,
    window_id: int,
    note: str = "",
) -> tuple[str, list[str], int | None]:
    print(f"[{_now()}] ch{ch} attempt={attempt} {note} BEGIN", flush=True)
    t0 = time.time()
    crashed = False
    child_exit: int | None
    try:
        child_exit = int(runner(cfg.story_id, ch))
    except Exception as exc:  # noqa: BLE001
        print(f"[{_now()}] ch{ch} process_error: {exc}", flush=True)
        child_exit = None
        crashed = True
    after = store.fetch(ch)
    outcome, codes = classify_outcome(after, qctx, crashed=crashed)
    print(
        f"[{_now()}] ch{ch} END exit={child_exit} outcome={outcome} "
        f"ship={codes} wall={time.time()-t0:.0f}s",
        flush=True,
    )
    append_progress(
        cfg.progress_jsonl,
        AttemptRecord(
            ch=ch,
            attempt=attempt,
            child_exit=child_exit,
            outcome=outcome,
            ship=codes,
            window_id=window_id,
            note=note,
            ts=_now(),
        ),
    )
    if outcome == OUTCOME_SAVED_CLEAN and os.environ.get("AUTO_MOP_AFTER_SAVE", "0") == "1":
        try:
            from mop_soldier_glossary import STORY_ID as MOP_SID
            from mop_soldier_glossary import mop_chapter_by_number

            if cfg.story_id == MOP_SID or os.environ.get("AUTO_MOP_ANY_STORY") == "1":
                tags = mop_chapter_by_number(cfg.story_id, ch)
                if tags:
                    print(f"[{_now()}] ch{ch} auto_mop {tags}", flush=True)
                else:
                    print(f"[{_now()}] ch{ch} auto_mop clean", flush=True)
        except Exception as exc:  # noqa: BLE001
            print(f"[{_now()}] ch{ch} auto_mop WARN: {exc}", flush=True)
    return outcome, codes, child_exit


def run_gated(
    cfg: GatedConfig,
    *,
    store: ChapterStore | None = None,
    run_chapter: Callable[[str, int], int] | None = None,
    qctx: QualityContext | None = None,
) -> int:
    """Returns 0 if all candidates finished clean, 1 on STOP/exhaustion."""
    st: ChapterStore = store or DbChapterStore(cfg.story_id)
    runner = run_chapter or (
        lambda sid, ch: default_run_chapter(
            sid,
            ch,
            model=cfg.model,
            ollama_url=cfg.ollama_url,
            translate_model=cfg.translate_model,
            polish_model=cfg.polish_model,
            profile=cfg.profile,
            chunk_size=cfg.chunk_size,
        )
    )
    ctx = qctx or load_quality_context(
        cfg.story_id, cfg.genre, require_contract=cfg.require_contract
    )

    hold_on = False
    release_hold = False
    if cfg.set_audio_hold and store is None:
        try:
            from story_db.story_pipeline_db.repository import set_story_audio_hold

            set_story_audio_hold(cfg.story_id, hold=True, reason="gated_bulk")
            hold_on = True
            print(f"[{_now()}] audio_hold ON story={cfg.story_id}", flush=True)
        except Exception as exc:  # noqa: BLE001
            print(f"[STOP] cannot set audio_hold: {exc}", flush=True)
            return 1

    rc = 1
    try:
        rc = _run_gated_body(cfg, st=st, runner=runner, ctx=ctx)
        # Codex #3: only release hold on full success; P3 (pre_audio) owns final release
        # for production TTS. Keep hold after successful bulk so audio cannot enqueue early.
        # Tests / --no-audio-hold skip this path. Env BULK_RELEASE_AUDIO_HOLD=1 opts in.
        if rc == 0 and os.environ.get("BULK_RELEASE_AUDIO_HOLD", "").strip() in {
            "1",
            "true",
            "yes",
            "on",
        }:
            release_hold = True
        return rc
    finally:
        if hold_on and release_hold:
            try:
                from story_db.story_pipeline_db.repository import set_story_audio_hold

                set_story_audio_hold(cfg.story_id, hold=False)
                print(f"[{_now()}] audio_hold OFF story={cfg.story_id}", flush=True)
            except Exception as exc:  # noqa: BLE001
                print(f"[WARN] audio_hold release failed: {exc}", flush=True)
        elif hold_on:
            print(
                f"[{_now()}] audio_hold KEPT story={cfg.story_id} rc={rc} "
                f"(release via pre_audio / BULK_RELEASE_AUDIO_HOLD=1)",
                flush=True,
            )


def _run_gated_body(
    cfg: GatedConfig,
    *,
    st: ChapterStore,
    runner: Callable[[str, int], int],
    ctx: QualityContext,
) -> int:
    if not cfg.allow_audio_jobs:
        blockers = st.active_audio_jobs(cfg.from_chapter, cfg.to_chapter)
        if blockers:
            print(f"[STOP] audio jobs active — pause workers/enqueue first: {blockers}")
            return 1

    candidates = list_candidates(st, ctx, cfg)
    try:
        from quality_gate_policy import gate_mode

        _gm = gate_mode()
    except ImportError:
        _gm = "strict"
    print(
        f"[{_now()}] gated start story={cfg.story_id} candidates={len(candidates)} "
        f"window={cfg.window} max_remake={cfg.max_remake} gate_mode={_gm} "
        f"require_raw_langs={cfg.require_raw_langs or '-'} "
        f"exclude_raw_langs={cfg.exclude_raw_langs or '-'}",
        flush=True,
    )
    if cfg.plan_only:
        print(
            f"[{_now()}] PLAN candidates={candidates[:50]}"
            + ("…" if len(candidates) > 50 else ""),
            flush=True,
        )
        return 0
    if not candidates:
        print(f"[{_now()}] nothing to do", flush=True)
        return 0

    remakes_used: dict[int, int] = {}
    window_id = 0
    i = 0
    while i < len(candidates):
        window = candidates[i : i + cfg.window]
        window_id += 1
        print(f"[{_now()}] === window {window_id} chapters={window} ===", flush=True)

        for ch in window:
            if not cfg.allow_audio_jobs:
                blockers = st.active_audio_jobs(cfg.from_chapter, cfg.to_chapter)
                if blockers:
                    print(f"[STOP] audio jobs appeared mid-run: {blockers}", flush=True)
                    return 1

            snap = st.fetch(ch)
            if snap and not candidate_from_snap(snap, ctx):
                print(f"[{_now()}] ch{ch} SKIP already saved_clean", flush=True)
                append_progress(
                    cfg.progress_jsonl,
                    AttemptRecord(
                        ch=ch,
                        attempt=0,
                        child_exit=None,
                        outcome=OUTCOME_SAVED_CLEAN,
                        window_id=window_id,
                        note="skip_already_clean",
                        ts=_now(),
                    ),
                )
                continue

            attempt = 0
            while True:
                attempt += 1
                outcome, codes, _ = _run_one(
                    store=st,
                    runner=runner,
                    cfg=cfg,
                    qctx=ctx,
                    ch=ch,
                    attempt=attempt,
                    window_id=window_id,
                )
                if outcome == OUTCOME_SAVED_CLEAN:
                    break
                used = remakes_used.get(ch, 0)
                if used >= cfg.max_remake:
                    print(
                        f"[{_now()}] STOP ch{ch} exhausted remake outcome={outcome} ship={codes}",
                        flush=True,
                    )
                    return 1
                remakes_used[ch] = used + 1
                print(f"[{_now()}] ch{ch} remake ({outcome}) used={remakes_used[ch]}", flush=True)

        dirty: list[tuple[int, list[str]]] = []
        for ch in window:
            snap = st.fetch(ch)
            if snap is None or not (snap.polished or "").strip():
                dirty.append((ch, ["not_saved"]))
                continue
            codes = snap_objective_codes(snap, ctx)
            if codes:
                dirty.append((ch, codes))
        if dirty:
            print(f"[{_now()}] window {window_id} dirty={dirty}", flush=True)
            for ch, codes in dirty:
                used = remakes_used.get(ch, 0)
                if used >= cfg.max_remake:
                    print(
                        f"[{_now()}] STOP ch{ch} dirty after budget ship={codes}",
                        flush=True,
                    )
                    return 1
                remakes_used[ch] = used + 1
                outcome, new_codes, _ = _run_one(
                    store=st,
                    runner=runner,
                    cfg=cfg,
                    qctx=ctx,
                    ch=ch,
                    attempt=used + 2,
                    window_id=window_id,
                    note="window_remake",
                )
                if outcome != OUTCOME_SAVED_CLEAN:
                    print(
                        f"[{_now()}] STOP window residual ch{ch} "
                        f"outcome={outcome} ship={new_codes}",
                        flush=True,
                    )
                    return 1
            for ch in window:
                snap = st.fetch(ch)
                if snap is None or snap_objective_codes(snap, ctx):
                    print(f"[{_now()}] STOP window re-scan failed ch{ch}", flush=True)
                    return 1

        print(f"[{_now()}] window {window_id} PASSED objective_gate", flush=True)
        i += cfg.window

    print(f"[{_now()}] gated done all candidates clean", flush=True)
    return 0


def main() -> None:
    p = argparse.ArgumentParser(description="Gated novel bulk translate/polish")
    p.add_argument("--story-id", required=True)
    p.add_argument("--window", type=int, default=5)
    p.add_argument("--max-remake", type=int, default=1)
    p.add_argument("--from-chapter", type=int, default=0)
    p.add_argument("--to-chapter", type=int, default=0)
    p.add_argument("--max-chapters", type=int, default=0)
    p.add_argument("--model", default="qwen3:14b")
    p.add_argument("--translate-model", default="", help="Optional translate stage override")
    p.add_argument("--polish-model", default="", help="Optional polish stage override")
    p.add_argument(
        "--ollama-url",
        default=os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434"),
    )
    p.add_argument("--progress-jsonl", default="/tmp/novel_bulk_gated_progress.jsonl")
    p.add_argument("--genre", default="")
    p.add_argument(
        "--allow-audio-jobs",
        action="store_true",
        help="Skip audio-job preflight (dangerous; for tests only)",
    )
    p.add_argument(
        "--require-contract",
        action="store_true",
        help="Fail if story contract / forbidden_narrator missing",
    )
    p.add_argument(
        "--no-audio-hold",
        action="store_true",
        help="Do not set stories.metadata.audio_hold (not recommended)",
    )
    p.add_argument(
        "--require-raw-lang",
        default=os.environ.get("GATED_REQUIRE_RAW_LANG", ""),
        help="Only process chapters with these raw_language codes "
        "(comma-separated). Env: GATED_REQUIRE_RAW_LANG. "
        "Local EN fleet: pass en",
    )
    p.add_argument(
        "--exclude-raw-lang",
        default=os.environ.get("GATED_EXCLUDE_RAW_LANG", "vi"),
        help="Skip these raw_language codes (default: vi). "
        "Env: GATED_EXCLUDE_RAW_LANG. Pass empty to disable.",
    )
    p.add_argument(
        "--allow-empty-raw",
        action="store_true",
        help="Do not skip chapters with empty raw_text_content (not recommended)",
    )
    p.add_argument(
        "--plan",
        action="store_true",
        help="List candidates after lang/quality filter; do not run translate",
    )
    p.add_argument(
        "--profile",
        default=os.environ.get("NOVEL_PIPELINE_PROFILE", "fast"),
        help="Pipeline profile: fast (fleet default), spine, sbp (ship), rlp, full. "
        "Env: NOVEL_PIPELINE_PROFILE",
    )
    p.add_argument(
        "--chunk-size",
        type=int,
        default=int(os.environ.get("NOVEL_CHUNK_SIZE", "0") or 0),
        help="Override segment chunk size (0 = run_novel_translation default / env). "
        "Env: NOVEL_CHUNK_SIZE",
    )
    args = p.parse_args()
    require_langs = parse_lang_csv(args.require_raw_lang)
    # Wide local fleet: refuse to run without an explicit raw-language allowlist.
    if (
        os.environ.get("GATED_FLEET_STRICT", "").strip().lower()
        in {"1", "true", "yes", "on"}
        and not require_langs
        and not args.plan
    ):
        raise SystemExit(
            "[STOP] GATED_FLEET_STRICT=1 requires --require-raw-lang "
            "(e.g. en) or GATED_REQUIRE_RAW_LANG"
        )
    cfg = GatedConfig(
        story_id=args.story_id,
        window=max(1, args.window),
        max_remake=max(0, args.max_remake),
        from_chapter=args.from_chapter,
        to_chapter=args.to_chapter,
        max_chapters=args.max_chapters,
        model=args.model,
        translate_model=args.translate_model,
        polish_model=args.polish_model,
        ollama_url=args.ollama_url,
        progress_jsonl=Path(args.progress_jsonl),
        genre=args.genre,
        allow_audio_jobs=bool(args.allow_audio_jobs),
        require_contract=bool(args.require_contract),
        set_audio_hold=not bool(args.no_audio_hold),
        require_raw_langs=require_langs,
        exclude_raw_langs=parse_lang_csv(args.exclude_raw_lang),
        require_raw_text=not bool(args.allow_empty_raw),
        plan_only=bool(args.plan),
        profile=str(args.profile or ""),
        chunk_size=int(args.chunk_size or 0),
    )
    raise SystemExit(run_gated(cfg))


if __name__ == "__main__":
    main()
