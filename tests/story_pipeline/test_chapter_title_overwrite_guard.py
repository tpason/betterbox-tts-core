"""Title overwrite guard for polish_worker.maybe_update_translated_chapter_title."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "story_pipeline"))
sys.path.insert(0, str(ROOT))


def test_existing_title_not_overwritten_without_flag() -> None:
    from polish_worker import maybe_update_translated_chapter_title

    job = {
        "chapter_id": "ch-1",
        "chapter_title": "Tiêu đề đã có",
        "payload": {"chapter_number": 1},
    }
    args = argparse.Namespace(overwrite=False)
    with patch("polish_worker.repo") as repo:
        with patch(
            "scripts.story_pipeline.translate_chapters_from_db.chapter_title_from_content",
            return_value="Tiêu đề mới từ heading",
        ):
            out = maybe_update_translated_chapter_title(job, "Tiêu đề mới từ heading\n\nNội dung.", args)
    assert out == "Tiêu đề đã có"
    repo.update_chapter_title.assert_not_called()


def test_existing_title_overwritten_with_flag() -> None:
    from polish_worker import maybe_update_translated_chapter_title

    job = {
        "chapter_id": "ch-1",
        "chapter_title": "Cũ",
        "payload": {"chapter_number": 1},
    }
    args = argparse.Namespace(overwrite=True)
    with patch("polish_worker.repo") as repo:
        with patch(
            "scripts.story_pipeline.translate_chapters_from_db.chapter_title_from_content",
            return_value="Mới",
        ):
            out = maybe_update_translated_chapter_title(job, "Mới\n\nBody.", args)
    assert out == "Mới"
    repo.update_chapter_title.assert_called_once_with("ch-1", "Mới")


def test_empty_title_can_be_filled() -> None:
    from polish_worker import maybe_update_translated_chapter_title

    job = {
        "chapter_id": "ch-1",
        "chapter_title": "",
        "payload": {"chapter_number": 1},
    }
    args = argparse.Namespace(overwrite=False)
    with patch("polish_worker.repo") as repo:
        with patch(
            "scripts.story_pipeline.translate_chapters_from_db.chapter_title_from_content",
            return_value="Heading",
        ):
            out = maybe_update_translated_chapter_title(job, "Heading\n\nBody.", args)
    assert out == "Heading"
    repo.update_chapter_title.assert_called_once_with("ch-1", "Heading")
