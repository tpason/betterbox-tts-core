"""Phase C chapter quality verifier tests — no Ollama/DB required."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = Path(__file__).resolve().parent
for p in (str(SCRIPT_DIR), str(ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)

from chapter_quality_verifier import verify_chapter_text


STORY_ID = "1a1af87a-e85e-476f-87b7-1aeac2dadb1d"


def test_residual_placeholder_blocks():
    text = "Seo Eun-hyun đi vào __ENT_doan_son__. " + ("Lorem vipsum. " * 20)
    report = verify_chapter_text(text, genre="korean_cultivation", story_id=STORY_ID)
    assert any("entity_placeholder_residual" in b for b in report.blocking)


def test_relation_rough_warns_on_mentor_pair():
    # Build a long-enough chapter-like string with mentor names + mày
    body = (
        "Kim Young-hoon nhìn Seo Eun-hyun rồi nói: mày im đi! "
        "Seo Eun-hyun cúi đầu. " * 8
    )
    report = verify_chapter_text(
        body,
        genre="korean_cultivation",
        story_id=STORY_ID,
    )
    assert report.blocking == [] or not any("residual" in b for b in report.blocking)
    assert any("register:" in w for w in report.warnings)


def test_clean_text_no_blocking():
    text = (
        "Seo Eun-hyun ngồi im. Kim Young-hoon gật đầu: cậu làm tốt lắm. "
        "Hai người tiếp tục hành trình. " * 10
    )
    report = verify_chapter_text(
        text,
        genre="korean_cultivation",
        story_id=STORY_ID,
    )
    assert report.blocking == []
