from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from scripts.story_pipeline import audio_segment_worker_vieneu as worker
from scripts.story_pipeline.vieneu_voice_profiles import (
    canonicalize_voice_key,
    is_catalog_voice_key,
    reference_audio_voice_key,
)


def _args(**kwargs):
    base = dict(
        voice_key="preset_thien_tam_duc",
        voice="Thiền Tâm Đức",
        voice_profile="preset_thien_tam_duc",
        reference_audio=None,
        reference_text=None,
        emotion="natural",
        temperature=0.8,
        top_k=25,
        top_p=0.95,
        max_new_frames=300,
        repetition_penalty=1.2,
        max_chars=384,
        watermark=False,
        legacy_hard_trim=False,
        trim_threshold=0.006,
        trim_margin_ms=100,
        edge_fade_in_ms=5,
        edge_fade_out_ms=8,
        output_root="/tmp/seg",
        audio_dir="/tmp/audio",
        retry_delay=1,
        min_free_ram_gb=0,
        max_cpu_percent=100,
        resource_wait_seconds=0,
        cpu_measure_seconds=0.01,
        min_free_vram_gb=0,
    )
    base.update(kwargs)
    return SimpleNamespace(**base)


def test_reference_audio_voice_key_is_stable(tmp_path: Path):
    wav = tmp_path / "ref.wav"
    wav.write_bytes(b"RIFF")
    a = reference_audio_voice_key(str(wav), "xin chào")
    b = reference_audio_voice_key(str(wav), "xin chào")
    c = reference_audio_voice_key(str(wav), "khác")
    assert a == b
    assert a.startswith("ref_")
    assert a != c
    assert not is_catalog_voice_key(a)


def test_resolve_job_rejects_preset_key_with_reference_audio(tmp_path: Path):
    wav = tmp_path / "clone.wav"
    wav.write_bytes(b"x")
    expected = reference_audio_voice_key(str(wav.resolve()))
    args = _args(reference_audio=str(wav.resolve()), voice_key=expected)
    job = {"id": "j1", "chapter_id": "c1", "payload": {"voice_key": "preset_thien_tam_duc"}}
    with pytest.raises(RuntimeError, match="reference-audio identity mismatch"):
        worker.resolve_job_voice_key(job, args)


def test_resolve_job_accepts_matching_ref_key(tmp_path: Path):
    wav = tmp_path / "clone.wav"
    wav.write_bytes(b"x")
    expected = reference_audio_voice_key(str(wav.resolve()))
    args = _args(reference_audio=str(wav.resolve()), voice_key=expected)
    job = {"id": "j1", "chapter_id": "c1", "payload": {"voice_key": expected}}
    raw, key = worker.resolve_job_voice_key(job, args)
    assert key == expected == raw


def test_legacy_pending_migrates_and_does_not_false_complete(monkeypatch):
    completed = []
    migrated = {"moved": 1, "skipped_ready": 0}
    pending_by_key = {
        "preset_binh_an": [{"id": "s-legacy", "segment_index": 0, "text_content": "a", "text_hash": "h"}],
        "preset_thanh_binh": [],
    }

    def list_pending(chapter_id, *, voice_key):
        return list(pending_by_key.get(voice_key, []))

    def migrate(chapter_id, *, from_voice_key, to_voice_key):
        rows = pending_by_key.pop(from_voice_key, [])
        pending_by_key[to_voice_key] = [
            {**r, "id": "s-new", "voice_key": to_voice_key} for r in rows
        ]
        return migrated

    monkeypatch.setattr(worker.repo, "list_pending_chapter_audio_segments", list_pending)
    monkeypatch.setattr(worker.repo, "migrate_pending_audio_segments_voice_key", migrate)
    monkeypatch.setattr(worker.repo, "merge_story_job_payload", lambda *a, **k: {})
    monkeypatch.setattr(worker.repo, "complete_story_job", lambda *a, **k: completed.append((a, k)))
    monkeypatch.setattr(worker, "stitch_chapter_audio", lambda *a, **k: None)
    monkeypatch.setattr(worker, "_build_final_output_path", lambda *a, **k: None)
    monkeypatch.setattr(worker, "wait_for_system_capacity", lambda *a, **k: None)
    monkeypatch.setattr(worker, "get_vieneu_sample_rate", lambda tts: 48_000)
    monkeypatch.setattr(
        worker,
        "synthesize_segment",
        lambda *a, **k: (__import__("numpy").zeros(100, dtype="float32"), 0.01, 1, 1),
    )
    monkeypatch.setattr(worker.sf, "write", lambda *a, **k: None)
    monkeypatch.setattr(worker.subprocess, "run", lambda *a, **k: None)
    monkeypatch.setattr(worker.repo, "mark_chapter_audio_segment_running", lambda sid: {"id": sid})
    monkeypatch.setattr(
        worker.repo,
        "complete_chapter_audio_segment",
        lambda *a, **k: {"id": "ok"},
    )

    job = {
        "id": "job-1",
        "chapter_id": "chap-1",
        "payload": {"voice_key": "preset_binh_an", "segment_count": 1},
    }
    worker.process_job(job, tts=MagicMock(), args=_args())

    assert canonicalize_voice_key("preset_binh_an") == "preset_thanh_binh"
    assert pending_by_key.get("preset_binh_an", []) == []
    assert completed
    assert completed[0][1]["result_payload"]["voice_key"] == "preset_thanh_binh"
    assert completed[0][1]["result_payload"].get("ready_segments") == 1
    assert completed[0][1]["result_payload"].get("segments") != "already_ready"


def test_legacy_stranded_without_migrate_raises(monkeypatch):
    monkeypatch.setattr(
        worker.repo,
        "migrate_pending_audio_segments_voice_key",
        lambda *a, **k: {"moved": 0, "skipped_ready": 0},
    )
    monkeypatch.setattr(
        worker.repo,
        "list_pending_chapter_audio_segments",
        lambda chapter_id, *, voice_key: (
            [{"id": "legacy"}] if voice_key == "preset_binh_an" else []
        ),
    )
    completed = []
    monkeypatch.setattr(worker.repo, "complete_story_job", lambda *a, **k: completed.append(1))
    monkeypatch.setattr(worker, "_build_final_output_path", lambda *a, **k: None)

    job = {"id": "j", "chapter_id": "c", "payload": {"voice_key": "preset_binh_an"}}
    with pytest.raises(RuntimeError, match="still under legacy"):
        worker.process_job(job, tts=MagicMock(), args=_args())
    assert completed == []


def test_cli_voice_profile_mismatch_fails(monkeypatch, tmp_path):
    monkeypatch.setattr(
        "sys.argv",
        [
            "audio_segment_worker_vieneu.py",
            "--once",
            "--voice-key",
            "preset_thien_tam_duc",
            "--voice-profile",
            "preset_thanh_binh",
            "--min-free-ram-gb",
            "0",
            "--min-free-vram-gb",
            "0",
            "--max-cpu-percent",
            "100",
        ],
    )
    with pytest.raises(SystemExit, match="must equal"):
        worker.main()
