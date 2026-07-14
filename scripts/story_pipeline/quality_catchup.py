#!/usr/bin/env python3
"""Persist quality learnings so translate/polish improves over time (catchup loop).

When the pipeline detects or fixes quality issues, record them in
``story_data/story_memory/<story>/quality_catchup.json``. Future runs merge
replacements into story memory and inject top recurring rules into prompts.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from check_translation_quality import issue_to_repair_hint
from story_memory import (
    DEFAULT_MEMORY_ROOT,
    find_story_memory_dir,
    is_overbroad_glossary_surface,
)

CATCHUP_VERSION = 1
_MAX_PROMPT_RULES = int(os.environ.get("QUALITY_CATCHUP_MAX_RULES", "12"))
_MAX_REPLACEMENTS = int(os.environ.get("QUALITY_CATCHUP_MAX_REPLACEMENTS", "80"))

# Genre-specific surfaces we always want as replacements once seen.
_GENRE_REGISTER_REPLACEMENTS: dict[str, dict[str, str]] = {
    "western_fantasy": {
        "ngươi": "mày",
        "Ngươi": "Mày",
        "mi": "mày",
        "Mi": "Mày",
        "bổn tọa": "ta",
        "lão tử": "ta",
    },
    "do_thi": {
        "ngươi": "mày",
        "Ngươi": "Mày",
        "mi": "mày",
    },
}

_TERM_DRIFT_RE = re.compile(
    r"`([^`]+)`\s*(?:\([^)]*(?:→|->|nên là|:)\s*([^`)]+)\)|(?:→|->|nên là|:)\s*([^`\)\s][^`\)]+))",
    re.IGNORECASE,
)


def parse_term_drift(issue: str) -> tuple[str, str] | None:
    m = _TERM_DRIFT_RE.search(issue)
    if not m:
        return None
    wrong = m.group(1).strip()
    correct = (m.group(2) or m.group(3) or "").strip().strip("`").strip()
    if wrong and correct and wrong != correct:
        return wrong, correct
    return None


_REGRESSION_TERMS = frozenset({"hồi quy", "người hồi quy"})
_REINCARNATION_TERMS = frozenset({"trọng sinh", "người trọng sinh"})


def _norm_term(value: str) -> str:
    return (value or "").strip().lower()


def is_contradictory_replacement(wrong: str, correct: str, existing: dict[str, str] | None = None) -> bool:
    """Block learn-loop mappings that reverse regression ↔ reincarnation canon."""
    existing = existing or {}
    if existing.get(correct) == wrong:
        return True
    wn, cn = _norm_term(wrong), _norm_term(correct)
    # Never teach Hồi Quy → Trọng Sinh (wrong for regressor tales).
    if wn in _REGRESSION_TERMS and cn in _REINCARNATION_TERMS:
        return True
    return False


def prune_contradictory_replacements(store: CatchupStore) -> int:
    """Drop poisoned catchup pairs (e.g. Hồi Quy → Trọng Sinh)."""
    drop = [
        wrong
        for wrong, correct in store.replacements.items()
        if is_contradictory_replacement(wrong, correct, store.replacements)
    ]
    for wrong in drop:
        store.replacements.pop(wrong, None)
    return len(drop)


@dataclass
class CatchupStore:
    story_id: str = ""
    path: Path | None = None
    replacements: dict[str, str] = field(default_factory=dict)
    prompt_rules: list[dict[str, Any]] = field(default_factory=list)

    def bump_rule(self, rule: str, issue_code: str, chapter_number: int) -> None:
        rule = (rule or "").strip()
        if not rule:
            return
        for item in self.prompt_rules:
            if item.get("rule") == rule:
                item["hits"] = int(item.get("hits") or 0) + 1
                item["last_chapter"] = chapter_number
                codes = set(item.get("issue_codes") or [])
                codes.add(issue_code)
                item["issue_codes"] = sorted(codes)[:8]
                return
        self.prompt_rules.append(
            {
                "rule": rule,
                "hits": 1,
                "last_chapter": chapter_number,
                "issue_codes": [issue_code],
            }
        )

    def add_replacement(self, wrong: str, correct: str) -> None:
        wrong, correct = wrong.strip(), correct.strip()
        if not wrong or not correct or wrong == correct:
            return
        if is_overbroad_glossary_surface(wrong, correct):
            return
        if is_contradictory_replacement(wrong, correct, self.replacements):
            return
        self.replacements[wrong] = correct


def resolve_catchup_path(
    *,
    story_id: str = "",
    slug: str = "",
    story_memory_dir: str = "",
) -> Path | None:
    if not story_id:
        return None
    mem_dir = find_story_memory_dir(
        story_memory_dir=story_memory_dir,
        story_id=story_id,
        slug=slug,
    )
    if mem_dir:
        return Path(mem_dir) / "quality_catchup.json"
    base = DEFAULT_MEMORY_ROOT / story_id
    base.mkdir(parents=True, exist_ok=True)
    return base / "quality_catchup.json"


def load_catchup(
    *,
    story_id: str = "",
    slug: str = "",
    story_memory_dir: str = "",
) -> CatchupStore:
    path = resolve_catchup_path(
        story_id=story_id, slug=slug, story_memory_dir=story_memory_dir,
    )
    store = CatchupStore(story_id=story_id, path=path)
    if path is None or not path.exists():
        return store
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return store
    if isinstance(data.get("replacements"), dict):
        store.replacements = {str(k): str(v) for k, v in data["replacements"].items()}
    if isinstance(data.get("prompt_rules"), list):
        store.prompt_rules = [r for r in data["prompt_rules"] if isinstance(r, dict)]
    prune_contradictory_replacements(store)
    return store


def save_catchup(store: CatchupStore) -> bool:
    if store.path is None:
        return False
    prune_contradictory_replacements(store)
    # Trim before save
    if len(store.replacements) > _MAX_REPLACEMENTS:
        store.replacements = dict(list(store.replacements.items())[:_MAX_REPLACEMENTS])
    store.prompt_rules.sort(key=lambda r: (-int(r.get("hits") or 0), -int(r.get("last_chapter") or 0)))
    store.prompt_rules = store.prompt_rules[: _MAX_PROMPT_RULES * 3]

    payload = {
        "version": CATCHUP_VERSION,
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "story_id": store.story_id,
        "replacements": store.replacements,
        "prompt_rules": store.prompt_rules,
    }
    try:
        import fcntl
        import os as _os
        import tempfile as _tempfile
    except ImportError:
        return False

    store.path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = store.path.with_suffix(".json.lock")
    try:
        with open(lock_path, "w", encoding="utf-8") as lock_file:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
            fd, tmp = _tempfile.mkstemp(dir=str(store.path.parent), suffix=".tmp")
            try:
                with _os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump(payload, f, ensure_ascii=False, indent=2)
                _os.replace(tmp, str(store.path))
            except BaseException:
                try:
                    _os.unlink(tmp)
                except OSError:
                    pass
                raise
    except OSError:
        return False
    return True


_NO_LEARN_PREFIXES = (
    "pipeline_error:",
    "novel pipeline:",
    "chunk_qa:length_ratio",
    "judge_error:",
)
_NO_LEARN_SUBSTRINGS = (
    "HTTPConnection",
    "Invalid control",
    "Invalid \\escape",
    "Expecting ",
    "timed out",
    "Read timed out",
    "No JSON object",
)


def should_learn_issue(issue: str) -> bool:
    """Skip infra/JSON/timeout noise — they poison prompt_rules without helping translation."""
    if not (issue or "").strip():
        return False
    if any(issue.startswith(p) for p in _NO_LEARN_PREFIXES):
        return False
    return not any(s in issue for s in _NO_LEARN_SUBSTRINGS)


def prune_noise_prompt_rules(store: CatchupStore) -> int:
    """Remove learned rules from pipeline/JSON/timeout failures."""
    markers = _NO_LEARN_SUBSTRINGS + ("pipeline_error", "novel pipeline:", "Lỗi chất lượng: pipeline")
    kept: list[dict[str, Any]] = []
    removed = 0
    for item in store.prompt_rules:
        rule = str(item.get("rule") or "")
        if any(m in rule for m in markers):
            removed += 1
        else:
            kept.append(item)
    store.prompt_rules = kept
    return removed


def record_quality_issues(
    store: CatchupStore,
    issues: list[str],
    *,
    genre: str = "",
    chapter_number: int = 0,
) -> int:
    """Merge quality issues into catchup store. Returns count of new learnings."""
    if not issues:
        return 0
    added = 0
    for issue in issues:
        if not should_learn_issue(issue):
            continue
        code = issue.split(":")[0] if issue else issue
        pair = parse_term_drift(issue)
        if pair:
            before = len(store.replacements)
            store.add_replacement(pair[0], pair[1])
            if len(store.replacements) > before:
                added += 1
        if "register drift" in issue or code == "register drift":
            for wrong, correct in _GENRE_REGISTER_REPLACEMENTS.get(genre, {}).items():
                before = len(store.replacements)
                store.add_replacement(wrong, correct)
                if len(store.replacements) > before:
                    added += 1
        if issue.startswith("forbidden_term:"):
            term = issue.split(":", 1)[1].strip().strip("'\"")
            if term:
                store.bump_rule(
                    f"Không dùng từ bị cấm `{term}` — đổi theo char map/glossary.",
                    issue,
                    chapter_number,
                )
                added += 1
                continue
        hint = issue_to_repair_hint(issue)
        before_rules = len(store.prompt_rules)
        store.bump_rule(hint, issue, chapter_number)
        if len(store.prompt_rules) > before_rules or any(
            r.get("rule") == hint and int(r.get("hits") or 0) > 1 for r in store.prompt_rules
        ):
            added += 1
    return added


def record_corrections_dict(
    store: CatchupStore,
    corrections: dict[str, str],
    *,
    chapter_number: int = 0,
) -> int:
    added = 0
    for wrong, correct in corrections.items():
        before = len(store.replacements)
        store.add_replacement(wrong, correct)
        if len(store.replacements) > before:
            added += 1
            store.bump_rule(
                f"Không viết `{wrong}` — dùng `{correct}`.",
                f"correction:{wrong}",
                chapter_number,
            )
    return added


def apply_catchup_to_memory(memory: Any) -> None:
    """Merge catchup replacements into a loaded StoryMemory (in-place)."""
    if not memory or not getattr(memory, "story_id", ""):
        return
    store = load_catchup(
        story_id=str(memory.story_id or ""),
        slug=str(getattr(memory, "slug", "") or ""),
        story_memory_dir=str(getattr(memory, "directory", "") or ""),
    )
    if not store.replacements:
        return
    memory.replacements.update(store.replacements)


def build_catchup_prompt_block(
    *,
    story_id: str = "",
    slug: str = "",
    story_memory_dir: str = "",
    genre: str = "",
    max_rules: int = 0,
) -> str:
    store = load_catchup(
        story_id=story_id, slug=slug, story_memory_dir=story_memory_dir,
    )
    cap = max_rules or _MAX_PROMPT_RULES
    rules = sorted(
        store.prompt_rules,
        key=lambda r: (-int(r.get("hits") or 0), -int(r.get("last_chapter") or 0)),
    )[:cap]
    if not rules:
        return ""
    lines = [
        "LỖI QUALITY ĐÃ GẶP (KHÔNG LẶP LẠI — ưu tiên cao):",
        *(f"- {r['rule']}" for r in rules if r.get("rule")),
    ]
    if genre in _GENRE_REGISTER_REPLACEMENTS:
        lines.append(
            f"- Thể loại {genre}: tránh khẩu khí cổ phong (ngươi/mi/bổn tọa); "
            "thoại hostile dùng mày/cậu, không 'bạn' kiểu dịch máy."
        )
    return "\n".join(lines)


# QA issue → glossary canonical (promote to wrong_translations on disk)
_TERM_ANCHOR_CANONICAL: dict[str, str] = {
    "hand_seal": "Ấn Quyết",
    "spiritual_power": "Linh Lực",
}

_GOLDEN_FORBIDDEN_TO_CANONICAL: dict[str, str] = {
    "trọng sinh": "Hồi Quy",
    "hồi phục": "Hồi Quy",
    "hồi sinh": "Hồi Quy",
}


def extract_glossary_pairs_from_issues(issues: list[str]) -> dict[str, str]:
    """Map QA issue codes to (wrong_surface, canonical_vi) for glossary learning."""
    pairs: dict[str, str] = {}
    for issue in issues:
        if issue.startswith("term_alignment:"):
            parts = issue.split(":", 2)
            if len(parts) < 3:
                continue
            canonical = _TERM_ANCHOR_CANONICAL.get(parts[1])
            wrong = parts[2].strip().strip("'\"")
            if canonical and wrong:
                pairs[wrong] = canonical
        elif issue.startswith("golden:forbidden:"):
            wrong = issue.split(":", 2)[-1].strip().strip("'\"")
            canonical = _GOLDEN_FORBIDDEN_TO_CANONICAL.get(wrong.lower())
            if canonical and wrong:
                pairs[wrong] = canonical
        else:
            drift = parse_term_drift(issue)
            if drift:
                pairs[drift[0]] = drift[1]
    return pairs


def promote_learnings_to_glossary(
    *,
    story_id: str,
    slug: str = "",
    story_memory_dir: str = "",
    genre: str = "",
    issues: list[str] | None = None,
    corrections: dict[str, str] | None = None,
    include_catchup_replacements: bool = True,
) -> int:
    """Promote QA/catchup pairs into story glossary.json wrong_translations (self-train loop)."""
    if os.environ.get("QUALITY_PROMOTE_GLOSSARY", "1").strip().lower() in {"0", "false", "no"}:
        return 0
    if not story_id:
        return 0
    from story_memory import auto_update_wrong_translations, load_seed_glossary, load_story_memory

    memory = load_story_memory(
        story_id=story_id, slug=slug, story_memory_dir=story_memory_dir,
    )
    if not memory.directory:
        return 0

    pairs: dict[str, str] = dict(corrections or {})
    qa_pairs = extract_glossary_pairs_from_issues(list(issues or []))
    pairs.update(qa_pairs)
    if include_catchup_replacements:
        store = load_catchup(story_id=story_id, slug=slug, story_memory_dir=story_memory_dir)
        pairs.update(store.replacements)

    seed_canonical = {
        str(i.get("canonical_vi") or "").strip().casefold()
        for i in load_seed_glossary(genre)
        if i.get("canonical_vi")
    }
    trusted = set(qa_pairs.items()) | set((corrections or {}).items())
    filtered: dict[str, str] = {}
    for wrong, correct in pairs.items():
        if not wrong or not correct or wrong == correct:
            continue
        if wrong.strip().casefold() in seed_canonical:
            continue
        if (wrong, correct) in trusted or not is_overbroad_glossary_surface(wrong, correct):
            filtered[wrong] = correct
    return auto_update_wrong_translations(memory, filtered)


def persist_quality_learnings(
    *,
    story_id: str,
    slug: str = "",
    story_memory_dir: str = "",
    genre: str = "",
    chapter_number: int = 0,
    issues: list[str] | None = None,
    corrections: dict[str, str] | None = None,
) -> int:
    """Record issues/corrections and save. Returns total new learnings."""
    if not story_id:
        return 0
    store = load_catchup(
        story_id=story_id, slug=slug, story_memory_dir=story_memory_dir,
    )
    store.story_id = story_id
    if store.path is None:
        store.path = resolve_catchup_path(
            story_id=story_id, slug=slug, story_memory_dir=story_memory_dir,
        )
    n = 0
    n += record_quality_issues(store, list(issues or []), genre=genre, chapter_number=chapter_number)
    n += record_corrections_dict(store, dict(corrections or {}), chapter_number=chapter_number)
    if n > 0:
        save_catchup(store)
    promoted = promote_learnings_to_glossary(
        story_id=story_id,
        slug=slug,
        story_memory_dir=story_memory_dir,
        genre=genre,
        issues=list(issues or []),
        corrections=dict(corrections or {}),
        include_catchup_replacements=False,
    )
    return n + promoted


def persist_editor_review_learnings(
    *,
    story_id: str,
    slug: str = "",
    story_memory_dir: str = "",
    chapter_number: int = 0,
    review: dict[str, Any] | None = None,
) -> int:
    """Record structured editor review issues as prompt rules (review_lessons pattern)."""
    if not story_id or not review:
        return 0
    store = load_catchup(
        story_id=story_id, slug=slug, story_memory_dir=story_memory_dir,
    )
    store.story_id = story_id
    if store.path is None:
        store.path = resolve_catchup_path(
            story_id=story_id, slug=slug, story_memory_dir=story_memory_dir,
        )
    n = 0
    for issue in review.get("issues") or []:
        if not isinstance(issue, dict):
            continue
        evidence = str(issue.get("evidence") or "").strip()
        suggestion = str(issue.get("suggestion") or "").strip()
        desc = str(issue.get("description") or "").strip()
        if not evidence and not desc:
            continue
        rule = suggestion or desc
        if evidence:
            rule = f"{rule} (vd: {evidence[:80]})"
        store.bump_rule(rule[:240], f"editor:{issue.get('type', 'review')}", chapter_number)
        n += 1
    if n > 0:
        save_catchup(store)
    return n


def scan_story_and_learn(
    story_id: str,
    *,
    from_chapter: int = 0,
    to_chapter: int = 0,
    genre: str = "",
    char_map: str = "",
    slug: str = "",
    story_memory_dir: str = "",
) -> dict[str, Any]:
    """Scan polished chapters, record all issues (catchup backfill)."""
    from check_translation_quality import run_full_quality_check
    from story_db.story_pipeline_db.db import connect

    query = """
        SELECT chapter_number, polished_text_content
        FROM chapters
        WHERE story_id = %(sid)s::uuid
          AND is_polished = TRUE
          AND polished_text_content IS NOT NULL
          AND length(trim(polished_text_content)) > 100
    """
    params: dict[str, Any] = {"sid": story_id}
    if from_chapter:
        query += " AND chapter_number >= %(from_ch)s"
        params["from_ch"] = from_chapter
    if to_chapter:
        query += " AND chapter_number <= %(to_ch)s"
        params["to_ch"] = to_chapter
    query += " ORDER BY chapter_number"

    total_issues = 0
    chapters_with_issues = 0
    with connect() as conn:
        rows = conn.execute(query, params).fetchall()

    for row in rows:
        ch = int(row["chapter_number"])
        text = row["polished_text_content"] or ""
        blocking, warnings = run_full_quality_check(
            text,
            genre=genre,
            char_map=char_map,
            story_id=story_id,
            slug=slug,
            strict=False,
        )
        issues = blocking + warnings
        if not issues:
            continue
        chapters_with_issues += 1
        total_issues += len(issues)
        persist_quality_learnings(
            story_id=story_id,
            slug=slug,
            story_memory_dir=story_memory_dir,
            genre=genre,
            chapter_number=ch,
            issues=issues,
        )

    store = load_catchup(story_id=story_id, slug=slug, story_memory_dir=story_memory_dir)
    return {
        "story_id": story_id,
        "chapters_scanned": len(rows),
        "chapters_with_issues": chapters_with_issues,
        "issue_instances": total_issues,
        "replacements": len(store.replacements),
        "prompt_rules": len(store.prompt_rules),
    }


def main() -> None:
    import argparse

    from genre_prompts import find_char_map_file, resolve_genre_from_context
    from story_db.story_pipeline_db import repository as repo

    parser = argparse.ArgumentParser(description="Quality catchup — learn from scan/audit to prevent recurrence")
    parser.add_argument("--story-id", required=True)
    parser.add_argument("--from-chapter", type=int, default=0)
    parser.add_argument("--to-chapter", type=int, default=0)
    parser.add_argument("--story-memory-dir", default="")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    story = repo.get_story_by_id(args.story_id)
    slug = str((story.get("metadata") or {}).get("slug") or "")
    char_map = find_char_map_file(story_id=args.story_id, slug=slug) or ""
    genre = resolve_genre_from_context(
        "",
        raw_language=str(story.get("language") or ""),
        source_code=str(story.get("source_code") or ""),
        char_map_file=char_map,
        title=str(story.get("title") or ""),
    )
    summary = scan_story_and_learn(
        args.story_id,
        from_chapter=args.from_chapter,
        to_chapter=args.to_chapter,
        genre=genre,
        char_map=char_map,
        slug=slug,
        story_memory_dir=args.story_memory_dir,
    )
    if args.json:
        import json as _json
        print(_json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        print(
            f"[CATCHUP] scanned={summary['chapters_scanned']} "
            f"with_issues={summary['chapters_with_issues']} "
            f"replacements={summary['replacements']} rules={summary['prompt_rules']}"
        )


if __name__ == "__main__":
    main()
