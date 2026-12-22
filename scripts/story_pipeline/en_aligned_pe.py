#!/usr/bin/env python3
"""EN-aligned literary post-edit — verify-first (default: no DB write).

Uses EN raw as meaning lock + current VI polished as draft.
Loads Soldier bible_v1 skill/rank locks when present.

Examples:
  # Dry wave (export only)
  viterbox/venv/bin/python scripts/story_pipeline/en_aligned_pe.py \\
    --story-id 0f3e3695-cb82-4e51-bc60-9d766c206f4e \\
    --chapters 12,100 --export-dir /tmp/soldier_en_pe_wave1

  # Apply one chapter only after gates + human skim
  ... --chapters 12 --overwrite --human-approved
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

import requests

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = Path(__file__).resolve().parent
for path in (ROOT, SCRIPT_DIR, ROOT / "story_db"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from soft_edit_pass import (  # noqa: E402
    auto_gate_soft_edit_result,
    export_chapter_preview,
    length_ratio,
    soft_edit_quality_regressions,
    token_edit_ratio,
)
from check_translation_quality import run_full_quality_check  # noqa: E402
from story_db.story_pipeline_db.db import connect  # noqa: E402

SOLDIER_ID = "0f3e3695-cb82-4e51-bc60-9d766c206f4e"
BIBLE_PATH = (
    ROOT
    / "story_data"
    / "seed_glossaries"
    / "story_bound"
    / f"{SOLDIER_ID}.bible_v1.json"
)

SYSTEM = """Bạn là biên tập viên dịch văn học EN→VI (tiểu thuyết quân sự / isekai lính).
Nhiệm vụ: post-edit NHẸ bản Việt dựa trên bản Anh gốc.

