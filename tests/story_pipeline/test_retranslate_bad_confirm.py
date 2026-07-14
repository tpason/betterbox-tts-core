"""M6: --retranslate-bad must not wipe without --confirm."""
from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "story_pipeline"))

from check_translation_quality import retranslate_bad_chapters  # noqa: E402


def _rows() -> list[dict]:
    return [{"chapter_id": "ch-1", "chapter_number": 1, "story_id": "story-1", "polished_text_path": ""}]


def test_retranslate_dry_run_ok_without_confirm() -> None:
    n = retranslate_bad_chapters(_rows(), dry_run=True, confirm=False)
    assert n == 1


def test_retranslate_refuses_without_confirm() -> None:
    n = retranslate_bad_chapters(_rows(), dry_run=False, confirm=False)
    assert n == 0


@patch("check_translation_quality.connect")
@patch("quality_remediation._bulk_mode_blocks_repair", return_value=False)
def test_retranslate_with_confirm_writes(mock_bulk, mock_connect) -> None:
    conn = MagicMock()
    mock_connect.return_value.__enter__.return_value = conn

    def _execute(sql, *_a, **_k):
        result = MagicMock()
        sql_l = str(sql).lower()
        if "returning chapter_id" in sql_l:
            result.fetchall.return_value = [{"chapter_id": "ch-1"}]
        else:
            result.fetchall.return_value = []
        return result

    conn.execute.side_effect = _execute
    n = retranslate_bad_chapters(_rows(), dry_run=False, confirm=True, story_id="story-1")
    assert n == 1
    mock_bulk.assert_called()
    assert conn.execute.call_count >= 2


@patch("quality_remediation._bulk_mode_blocks_repair", return_value=True)
def test_retranslate_blocked_by_bulk_guard(mock_bulk) -> None:
    n = retranslate_bad_chapters(_rows(), dry_run=False, confirm=True, story_id="bulk-story")
    assert n == 0
    mock_bulk.assert_called()
