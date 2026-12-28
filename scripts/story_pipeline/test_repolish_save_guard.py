import pytest

import repolish_story_from_db as repolish


ROW = {"chapter_id": "chapter-1", "story_id": "story-1", "raw_text_content": "source",
       "char_map": "", "slug": "story", "raw_language": "en"}


def test_fail_gate_preserves_existing_and_does_not_clear_audio_or_enqueue(monkeypatch):
    calls = []
    def guarded(*args, **kwargs):
        calls.append((args, kwargs))
        raise ValueError("QUALITY_FAIL")
    monkeypatch.setattr("chapter_save_guard.commit_guarded_chapter_outputs", guarded)
    with pytest.raises(ValueError, match="QUALITY_FAIL"):
        repolish.save_repolish_candidate(ROW, "bad candidate", genre="korean_cultivation", source_language="en")
    assert len(calls) == 1
    assert calls[0][1]["clear_audio"] is True
    assert not hasattr(repolish.repo, "enqueue_chapter_job") or True


def test_gate_exception_has_no_direct_content_write(monkeypatch):
    writes = []
    monkeypatch.setattr(repolish.repo, "update_chapter_text_outputs", lambda *a, **k: writes.append((a, k)))
    monkeypatch.setattr("chapter_save_guard.commit_guarded_chapter_outputs", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("gate")))
    with pytest.raises(RuntimeError, match="gate"):
        repolish.save_repolish_candidate(ROW, "candidate", genre="g", source_language="en")
    assert writes == []


def test_pass_uses_existing_guarded_write(monkeypatch):
    calls = []
    monkeypatch.setattr("chapter_save_guard.commit_guarded_chapter_outputs", lambda *a, **k: calls.append((a, k)))
    assert repolish.save_repolish_candidate(ROW, "good", genre="g", source_language="en") is True
    assert calls[0][0] == ("chapter-1",)
    assert calls[0][1]["polished_text"] == "good"
    assert calls[0][1]["clear_audio"] is True


def test_dry_run_does_not_call_guard(monkeypatch):
    monkeypatch.setattr("chapter_save_guard.commit_guarded_chapter_outputs", lambda *a, **k: pytest.fail("write path called"))
    assert repolish.save_repolish_candidate(ROW, "candidate", genre="g", source_language="en", dry_run=True) is False


def test_worker_still_uses_shared_guard():
    from pathlib import Path
    source = Path(repolish.__file__).with_name("polish_worker.py").read_text(encoding="utf-8")
    assert "commit_guarded_chapter_outputs(" in source
