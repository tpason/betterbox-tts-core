"""Tests for TAR constraint scan + revise — all edge cases, no Ollama."""
from __future__ import annotations

import copy
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = ROOT / "scripts" / "story_pipeline"
for p in (str(ROOT), str(SCRIPT_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from novel_translation.constraints import (  # noqa: E402
    ConstraintFailure,
    scan_chunk_constraints,
)
from novel_translation.context import GlossaryEntry, StoryContext  # noqa: E402
from novel_translation.segmenter import Chunk, Segment  # noqa: E402
from novel_translation.tar_revise import (  # noqa: E402
    apply_deterministic_fixes,
    run_tar_revise_chunk,
)


def _chunk(source: str, *, chunk_id: str = "c001") -> Chunk:
    return Chunk(
        chunk_id=chunk_id,
        chapter_id="ch1",
        segments=[Segment(line_id="p001", text=source, kind="narration", risk="low")],
        risk="low",
    )


def _lines(*pairs: tuple[str, str]) -> list[dict]:
    return [{"line_id": lid, "text_vi": text} for lid, text in pairs]


def _ctx(**kwargs) -> StoryContext:
    return StoryContext(story_id="s1", slug="test", genre="korean_cultivation", **kwargs)


class TestConstraintScan:
    def test_no_failures_clean_text(self) -> None:
        chunk = _chunk("He opened his eyes.")
        lines = _lines(("p001", "Anh ta mở mắt. Người Hồi Quy tỉnh dậy trong văn phòng."))
        scan = scan_chunk_constraints(chunk, lines, ctx=_ctx(), resolution={}, genre="korean_cultivation")
        assert not any(f.kind == "golden" for f in scan.failures)

    def test_golden_hoi_phuc_detected(self) -> None:
        chunk = _chunk("He regressed to the past.")
        lines = _lines(("p001", "Anh ta hồi phục về quá khứ sau khi chết."))
        scan = scan_chunk_constraints(chunk, lines, ctx=_ctx(), resolution={}, genre="korean_cultivation")
        golden = [f for f in scan.failures if f.kind == "golden"]
        assert golden
        assert "hồi phục" in golden[0].current.lower()

    def test_term_alignment_hand_seal(self) -> None:
        chunk = _chunk("He formed a hand seal.")
        lines = _lines(("p001", "Hắn tạo một thế kí."))
        scan = scan_chunk_constraints(chunk, lines, ctx=_ctx(), resolution={}, genre="korean_cultivation")
        ta = [f for f in scan.failures if f.kind == "term_alignment"]
        assert ta
        assert ta[0].fix_mode == "deterministic"
        fixed, n = apply_deterministic_fixes(copy.deepcopy(lines), ta)
        assert n >= 1
        assert "thế kí" not in fixed[0]["text_vi"].lower()

    def test_catchup_glossary_detected(self) -> None:
        chunk = _chunk("Office scene.")
        lines = _lines(("p001", "Trọng Sinh là chủ đề chính."))
        ctx = _ctx(
            glossary=[
                GlossaryEntry(
                    source="Trọng Sinh",
                    target_vi="Hồi Quy",
                    notes="quality_catchup",
                )
            ]
        )
        scan = scan_chunk_constraints(chunk, lines, ctx=ctx, resolution={}, genre="korean_cultivation")
        assert any(f.kind == "catchup" for f in scan.failures)

    def test_empty_lines_no_crash(self) -> None:
        chunk = _chunk("Source.")
        scan = scan_chunk_constraints(chunk, [], ctx=_ctx(), resolution={}, genre="korean_cultivation")
        assert scan.failures == []

    def test_length_ratio_not_tar_eligible(self) -> None:
        chunk = _chunk("word " * 100)
        lines = _lines(("p001", "ngắn"))
        scan = scan_chunk_constraints(chunk, lines, ctx=_ctx(), resolution={}, genre="korean_cultivation")
        assert scan.has_blocking_length
        assert not scan.tar_eligible


class TestDeterministicFixes:
    def test_fix_golden_hoi_phuc(self) -> None:
        lines = _lines(("p001", "Anh ta hồi phục về quá khứ."))
        failures = [
            ConstraintFailure(
                kind="golden",
                current="hồi phục",
                expected="hồi quy",
                reason="test",
            )
        ]
        fixed, n = apply_deterministic_fixes(copy.deepcopy(lines), failures)
        assert n >= 1
        assert "hồi phục" not in fixed[0]["text_vi"].lower()

    def test_per_line_golden_multiword_no_redistribute(self) -> None:
        """M5: multi-word golden must apply per line (not redistribute by word count)."""
        lines = _lines(
            ("p001", "Ngày hồi phục đã tới."),
            ("p002", "Trọng sinh không còn đúng."),
            ("p003", "Linh lực ổn."),
        )
        fixed, n = apply_deterministic_fixes(copy.deepcopy(lines), [])
        assert n >= 2
        assert "hồi phục" not in fixed[0]["text_vi"].lower()
        assert "hồi quy" in fixed[0]["text_vi"].lower()
        assert "trọng sinh" not in fixed[1]["text_vi"].lower()
        assert fixed[2]["text_vi"] == "Linh lực ổn."

    def test_fix_catchup_on_line(self) -> None:
        lines = _lines(("p001", "Bây giờ khi Trọng Sinh, tôi sống khác."))
        failures = [
            ConstraintFailure(
                kind="catchup",
                current="Trọng Sinh",
                expected="Hồi Quy",
                reason="catchup",
            )
        ]
        fixed, n = apply_deterministic_fixes(copy.deepcopy(lines), failures)
        assert n >= 1
        assert "Trọng Sinh" not in fixed[0]["text_vi"]

    def test_fix_pronoun_with_line_id(self) -> None:
        lines = _lines(("p001_d01", "Cô ta nói với anh ta."))
        failures = [
            ConstraintFailure(
                kind="pronoun",
                current="cô ta",
                expected="anh ta",
                reason="wrong pronoun",
                line_id="p001_d01",
            )
        ]
        fixed, n = apply_deterministic_fixes(copy.deepcopy(lines), failures)
        assert n == 1
        assert "cô ta" not in fixed[0]["text_vi"].lower()

    def test_strip_cjk(self) -> None:
        lines = _lines(("p001", "Anh ta nói 你好 với sếp."))
        failures = [
            ConstraintFailure(
                kind="cjk",
                current="你好",
                expected="",
                reason="cjk",
                line_id="p001",
            )
        ]
        fixed, n = apply_deterministic_fixes(copy.deepcopy(lines), failures)
        assert n >= 1
        assert "你" not in fixed[0]["text_vi"]

    def test_no_op_empty_failures(self) -> None:
        lines = _lines(("p001", "Giữ nguyên."))
        fixed, n = apply_deterministic_fixes(copy.deepcopy(lines), [])
        assert n == 0
        assert fixed[0]["text_vi"] == "Giữ nguyên."


class TestTarReviseChunk:
    def test_no_op_when_clean(self) -> None:
        chunk = _chunk("He woke up.")
        lines = _lines(("p001", "Anh ta tỉnh dậy. Hồi Quy là sức mạnh của anh ta."))
        tar = run_tar_revise_chunk(
            chunk,
            lines,
            ctx=_ctx(),
            resolution={},
            enable_llm=False,
        )
        assert tar.deterministic_fixes == 0
        assert tar.llm_iterations == 0
        assert not tar.remaining_failures

    def test_deterministic_only_no_llm(self) -> None:
        chunk = _chunk("Regression power.")
        lines = _lines(("p001", "Sức mạnh hồi phục của anh ta trỗi dậy."))
        tar = run_tar_revise_chunk(
            chunk,
            lines,
            ctx=_ctx(),
            resolution={},
            genre="korean_cultivation",
            enable_llm=False,
            max_iterations=2,
        )
        assert tar.deterministic_fixes >= 1
        assert "hồi phục" not in tar.lines[0]["text_vi"].lower()
        assert tar.llm_iterations == 0

    def test_llm_revise_called_for_glossary_missing(self) -> None:
        chunk = _chunk("He used spiritual power.")
        lines = _lines(("p001", "Hắn dùng ma lực."))
        revised_lines = _lines(("p001", "Hắn dùng linh lực."))
        ctx = _ctx(
            glossary=[
                GlossaryEntry(
                    source="spiritual power",
                    target_vi="linh lực",
                    aliases=["spiritual power"],
                    priority=True,
                )
            ]
        )

        with patch("novel_translation.tar_revise.run_tar_llm_revise") as mock_llm:
            mock_llm.return_value = (revised_lines, [])
            run_tar_revise_chunk(
                chunk,
                lines,
                ctx=ctx,
                resolution={},
                genre="korean_cultivation",
                ollama_url="http://127.0.0.1:11434",
                enable_llm=True,
                max_iterations=2,
            )
        assert mock_llm.called

    def test_llm_error_keeps_prior_lines(self) -> None:
        chunk = _chunk("He used spiritual power.")
        lines = _lines(("p001", "Hắn dùng ma lực."))
        ctx = _ctx(
            glossary=[
                GlossaryEntry(
                    source="spiritual power",
                    target_vi="linh lực",
                    aliases=["spiritual power"],
                    priority=True,
                )
            ]
        )

        with patch("novel_translation.tar_revise.run_tar_llm_revise") as mock_llm:
            mock_llm.return_value = (lines, ["tar_llm error: timeout"])
            tar = run_tar_revise_chunk(
                chunk,
                lines,
                ctx=ctx,
                resolution={},
                genre="korean_cultivation",
                ollama_url="http://127.0.0.1:11434",
                enable_llm=True,
            )
        assert mock_llm.called
        assert tar.lines[0]["text_vi"] == "Hắn dùng ma lực."
        assert any("tar_llm" in w for w in tar.warnings)

    def test_max_iterations_respected(self) -> None:
        chunk = _chunk("He used spiritual power and hand seal.")
        lines = _lines(("p001", "Hắn dùng năng lượng tinh thần và thế kí."))

        call_count = 0

        def _fake_llm(*_a, **_kw):
            nonlocal call_count
            call_count += 1
            return (lines, [])

        with patch("novel_translation.tar_revise.run_tar_llm_revise", side_effect=_fake_llm):
            tar = run_tar_revise_chunk(
                chunk,
                lines,
                ctx=_ctx(),
                resolution={},
                genre="korean_cultivation",
                ollama_url="http://127.0.0.1:11434",
                enable_llm=True,
                max_iterations=2,
            )
        assert call_count <= 2
        assert tar.llm_iterations <= 2


if __name__ == "__main__":
    pytest.main([__file__, "-q"])
