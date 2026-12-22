#!/usr/bin/env python3
"""Closed-loop quality improvement: analyze → update char-map/glossary → repair.

When output fails QA, this module answers:
  - Lỗi ở đâu? (glossary / char-map / register / polish / retranslate)
  - Tốt nên như thế nào?
  - Char-map cần update gì? Glossary thêm gì?
  - Enqueue repolish/retranslate với hints đã học.

Usage:
  viterbox/venv/bin/python scripts/story_pipeline/quality_improvement_flow.py \\
    --story-id <uuid> --from-chapter 1 --to-chapter 10 --apply --repair
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = Path(__file__).resolve().parent
for p in (str(ROOT), str(SCRIPT_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from check_translation_quality import issue_to_repair_hint, run_full_quality_check
from genre_prompts import (
    append_char_map_voice_rules,
    find_char_map_file,
    load_char_map,
    normalize_char_map_for_genre,
    resolve_genre_from_context,
)
from quality_catchup import persist_quality_learnings, promote_learnings_to_glossary
from quality_remediation import build_repair_hints, request_chapter_repair, route_repair_action
from story_db.story_pipeline_db import repository as repo
from story_db.story_pipeline_db.db import connect

IssueCategory = Literal["glossary", "char_map", "register", "polish", "retranslate", "other"]


@dataclass
class IssueAnalysis:
    issue: str
    category: IssueCategory
    whats_wrong: str
    target_good: str
    glossary_action: str = ""
    char_map_action: str = ""


@dataclass
class ChapterImprovementPlan:
    chapter_id: str
    chapter_number: int
    blocking: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    analyses: list[IssueAnalysis] = field(default_factory=list)
    repair_action: str = "repolish"
    repair_hints: str = ""

    @property
    def passed(self) -> bool:
        return not self.blocking


@dataclass
class FlowSummary:
    story_id: str
    from_chapter: int
    to_chapter: int
    chapters_checked: int = 0
    chapters_failed: int = 0
    glossary_promoted: int = 0
    catchup_recorded: int = 0
    char_map_rules_added: int = 0
    char_map_normalized: int = 0
    repairs_enqueued: int = 0
    plans: list[ChapterImprovementPlan] = field(default_factory=list)


def _korean_office_register_rules(genre: str) -> list[str]:
    if genre != "korean_cultivation":
        return []
    return [
        "Cảnh văn phòng/công ty hiện đại: không dùng ngươi/mi; thoại dùng tôi/cậu/anh theo quan hệ.",
        "Không dùng 'bạn' trong lời thoại trừ khi quan hệ thân thiết rõ ràng.",
        "mày/tao chỉ giữ khi sỉ vả/côn đồ thật; hyung/mentor–học trò dùng cậu/anh/em/tôi/ta; xin lỗi → tôi.",
    ]


def classify_issue(issue: str, *, genre: str = "") -> IssueAnalysis:
    """Map one QA code → category + remediation guidance."""
    base = issue.split(":")[0]
    hint = issue_to_repair_hint(issue)

    if issue.startswith("term_alignment:") or issue.startswith("golden:"):
        anchor = issue.split(":")[1] if issue.count(":") >= 1 else ""
        wrong = issue.split(":")[-1].strip().strip("'\"")
        return IssueAnalysis(
            issue=issue,
            category="glossary",
            whats_wrong=f"Dịch sai thuật ngữ ({wrong or issue})",
            target_good=hint,
            glossary_action=f"Thêm `{wrong}` vào wrong_translations của entry canonical tương ứng (seed/golden).",
            char_map_action="",
        )

    if issue.startswith("term/name drift") or issue.startswith("term drift"):
        return IssueAnalysis(
            issue=issue,
            category="glossary",
            whats_wrong=issue,
            target_good="Dùng đúng canonical trong glossary/char-map",
            glossary_action="Promote cặp sai→đúng vào glossary.json; thêm prompt rule catchup.",
        )

    if base == "forbidden_term" or issue.startswith("wrong_pronoun"):
        return IssueAnalysis(
            issue=issue,
            category="char_map",
            whats_wrong=issue,
            target_good="Xưng hô/đại từ theo char-map và genre",
            char_map_action="Cập nhật third_person/addressing/forbidden_pronouns; incremental extract chapter này.",
            glossary_action="",
        )

    if issue.startswith("register drift") or issue.startswith("dialogue register"):
        rules = _korean_office_register_rules(genre) if genre == "korean_cultivation" else []
        return IssueAnalysis(
            issue=issue,
            category="register",
            whats_wrong=issue,
            target_good=hint,
            char_map_action="; ".join(rules) if rules else "Bổ sung quy tắc giọng văn vào char-map story voice.",
            glossary_action="",
        )

    retranslate_prefixes = (
        "cjk_not_translated", "large_en_block", "not_vietnamese", "length_ratio_low",
        "truncated_output", "output_too_short", "structure_drift:dialogue_lines",
        "judge:mistranslation", "judge:omission",
        "editor:retranslate", "arc:retranslate",
    )
    if any(issue.startswith(p) for p in retranslate_prefixes):
        return IssueAnalysis(
            issue=issue,
            category="retranslate",
            whats_wrong=issue,
            target_good=hint,
            glossary_action="Nếu lỗi thuật ngữ EN↔VI: thêm anchor glossary trước khi retranslate.",
            char_map_action="",
        )

    if base in {"repeated_content", "format drift"} or (
        base == "structure_drift" and not issue.startswith("structure_drift:dialogue_lines")
    ) or issue.startswith("judge:"):
        return IssueAnalysis(
            issue=issue,
            category="polish",
            whats_wrong=issue,
            target_good=hint,
        )

    return IssueAnalysis(
        issue=issue,
        category="other",
        whats_wrong=issue,
        target_good=hint,
    )


def analyze_chapter_row(
    row: dict[str, Any],
    *,
    genre: str,
    char_map_path: str,
    story_id: str,
    slug: str,
) -> ChapterImprovementPlan:
    text = (row.get("polished_text_content") or row.get("translated_text_content") or "").strip()
    source = (row.get("raw_text_content") or "").strip()
    blocking, warnings = run_full_quality_check(
        text,
        genre=genre,
        char_map=char_map_path,
        story_id=story_id,
        slug=slug,
        source_text=source,
        source_language=str(row.get("raw_language") or ""),
        strict=False,
    )
    issues = blocking + warnings
    analyses = [classify_issue(i, genre=genre) for i in issues]
    action = route_repair_action(blocking) if blocking else "repolish"
    return ChapterImprovementPlan(
        chapter_id=str(row["id"]),
        chapter_number=int(row["chapter_number"]),
        blocking=blocking,
        warnings=warnings,
        analyses=analyses,
        repair_action=action,
        repair_hints=build_repair_hints(blocking + warnings),
    )


def fetch_chapter_rows(
    story_id: str,
    *,
    from_chapter: int = 0,
    to_chapter: int = 0,
) -> list[dict[str, Any]]:
    clauses = ["story_id = %(sid)s::uuid"]
    params: dict[str, Any] = {"sid": story_id}
    if from_chapter:
        clauses.append("chapter_number >= %(from)s")
        params["from"] = from_chapter
    if to_chapter:
        clauses.append("chapter_number <= %(to)s")
        params["to"] = to_chapter
    sql = f"""
        SELECT id, chapter_number, raw_text_content, raw_language,
               translated_text_content, polished_text_content
        FROM chapters
        WHERE {' AND '.join(clauses)}
        ORDER BY chapter_number
    """
    with connect() as conn:
        return [dict(r) for r in conn.execute(sql, params).fetchall()]


def apply_chapter_quality_learning(
    *,
    story_id: str,
    slug: str = "",
    story_memory_dir: str = "",
    genre: str = "",
    chapter_number: int = 0,
    issues: list[str],
    corrections: dict[str, str] | None = None,
) -> dict[str, int]:
    """Single-chapter closed loop: catchup + glossary promote + char-map voice rules."""
    stats = {"recorded": 0, "char_map_rules": 0, "char_map_normalized": 0}
    if not story_id or not issues:
        return stats

    stats["recorded"] = persist_quality_learnings(
        story_id=story_id,
        slug=slug,
        story_memory_dir=story_memory_dir,
        genre=genre,
        chapter_number=chapter_number,
        issues=list(issues),
        corrections=dict(corrections or {}),
    )

    voice_rules: list[str] = []
    for issue in issues:
        analysis = classify_issue(issue, genre=genre)
        if analysis.category == "register" and analysis.char_map_action:
            voice_rules.extend(
                r.strip() for r in analysis.char_map_action.split(";") if r.strip()
            )
    if voice_rules:
        story = repo.get_story_by_id(story_id)
        meta = (story or {}).get("metadata") or {}
        raw = str(meta.get("char_map_content") or "")
        if raw:
            updated, n_rules = append_char_map_voice_rules(raw, voice_rules)
            fixed, changes = normalize_char_map_for_genre(updated, genre)
            if n_rules or changes:
                repo.update_story_metadata(story_id, {"char_map_content": fixed})
            stats["char_map_rules"] = n_rules
            stats["char_map_normalized"] = len(changes)

    return stats


def apply_context_updates(
    plans: list[ChapterImprovementPlan],
    *,
    story_id: str,
    slug: str,
    genre: str,
    dry_run: bool = False,
) -> dict[str, int]:
    """Update glossary + char-map from failed chapter analyses."""
    stats = {
        "glossary_promoted": 0,
        "catchup_recorded": 0,
        "char_map_rules_added": 0,
        "char_map_normalized": 0,
    }
    voice_rules: list[str] = []
    for plan in plans:
        if plan.passed:
            continue
        issues = plan.blocking + plan.warnings
        if dry_run:
            stats["catchup_recorded"] += len(issues)
            stats["glossary_promoted"] += len([a for a in plan.analyses if a.category == "glossary"])
            continue
        stats["catchup_recorded"] += persist_quality_learnings(
            story_id=story_id,
            slug=slug,
            genre=genre,
            chapter_number=plan.chapter_number,
            issues=issues,
        )
        stats["glossary_promoted"] += promote_learnings_to_glossary(
            story_id=story_id,
            slug=slug,
            genre=genre,
            issues=issues,
            include_catchup_replacements=False,
        )
        for analysis in plan.analyses:
            if analysis.char_map_action and analysis.category == "register":
                voice_rules.extend(
                    r.strip() for r in analysis.char_map_action.split(";") if r.strip()
                )

    if voice_rules and not dry_run:
        story = repo.get_story_by_id(story_id)
        meta = (story or {}).get("metadata") or {}
        raw = str(meta.get("char_map_content") or "")
        if raw:
            updated, n_rules = append_char_map_voice_rules(raw, voice_rules)
            fixed, n_norm = normalize_char_map_for_genre(updated, genre)
            if n_rules or n_norm:
                repo.update_story_metadata(story_id, {"char_map_content": fixed})
            stats["char_map_rules_added"] = n_rules
            stats["char_map_normalized"] = len(n_norm)

    return stats


def enqueue_repairs(
    plans: list[ChapterImprovementPlan],
    *,
    dry_run: bool = False,
) -> int:
    n = 0
    for plan in plans:
        if plan.passed:
            continue
        result = request_chapter_repair(
            plan.chapter_id,
            plan.blocking + plan.warnings,
            action=plan.repair_action,
            dry_run=dry_run,
        )
        if result.get("ok") or dry_run:
            n += 1
    return n


def run_improvement_flow(
    story_id: str,
    *,
    from_chapter: int = 0,
    to_chapter: int = 0,
    apply: bool = True,
    repair: bool = False,
    dry_run: bool = False,
) -> FlowSummary:
    story = repo.get_story_by_id(story_id)
    if not story:
        raise SystemExit(f"story not found: {story_id}")
    meta = story.get("metadata") or {}
    slug = str(meta.get("slug") or story.get("source_story_id") or "")
    char_map_path = find_char_map_file(story_id=story_id, slug=slug) or ""
    genre = resolve_genre_from_context(
        str(story.get("category") or meta.get("genre") or ""),
        raw_language=str(story.get("language") or ""),
        source_code=str(story.get("source_code") or ""),
        char_map_file=char_map_path,
        title=str(story.get("title") or ""),
    )

    rows = fetch_chapter_rows(story_id, from_chapter=from_chapter, to_chapter=to_chapter)
    plans: list[ChapterImprovementPlan] = []
    for row in rows:
        text = (row.get("polished_text_content") or row.get("translated_text_content") or "").strip()
        if len(text) < 80:
            continue
        plans.append(analyze_chapter_row(
            row, genre=genre, char_map_path=char_map_path, story_id=story_id, slug=slug,
        ))

    summary = FlowSummary(
        story_id=story_id,
        from_chapter=from_chapter,
        to_chapter=to_chapter,
        chapters_checked=len(plans),
        chapters_failed=sum(1 for p in plans if not p.passed),
        plans=plans,
    )

    if apply and summary.chapters_failed:
        ctx = apply_context_updates(
            plans, story_id=story_id, slug=slug, genre=genre, dry_run=dry_run,
        )
        summary.glossary_promoted = ctx["glossary_promoted"]
        summary.catchup_recorded = ctx["catchup_recorded"]
        summary.char_map_rules_added = ctx["char_map_rules_added"]
        summary.char_map_normalized = ctx["char_map_normalized"]

    if repair and summary.chapters_failed:
        summary.repairs_enqueued = enqueue_repairs(plans, dry_run=dry_run)

    return summary


def print_flow_report(summary: FlowSummary) -> None:
    print(f"\n=== QUALITY IMPROVEMENT FLOW ===")
    print(f"story={summary.story_id} ch{summary.from_chapter or 1}–{summary.to_chapter or 'end'}")
    print(
        f"checked={summary.chapters_checked} failed={summary.chapters_failed} "
        f"glossary+={summary.glossary_promoted} catchup+={summary.catchup_recorded} "
        f"cm_rules+={summary.char_map_rules_added} repairs={summary.repairs_enqueued}"
    )
    for plan in summary.plans:
        if plan.passed:
            continue
        print(f"\n--- Chương {plan.chapter_number} → {plan.repair_action} ---")
        for a in plan.analyses[:8]:
            print(f"  [{a.category}] {a.whats_wrong}")
            print(f"    ✓ Tốt: {a.target_good}")
            if a.glossary_action:
                print(f"    📖 Glossary: {a.glossary_action}")
            if a.char_map_action:
                print(f"    👤 Char-map: {a.char_map_action}")
        if len(plan.analyses) > 8:
            print(f"  ... +{len(plan.analyses) - 8} issue(s)")


def main() -> int:
    parser = argparse.ArgumentParser(description="Analyze QA failures → update context → repair")
    parser.add_argument("--story-id", required=True)
    parser.add_argument("--from-chapter", type=int, default=0)
    parser.add_argument("--to-chapter", type=int, default=0)
    parser.add_argument("--apply", action="store_true", help="Update glossary/char-map/catchup")
    parser.add_argument("--repair", action="store_true", help="Enqueue repolish/retranslate jobs")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    summary = run_improvement_flow(
        args.story_id,
        from_chapter=args.from_chapter,
        to_chapter=args.to_chapter,
        apply=args.apply,
        repair=args.repair,
        dry_run=args.dry_run,
    )
    if args.json:
        payload = asdict(summary)
        payload["plans"] = [asdict(p) for p in summary.plans]
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print_flow_report(summary)
    return 1 if summary.chapters_failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
