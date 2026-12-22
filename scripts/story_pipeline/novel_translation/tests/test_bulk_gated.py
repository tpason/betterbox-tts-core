"""Fake-store tests for gated bulk driver (Codex plan #7)."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SCRIPT_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(SCRIPT_DIR))

from novel_translation.ship_killers import QualityContext, build_quality_context
from novel_translation.story_contract import StoryContract
from run_novel_bulk_gated import (
    OUTCOME_NOT_SAVED,
    OUTCOME_SAVED_CLEAN,
    OUTCOME_SAVED_DIRTY,
    ChapterSnap,
    GatedConfig,
    candidate_from_snap,
    classify_outcome,
    run_gated,
    ship_codes,
)


class FakeStore:
    def __init__(self, chapters: dict[int, str], audio_jobs: list[str] | None = None):
        self.chapters = dict(chapters)
        self.audio_jobs = list(audio_jobs or [])
        self.runs: list[int] = []

    def fetch(self, ch: int) -> ChapterSnap | None:
        # Dummy EN raw so require_raw_text fleet filter does not skip fixtures.
        raw = "I stood up and looked toward the barracks door. Morning was quiet.\n" * 3
        if ch not in self.chapters:
            return ChapterSnap(
                ch, f"id-{ch}", "", is_polished=False, raw=raw, source_language="en"
            )
        pol = self.chapters[ch]
        return ChapterSnap(
            ch,
            f"id-{ch}",
            pol,
            is_polished=bool(pol.strip()),
            raw=raw,
            source_language="en",
        )

    def list_numbers(self, from_chapter: int, to_chapter: int) -> list[int]:
        nums = sorted(self.chapters.keys())
        if from_chapter:
            nums = [n for n in nums if n >= from_chapter]
        if to_chapter:
            nums = [n for n in nums if n <= to_chapter]
        return nums

    def active_audio_jobs(self, from_chapter: int, to_chapter: int) -> list[str]:
        return list(self.audio_jobs)


CLEAN = "Tôi đứng dậy và nhìn ra phía cửa doanh trại. Buổi sáng thật yên ả.\n" * 3
DIRTY_HANS = (
    "Hắn đứng dậy và nhìn ra phía cửa doanh trại. Buổi sáng thật yên ả.\n" * 3
)
DIRTY_NOTICE = (
    "Tôi đứng dậy.\n\n"
    "Bản truyện này được thu thập trái phép mà không có sự cho phép của tác giả. "
    "Báo cáo bất kỳ lần xuất hiện nào trên Amazon.\n\n"
    "Buổi sáng thật yên ả. " * 5
)


def _soldier_ctx() -> QualityContext:
    contract = StoryContract(
        story_id="test",
        forbidden_narrator=("hắn", "nàng", "lão"),
    )
    return build_quality_context(story_id="test", genre="xuyen_khong", contract=contract)


def test_classify_soft_save_exit_ignored_when_db_clean():
    qctx = _soldier_ctx()
    after = ChapterSnap(12, "x", CLEAN, is_polished=True)
    outcome, codes = classify_outcome(after, qctx, crashed=False)
    assert outcome == OUTCOME_SAVED_CLEAN
    assert codes == []


def test_classify_dirty_forbidden_narrator_uses_contract(monkeypatch):
    monkeypatch.delenv("QUALITY_GATE_MODE", raising=False)
    qctx = _soldier_ctx()
    assert any(c.startswith("forbidden_narrator") for c in ship_codes(DIRTY_HANS, qctx))
    # dialogue allows hắn
    dialogue = 'Cô ấy nói: "Hắn sẽ đến."\n' + CLEAN
    assert ship_codes(dialogue, qctx) == []
    outcome, codes = classify_outcome(ChapterSnap(1, "x", DIRTY_HANS, is_polished=True), qctx)
    assert outcome == OUTCOME_SAVED_DIRTY
    assert codes


def test_classify_not_saved():
    qctx = _soldier_ctx()
    outcome, _ = classify_outcome(ChapterSnap(1, "x", "", is_polished=False), qctx)
    assert outcome == OUTCOME_NOT_SAVED


def test_require_contract_loads_soldier():
    from run_novel_bulk_gated import load_quality_context

    ctx = load_quality_context(
        "0f3e3695-cb82-4e51-bc60-9d766c206f4e",
        "xuyen_khong",
        require_contract=True,
    )
    assert "hắn" in [t.lower() for t in ctx.forbidden_narrator]


def test_require_contract_fails_missing(monkeypatch):
    import run_novel_bulk_gated as mod

    monkeypatch.setattr(mod, "load_story_contract_file", lambda _sid: None)
    try:
        mod.load_quality_context("missing-id", require_contract=True)
        assert False, "expected SystemExit"
    except SystemExit as exc:
        assert "require_contract" in str(exc) or "no contract" in str(exc).lower()


def test_window_advance_five_clean(tmp_path: Path):
    store = FakeStore({n: "" for n in range(12, 17)})
    qctx = _soldier_ctx()

    def runner(_sid: str, ch: int) -> int:
        store.runs.append(ch)
        store.chapters[ch] = CLEAN
        return 1  # soft-save style exit 1 — must still accept clean DB

    cfg = GatedConfig(
        story_id="test",
        window=5,
        max_remake=1,
        progress_jsonl=tmp_path / "p.jsonl",
        allow_audio_jobs=True,
    )
    rc = run_gated(cfg, store=store, run_chapter=runner, qctx=qctx)
    assert rc == 0
    assert store.runs == [12, 13, 14, 15, 16]


def test_remake_then_recover(tmp_path: Path):
    store = FakeStore({12: ""})
    qctx = _soldier_ctx()
    calls = {"n": 0}

    def runner(_sid: str, ch: int) -> int:
        calls["n"] += 1
        if calls["n"] == 1:
            store.chapters[ch] = ""  # not saved
            return 1
        store.chapters[ch] = CLEAN
        return 0

    cfg = GatedConfig(
        story_id="test",
        window=5,
        max_remake=1,
        progress_jsonl=tmp_path / "p.jsonl",
        allow_audio_jobs=True,
    )
    assert run_gated(cfg, store=store, run_chapter=runner, qctx=qctx) == 0
    assert calls["n"] == 2


def test_exhaustion_stops_before_later_chapter(tmp_path: Path):
    store = FakeStore({12: "", 13: ""})
    qctx = _soldier_ctx()
    runs: list[int] = []

    def runner(_sid: str, ch: int) -> int:
        runs.append(ch)
        store.chapters[ch] = ""  # always fail
        return 1

    cfg = GatedConfig(
        story_id="test",
        window=5,
        max_remake=1,
        progress_jsonl=tmp_path / "p.jsonl",
        allow_audio_jobs=True,
    )
    assert run_gated(cfg, store=store, run_chapter=runner, qctx=qctx) == 1
    assert runs == [12, 12]  # initial + remake; never touches 13
    assert 13 not in store.runs if hasattr(store, "runs") else True


def test_resume_skips_already_clean(tmp_path: Path):
    store = FakeStore({12: CLEAN, 13: ""})
    qctx = _soldier_ctx()
    runs: list[int] = []

    def runner(_sid: str, ch: int) -> int:
        runs.append(ch)
        store.chapters[ch] = CLEAN
        return 0

    cfg = GatedConfig(
        story_id="test",
        window=5,
        max_remake=1,
        progress_jsonl=tmp_path / "p.jsonl",
        allow_audio_jobs=True,
    )
    assert run_gated(cfg, store=store, run_chapter=runner, qctx=qctx) == 0
    assert runs == [13]


def test_audio_preflight_blocks(tmp_path: Path):
    store = FakeStore({12: ""}, audio_jobs=["audio_job status=pending ch=12"])
    qctx = _soldier_ctx()

    def runner(_sid: str, ch: int) -> int:
        raise AssertionError("must not run")

    cfg = GatedConfig(
        story_id="test",
        window=5,
        progress_jsonl=tmp_path / "p.jsonl",
        allow_audio_jobs=False,
    )
    assert run_gated(cfg, store=store, run_chapter=runner, qctx=qctx) == 1


def test_zero_audio_enqueue_driver_has_no_enqueue_symbol():
    import run_novel_bulk_gated as mod

    src = Path(mod.__file__).read_text(encoding="utf-8")
    assert "enqueue_audio" not in src
    assert "enqueue_chapter_job" not in src


def _dlg_en_source(n: int = 12) -> str:
    """EN source with enough dialogue lines to trigger completeness floor."""
    lines = [f'"Line {i}," he said calmly across the infirmary bed.' for i in range(n)]
    return "\n\n".join(lines) + "\n\n" + ("The afternoon light was thin. " * 8)


def _dlg_vi_collapsed() -> str:
    """Vietnamese narrative with almost no dialogue quotes (long enough vs EN)."""
    parts = [
        f"Đoạn tường thuật số {i} mô tả buổi tập và mạng mana trong cơ thể bệnh nhân."
        for i in range(40)
    ]
    return " ".join(parts)


def _dlg_vi_preserved(n: int = 12) -> str:
    """Varied dialogue + narration that does not trip repeated_content."""
    templates = [
        '"Thưa ngài, tôi đã đọc xong hai cuốn sách Cicero giao," tôi nói và đặt chúng lên bàn.',
        '"Ngươi không ngủ đêm qua," ông đáp giọng lạnh. "Đừng để điều đó ảnh hưởng ca trực."',
        '"Nếu một đêm mất ngủ làm hỏng phán đoán, tư cách chiến sĩ của ngươi đáng nghi."',
        '"Đến đây," ông chỉ sang phía giường bệnh. "Dẫn một dòng mana rất nhỏ vào cơ thể anh ta."',
        '"Cuốn sách đã giải thích cảm giác này. Người này thuộc lớp kỹ năng nào?"',
        '"Kinh mạch vùng bụng dưới và giác quan dày hơn — có lẽ trinh sát hoặc cung thủ," tôi trả lời.',
        '"Vậy làm sao xác định chuyên môn kỹ năng chỉ từ cấu trúc mana nội tại?"',
        '"Vì kỹ năng khác nhau định hình cơ thể theo hướng khác nhau," tôi giải thích thêm.',
        '"Vì sao kiến thức ấy quan trọng khi chữa trị bệnh nhân cấp cao?"',
        '"Vì mạng mana trưởng thành hơn đòi hỏi ưu tiên và phương pháp khác," tôi nói.',
        '"Có cần biết chính xác Class và từng kỹ năng riêng của bệnh nhân không?"',
        '"Không. Chỉ cần đánh giá cấu trúc mana để chọn hướng điều trị," tôi kết luận.',
    ]
    lines = templates[:n]
    narr = [
        "Ánh sáng chiều xuyên qua cửa sổ phòng khám, làm nổi bụi trong không khí ẩm.",
        "Tôi lau mồ hôi lòng bàn tay trước khi bước thêm một bước về phía giường.",
        "Mùi thuốc thảo và kim loại cũ lẫn vào nhau khi Cicero mở ngăn kéo hồ sơ.",
        "Bên ngoài hành lang có tiếng bước chân tuần tra đều đặn của hai binh sĩ.",
        "Tôi nhớ lại sơ đồ bảy điểm mana trong sách nền tảng đã đọc suốt đêm qua.",
        "Một bệnh nhân khác rên nhẹ phía góc phòng rồi lại im tiếng thở dài.",
        "Cicero gật nhẹ như đang chấm điểm từng câu trả lời của tôi trong đầu.",
        "Tôi cố giữ vai thẳng, dù cổ vẫn cứng sau nhiều giờ cúi trên trang sách.",
    ]
    return "\n\n".join(lines + narr)


def test_bulk_collapsed_dialogue_is_saved_dirty(monkeypatch):
    monkeypatch.setenv("QUALITY_GATE_MODE", "bulk")
    qctx = _soldier_ctx()
    src = _dlg_en_source(12)
    snap = ChapterSnap(
        71, "x", _dlg_vi_collapsed(), is_polished=True, raw=src, source_language="en"
    )
    outcome, codes = classify_outcome(snap, qctx)
    assert outcome == OUTCOME_SAVED_DIRTY
    assert any(c.startswith("structure_drift:dialogue_lines") for c in codes)
    assert candidate_from_snap(snap, qctx) is True


def test_bulk_healthy_dialogue_is_saved_clean(monkeypatch):
    monkeypatch.setenv("QUALITY_GATE_MODE", "bulk")
    qctx = _soldier_ctx()
    src = _dlg_en_source(12)
    snap = ChapterSnap(
        72, "x", _dlg_vi_preserved(12), is_polished=True, raw=src, source_language="en"
    )
    outcome, codes = classify_outcome(snap, qctx)
    assert outcome == OUTCOME_SAVED_CLEAN, codes
    assert codes == []
    assert candidate_from_snap(snap, qctx) is False


def test_bulk_collapsed_triggers_remake(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("QUALITY_GATE_MODE", "bulk")
    src = _dlg_en_source(12)
    qctx = _soldier_ctx()
    calls = {"n": 0}

    class StoreWithRaw(FakeStore):
        def __init__(self):
            super().__init__({71: _dlg_vi_collapsed()})
            self.raws = {71: src}

        def fetch(self, ch: int) -> ChapterSnap | None:
            snap = super().fetch(ch)
            if snap is None:
                return None
            return ChapterSnap(
                snap.chapter_number,
                snap.chapter_id,
                snap.polished,
                is_polished=snap.is_polished,
                raw=self.raws.get(ch, ""),
                source_language="en",
            )

    store = StoreWithRaw()

    def runner(_sid: str, ch: int) -> int:
        calls["n"] += 1
        if calls["n"] == 1:
            store.chapters[ch] = _dlg_vi_collapsed()
            return 0
        store.chapters[ch] = _dlg_vi_preserved(12)
        return 0

    cfg = GatedConfig(
        story_id="test",
        window=5,
        max_remake=1,
        progress_jsonl=tmp_path / "p.jsonl",
        allow_audio_jobs=True,
    )
    assert run_gated(cfg, store=store, run_chapter=runner, qctx=qctx) == 0
    assert calls["n"] == 2
    assert candidate_from_snap(store.fetch(71), qctx) is False


def test_gate_error_not_saved_clean(monkeypatch):
    monkeypatch.setenv("QUALITY_GATE_MODE", "bulk")
    import bulk_objective_gate as bog
    import check_translation_quality as ctq

    def boom(*_a, **_k):
        raise RuntimeError("forced")

    monkeypatch.setattr(ctq, "check_polished_quality", boom)
    qctx = _soldier_ctx()
    codes = bog.evaluate_persisted_objective(CLEAN, "", qctx=qctx)
    assert any(c.startswith("pipeline_gate_error:quality") for c in codes)
    snap = ChapterSnap(1, "x", CLEAN, is_polished=True)
    # Patch evaluate used by driver
    monkeypatch.setattr(
        "run_novel_bulk_gated.evaluate_bulk_objective",
        lambda *a, **k: codes,
    )
    outcome, ocodes = classify_outcome(snap, qctx)
    assert outcome == OUTCOME_SAVED_DIRTY
    assert ocodes


def test_unpolished_long_stale_is_not_saved(monkeypatch):
    monkeypatch.delenv("QUALITY_GATE_MODE", raising=False)
    qctx = _soldier_ctx()
    snap = ChapterSnap(1, "x", CLEAN * 5, is_polished=False)
    outcome, _ = classify_outcome(snap, qctx)
    assert outcome == OUTCOME_NOT_SAVED
    assert candidate_from_snap(snap, qctx) is True


def test_lang_filter_skips_vi_and_empty_raw(tmp_path: Path):
    from run_novel_bulk_gated import lang_allowed, list_candidates

    qctx = _soldier_ctx()
    store = FakeStore({1: "", 2: "", 3: ""})
    # Override: ch1 VI, ch2 empty raw EN, ch3 OK EN unpolished
    base = store.fetch

    def fetch(ch: int):
        snap = base(ch)
        assert snap is not None
        if ch == 1:
            snap.source_language = "vi"
        elif ch == 2:
            snap.raw = ""
            snap.source_language = "en"
        return snap

    store.fetch = fetch  # type: ignore[method-assign]
    cfg = GatedConfig(
        story_id="test",
        progress_jsonl=tmp_path / "p.jsonl",
        allow_audio_jobs=True,
        require_raw_langs=("en",),
        exclude_raw_langs=("vi",),
        require_raw_text=True,
        plan_only=True,
    )
    ok, reason = lang_allowed(store.fetch(1), cfg)
    assert not ok and ("excluded" in reason or "not in" in reason)
    ok, reason = lang_allowed(store.fetch(2), cfg)
    assert not ok and reason == "empty_raw"
    assert list_candidates(store, qctx, cfg) == [3]
    assert run_gated(cfg, store=store, run_chapter=lambda *_: 0, qctx=qctx) == 0