Quy tắc cứng:
1) EN là nguồn sự thật về sự kiện, ngôi kể, thoại, cấp bậc, tên riêng.
2) Giữ đủ ý — không bỏ beat, không thêm cốt truyện / nội tâm bịa.
3) Giọng Việt tự nhiên khi đọc; chỉ sửa chỗ cứng/calque/sai nghĩa/sai cấp bậc.
4) Giữ cấu trúc đoạn và dòng thoại (không gộp mất lượt thoại).
5) Cấp bậc theo lock (Sergeant=Trung sĩ, Lieutenant=Thiếu úy, Captain=Đại úy, Major=Thiếu tá…).
6) Tên skill trong ngoặc vuông: nếu DRAFT đã có bản Việt, GIỮ bản Việt — không revert về EN trừ khi VI sai nghĩa rõ.
7) CẤM dùng hắn/nàng/lão trong lời kể.
8) MINIMAL EDIT: giữ ≥80–90% wording của DRAFT. Không viết lại toàn chương. Đổi ít từ khóa nhất có thể.
9) MINIMAL EDIT (quan trọng): giữ ≥85% wording DRAFT. Chỉ sửa 1–4 câu cứng/sai nhất.
10) Chỉ trả về toàn bộ bản VI đã post-edit — không markdown giải thích.
"""

CHUNK_EXTRA = """
Đây là MỘT ĐOẠN (không phải cả chương). Sửa rất nhẹ. Nếu đoạn đã ổn, trả lại gần như nguyên văn DRAFT.
"""


def _load_env_keys() -> None:
    env_path = ROOT / ".env"
    if not env_path.is_file():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        if k in ("GEMINI_API_KEY", "SOFT_EDIT_GEMINI_MODEL", "EN_PE_GEMINI_MODEL"):
            os.environ.setdefault(k, v.strip().strip('"').strip("'"))


def load_bible(story_id: str) -> dict[str, Any]:
    path = (
        ROOT
        / "story_data"
        / "seed_glossaries"
        / "story_bound"
        / f"{story_id}.bible_v1.json"
    )
    if not path.is_file():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def bible_prompt_block(bible: dict[str, Any]) -> str:
    if not bible:
        return ""
    ranks = bible.get("rank_lock") or {}
    skills = bible.get("skill_lock") or {}
    lines = ["## Translation Bible locks"]
    if ranks:
        lines.append("Ranks: " + "; ".join(f"{k}={v}" for k, v in ranks.items()))
    if skills:
        # Keep prompt bounded — top locks only
        items = list(skills.items())[:18]
        lines.append("Skills (prefer VI form):")
        for en, vi in items:
            lines.append(f"- [{en}] → [{vi}]")
    notes = bible.get("rank_notes") or []
    for n in notes[:6]:
        lines.append(f"- {n}")
    pol = bible.get("skill_policy")
    if pol:
        lines.append(f"Skill policy: {pol}")
    return "\n".join(lines)


def call_gemini_en_pe(
    *,
    en: str,
    vi: str,
    bible_block: str,
    timeout: int = 300,
    temperature: float = 0.35,
    chunk_mode: bool = False,
) -> str:
    _load_env_keys()
    key = (os.environ.get("GEMINI_API_KEY") or "").strip()
    if not key:
        raise RuntimeError("GEMINI_API_KEY missing")
    model = (
        os.environ.get("EN_PE_GEMINI_MODEL")
        or os.environ.get("SOFT_EDIT_GEMINI_MODEL")
        or "gemini-3.1-flash-lite"
    ).strip()
    prompt = SYSTEM
    if chunk_mode:
        prompt += "\n" + CHUNK_EXTRA
    if bible_block:
        prompt += "\n\n" + bible_block
    prompt += (
        "\n\n## EN (source of truth)\n"
        + en
        + "\n\n## VI (draft to post-edit)\n"
        + vi
        + "\n\n## VI sau post-edit:\n"
    )
    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{model}:generateContent?key={key}"
    )
    body = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": float(temperature),
            "maxOutputTokens": int(os.environ.get("SOFT_EDIT_GEMINI_MAX_OUT", "16384") or 16384),
            "thinkingConfig": {"thinkingBudget": 0},
        },
    }
    data: dict[str, Any] = {}
    last_err: Exception | None = None
    retries = max(1, int(os.environ.get("SOFT_EDIT_GEMINI_RETRIES", "4") or 4))
    for attempt in range(retries):
        try:
            resp = requests.post(url, json=body, timeout=timeout)
            if resp.status_code in (429, 503):
                wait = min(90, 8 * (2**attempt))
                print(f"[GEMINI] http={resp.status_code} sleep={wait}s", flush=True)
                time.sleep(wait)
                continue
            resp.raise_for_status()
            data = resp.json()
            last_err = None
            break
        except requests.RequestException as exc:
            last_err = RuntimeError(f"Gemini network/HTTP: {type(exc).__name__}")
            time.sleep(min(90, 8 * (2**attempt)))
    if not data:
        raise last_err or RuntimeError("Gemini empty")
    parts = data["candidates"][0]["content"].get("parts") or []
    text = "".join(str(p.get("text") or "") for p in parts if isinstance(p, dict))
    text = re.sub(r"<think>.*?</think>\s*", "", text.strip(), flags=re.I | re.S)
    if not text:
        raise RuntimeError("Gemini returned empty content")
    return text


def skill_revert_hits(before: str, after: str, bible: dict[str, Any]) -> list[str]:
    """Flag when VI-localized skill names disappear and EN forms reappear."""
    skills = bible.get("skill_lock") or {}
    hits: list[str] = []
    for en, vi in skills.items():
        vi_form = f"[{vi}]"
        en_form = f"[{en}]"
        if vi_form in before and vi_form not in after and en_form in after:
            hits.append(en)
    return hits[:8]


def restore_skill_vi_forms(before: str, after: str, bible: dict[str, Any]) -> str:
    """If draft had VI skill tag and candidate reverted to EN tag, put VI back."""
    out = after
    for en, vi in (bible.get("skill_lock") or {}).items():
        vi_form = f"[{vi}]"
        en_form = f"[{en}]"
        if vi_form in before and en_form in out:
            out = out.replace(en_form, vi_form)
    return out


def _split_paras(text: str) -> list[str]:
    return [p.strip() for p in re.split(r"\n{2,}", (text or "").strip()) if p.strip()]


def _pack_chunks(paras: list[str], max_chars: int) -> list[str]:
    chunks: list[str] = []
    buf: list[str] = []
    size = 0
    for p in paras:
        plen = len(p) + 2
        if buf and size + plen > max_chars:
            chunks.append("\n\n".join(buf))
            buf = [p]
            size = plen
        else:
            buf.append(p)
            size += plen
    if buf:
        chunks.append("\n\n".join(buf))
    return chunks


def pair_en_vi_chunks(
    en: str, vi: str, *, max_chars: int = 1400
) -> list[tuple[str, str]]:
    """Pack VI paragraphs into chunks; map EN by proportional char spans."""
    vi_paras = _split_paras(vi)
    en_paras = _split_paras(en)
    if not vi_paras:
        return []
    vi_chunks = _pack_chunks(vi_paras, max_chars)
    if not en_paras:
        return [("", c) for c in vi_chunks]
    en_full = "\n\n".join(en_paras)
    # Proportional windows over EN text by VI chunk length share.
    total_vi = sum(len(c) for c in vi_chunks) or 1
    pairs: list[tuple[str, str]] = []
    cursor = 0
    for i, vc in enumerate(vi_chunks):
        share = len(vc) / total_vi
        take = int(round(len(en_full) * share))
        if i == len(vi_chunks) - 1:
            en_slice = en_full[cursor:]
        else:
            end = min(len(en_full), cursor + max(take, 1))
            # Snap to paragraph boundary when possible.
            snap = en_full.rfind("\n\n", cursor, end + 80)
            if snap > cursor + 40:
                end = snap
            en_slice = en_full[cursor:end].strip()
            cursor = end
            while cursor < len(en_full) and en_full[cursor] in "\n":
                cursor += 1
        pairs.append((en_slice, vc))
    return pairs


def _chunk_has_style_debt(text: str, genre: str) -> bool:
    try:
        from soft_voice import soft_voice_quality_issues

        keys = ("stiff_calque:", "stiff_prose:", "dry_rhythm:", "monologue_misquote:")
        return any(
            i.startswith(keys) for i in soft_voice_quality_issues(text or "", genre=genre)
        )
    except Exception:
        return True  # if detector unavailable, allow PE


def pe_chunked(
    *,
    en: str,
    vi: str,
    bible_block: str,
    bible: dict[str, Any],
    temperature: float,
    delay: float,
    chunk_chars: int,
    chunk_max_edit: float,
    stiff_only: bool = False,
    genre: str = "western_fantasy",
) -> tuple[str, dict[str, Any]]:
    """PE per VI chunk with EN window; keep original chunk if local gates fail."""
    pairs = pair_en_vi_chunks(en, vi, max_chars=chunk_chars)
    outs: list[str] = []
    meta = {
        "chunks": len(pairs),
        "kept": 0,
        "rewrote": 0,
        "skipped_not_stiff": 0,
        "errors": 0,
    }
    for idx, (en_s, vi_s) in enumerate(pairs, start=1):
        if stiff_only and not _chunk_has_style_debt(vi_s, genre):
            outs.append(vi_s)
            meta["skipped_not_stiff"] += 1
            meta["kept"] += 1
            print(f"  [chunk {idx}/{len(pairs)}] SKIP not-stiff", flush=True)
            continue
        try:
            cand = call_gemini_en_pe(
                en=en_s or en[:800],
                vi=vi_s,
                bible_block=bible_block,
                temperature=temperature,
                timeout=180,
                chunk_mode=True,
            )
            cand = restore_skill_vi_forms(vi_s, cand, bible)
            er = token_edit_ratio(vi_s, cand)
            lr = length_ratio(vi_s, cand)
            skill_hits = skill_revert_hits(vi_s, cand, bible)
            pronoun_bad = bool(
                re.search(r"\b[Hh]ắn\b|\b[Nn]àng\b|\b[Ll]ão\b", cand)
                and not re.search(r"\b[Hh]ắn\b|\b[Nn]àng\b|\b[Ll]ão\b", vi_s)
            )
            # Local reject → keep draft chunk
            if (
                er > chunk_max_edit
                or lr < 0.85
                or lr > 1.25
                or skill_hits
                or pronoun_bad
            ):
                outs.append(vi_s)
                meta["kept"] += 1
                print(
                    f"  [chunk {idx}/{len(pairs)}] KEEP er={er:.3f} lr={lr:.3f} "
                    f"skill={skill_hits}",
                    flush=True,
                )
            else:
                outs.append(cand)
                meta["rewrote"] += 1
                print(
                    f"  [chunk {idx}/{len(pairs)}] OK er={er:.3f} lr={lr:.3f}",
                    flush=True,
                )
        except Exception as exc:  # noqa: BLE001
            outs.append(vi_s)
            meta["errors"] += 1
            meta["kept"] += 1
            print(f"  [chunk {idx}/{len(pairs)}] ERR keep: {type(exc).__name__}", flush=True)
        if delay > 0 and idx < len(pairs):
            time.sleep(delay)
    text = "\n\n".join(outs)
    text = restore_skill_vi_forms(vi, text, bible)
    return text, meta


def verify_candidate(
    *,
    en: str,
    before: str,
    after: str,
    bible: dict[str, Any],
    max_edit_ratio: float,
    genre: str,
) -> dict[str, Any]:
    er = token_edit_ratio(before, after)
    lr = length_ratio(before, after)
    lr_en = length_ratio(en, after)
    regress = soft_edit_quality_regressions(before, after, genre=genre)
    b_block, _ = run_full_quality_check(before, genre=genre)
    a_block, _ = run_full_quality_check(after, genre=genre)
    new_block = [x for x in a_block if x not in b_block]
    skill_hits = skill_revert_hits(before, after, bible)
    reasons: list[str] = []
    if regress:
        reasons.append("quality_regression:" + ",".join(regress[:4]))
    if new_block:
        reasons.append("new_blocking:" + "|".join(new_block[:3]))
    if er > max_edit_ratio:
        reasons.append(f"edit_ratio_exceeded:{er:.3f}>{max_edit_ratio}")
    if lr < 0.90:
        reasons.append(f"length_ratio_low:{lr:.3f}")
    if lr_en < 0.70:
        reasons.append(f"length_vs_en_low:{lr_en:.3f}")
    if skill_hits:
        reasons.append("skill_vi_reverted:" + ",".join(skill_hits[:4]))
    status = "ok" if not reasons else "reject"
    result = {
        "status": status,
        "reason": "ok" if not reasons else ";".join(reasons),
        "text": after,
        "edit_ratio": round(er, 4),
        "length_ratio": round(lr, 3),
        "length_ratio_vs_en": round(lr_en, 3),
        "regressions": regress,
        "new_blocking": new_block,
        "skill_vi_reverted": skill_hits,
    }
    result["auto_gate"] = auto_gate_soft_edit_result(result)
    return result


def fetch_chapters(story_id: str, chapters: list[int]) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT c.id::text AS chapter_id, c.chapter_number,
                   coalesce(c.raw_text_content,'') AS en,
                   coalesce(c.polished_text_content,'') AS vi
            FROM chapters c
            WHERE c.story_id = %s::uuid
              AND c.chapter_number = ANY(%s)
            ORDER BY c.chapter_number
            """,
            (story_id, chapters),
        ).fetchall()
    return [dict(r) for r in rows]


