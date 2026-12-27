import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = ROOT / "scripts" / "story_pipeline"
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from verify_context_quality_matrix import (  # noqa: E402
    MATRIX_CASES,
    _issue_bucket,
    load_story_context,
)


def test_matrix_has_char_map_tiers():
    case_ids = {c["case_id"] for c in MATRIX_CASES}
    assert "B_FULL" in case_ids
    assert "C_PARTIAL_GL" in case_ids
    assert "A_NO_CM_HEAVENLY" in case_ids
    assert "VI_NO_CHARMAP" in case_ids


def test_issue_bucket_glossary_drift():
    assert _issue_bucket("term/name drift: `Phép Thuật` (nên là Ma Thuật)") == "term_name_drift"


def test_heavenly_demon_context_loaded():
    try:
        ctx = load_story_context("55a98abd-8584-474b-8385-53e2823f9539")
    except SystemExit as exc:
        if "story not found" not in str(exc):
            raise
        pytest.skip(f"needs the Heavenly Demon story in the database: {exc}")
    assert ctx.char_map_entries >= 50
    assert ctx.glossary_terms >= 50
    assert ctx.char_map_pronoun_conflicts == 0