def main() -> int:
    _load_env_keys()
    if not os.environ.get("STORY_DATABASE_URL"):
        os.environ["STORY_DATABASE_URL"] = (
            "postgresql://betterbox:betterbox@127.0.0.1:54329/betterbox_story"
        )
    # Prefer localhost over docker DNS when running on host.
    url = os.environ["STORY_DATABASE_URL"]
    if "host.docker.internal" in url:
        os.environ["STORY_DATABASE_URL"] = url.replace(
            "host.docker.internal", "127.0.0.1"
        )

    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--story-id", required=True)
    ap.add_argument("--chapters", required=True, help="Comma list, e.g. 12,100,148")
    ap.add_argument("--export-dir", default="")
    ap.add_argument("--max-edit-ratio", type=float, default=0.22)
    ap.add_argument("--genre", default="western_fantasy")
    ap.add_argument("--temperature", type=float, default=0.35)
    ap.add_argument("--delay", type=float, default=5.0, help="Seconds between Gemini calls")
    ap.add_argument(
        "--mode",
        choices=("chapter", "chunked"),
        default="chapter",
        help="chunked = PE per paragraph pack (safer for long chapters).",
    )
    ap.add_argument("--chunk-chars", type=int, default=1400)
    ap.add_argument(
        "--chunk-max-edit",
        type=float,
        default=0.30,
        help="Per-chunk edit ceiling; over → keep original chunk.",
    )
    ap.add_argument(
        "--stiff-only",
        action="store_true",
        help="With --mode chunked: only PE chunks that soft-voice flags as stiff.",
    )
    ap.add_argument("--overwrite", action="store_true")
    ap.add_argument(
        "--human-approved",
        action="store_true",
        help="Required with --overwrite (explicit sign-off).",
    )
    ap.add_argument("--dry-run", action="store_true", default=False)
    args = ap.parse_args()

    chapters = [int(x.strip()) for x in args.chapters.split(",") if x.strip()]
    bible = load_bible(args.story_id)
    bible_block = bible_prompt_block(bible)
    export_dir = Path(args.export_dir).expanduser() if args.export_dir else Path(
        f"/tmp/soldier_en_pe_{time.strftime('%Y%m%d_%H%M%S')}"
    )
    export_dir.mkdir(parents=True, exist_ok=True)

    write = bool(args.overwrite) and not args.dry_run and bool(args.human_approved)
    if args.overwrite and not args.human_approved:
        print("[REFUSE] --overwrite requires --human-approved (verify-first).", flush=True)
        return 2

    rows = fetch_chapters(args.story_id, chapters)
    summary: dict[str, Any] = {
        "story_id": args.story_id,
        "export_dir": str(export_dir),
        "bible_version": bible.get("version"),
        "mode": args.mode,
        "write": write,
        "chapters": {},
    }
    print(
        f"[EN_PE] mode={args.mode} export={export_dir} write={write} "
        f"bible={bible.get('version')}",
        flush=True,
    )

    for row in rows:
        ch = int(row["chapter_number"])
        en, vi = row["en"], row["vi"]
        cid = row["chapter_id"]
        print(f"\n=== ch{ch} EN={len(en)} VI={len(vi)} ===", flush=True)
        t0 = time.time()
        chunk_meta: dict[str, Any] = {}
        try:
            if args.mode == "chunked":
                cand, chunk_meta = pe_chunked(
                    en=en,
                    vi=vi,
                    bible_block=bible_block,
                    bible=bible,
                    temperature=args.temperature,
                    delay=args.delay,
                    chunk_chars=args.chunk_chars,
                    chunk_max_edit=args.chunk_max_edit,
                    stiff_only=bool(args.stiff_only),
                    genre=args.genre,
                )
            else:
                cand = call_gemini_en_pe(
                    en=en, vi=vi, bible_block=bible_block, temperature=args.temperature
                )
                cand = restore_skill_vi_forms(vi, cand, bible)
            err = None
        except Exception as exc:  # noqa: BLE001
            cand, err = "", f"{type(exc).__name__}:{exc}"
        elapsed = round(time.time() - t0, 1)
        if not cand:
            entry = {"status": "error", "error": err, "elapsed_s": elapsed}
            summary["chapters"][str(ch)] = entry
            print("[ERROR]", err, flush=True)
            if args.mode != "chunked":
                time.sleep(args.delay)
            continue

        result = verify_candidate(
            en=en,
            before=vi,
            after=cand,
            bible=bible,
            max_edit_ratio=args.max_edit_ratio,
            genre=args.genre,
        )
        result["elapsed_s"] = elapsed
        result["chapter_id"] = cid
        result["mode"] = args.mode
        if chunk_meta:
            result["chunk_meta"] = chunk_meta
        result["before_sha256"] = hashlib.sha256(vi.encode()).hexdigest()
        result["after_sha256"] = hashlib.sha256(cand.encode()).hexdigest()
        export_chapter_preview(
            export_dir,
            chapter_number=ch,
            before=vi,
            after=cand,
            stats={k: v for k, v in result.items() if k != "text"},
        )
        (export_dir / f"ch{ch:04d}" / "en.txt").write_text(en, encoding="utf-8")

        db_written = False
        if write and result["status"] == "ok" and result["auto_gate"].get("write_ok"):
            from story_pipeline_db.repository import update_chapter_polished_if_unchanged

            row_u = update_chapter_polished_if_unchanged(
                cid,
                expected_polished_text=vi,
                polished_text_content=cand,
                clear_audio=True,
            )
            db_written = row_u is not None
            print(f"[WRITE] ch{ch} {'ok' if db_written else 'stale'}", flush=True)
        elif result["status"] == "ok":
            print(f"[HOLD] ch{ch} gates ok — not written (verify/human)", flush=True)
        else:
            print(f"[REJECT] ch{ch} {result.get('reason')}", flush=True)

        result["db_written"] = db_written
        summary["chapters"][str(ch)] = {k: v for k, v in result.items() if k != "text"}
        print(
            f"ch{ch}: status={result['status']} er={result['edit_ratio']} "
            f"lr={result['length_ratio']} skill_rev={result.get('skill_vi_reverted')} {elapsed}s",
            flush=True,
        )
        if args.mode != "chunked":
            time.sleep(max(0.0, args.delay))

    (export_dir / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print("\n[SUMMARY]", export_dir / "summary.json", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
