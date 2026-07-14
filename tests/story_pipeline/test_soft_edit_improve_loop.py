"""Unit tests for soft-edit pack improve loop."""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "story_pipeline"))

from soft_edit_improve_loop import (  # noqa: E402
    append_surfaces,
    candidates_from_counts,
    propose_surface_for_phrase,
    scan_stiff_phrases,
)
from soft_voice import load_soft_voice_pack  # noqa: E402


def test_propose_mot_cach_safe() -> None:
    p = propose_surface_for_phrase("một cách hợp lý")
    assert p == {"from": "một cách hợp lý", "to": "hợp lý"}


def test_propose_skips_incomplete_khong() -> None:
    assert propose_surface_for_phrase("một cách không") is None


def test_propose_fixed_calque() -> None:
    p = propose_surface_for_phrase("phơi bày")
    assert p and p["to"] == "lộ ra"


def test_scan_and_candidates_min_count(tmp_path: Path) -> None:
    texts = [
        "Anh ấy làm một cách hợp lý rồi đi. Làm một cách hợp lý lần nữa.",
        "Cô ấy nhìn một cách hợp lý.",
        "Một lần một cách kỳ diệu thôi.",  # count 1 — below min
    ]
    existing = {"một cách kỳ lạ"}  # unrelated
    counts, display = scan_stiff_phrases(texts, existing=existing)
    assert counts[_norm_key("một cách hợp lý")] >= 2
    cands = candidates_from_counts(counts, display, min_count=2, existing=existing)
    assert any(c["from"] == "một cách hợp lý" for c in cands)
    assert not any("kỳ diệu" in c["from"] for c in cands)


def _norm_key(s: str) -> str:
    return s.casefold()


def test_append_surfaces_bumps_version(tmp_path: Path) -> None:
    pack = {
        "version": 4,
        "surface_fixes": [{"from": "một cách dễ dàng", "to": "dễ dàng"}],
    }
    path = tmp_path / "soft_voice_surfaces.json"
    path.write_text(json.dumps(pack, ensure_ascii=False), encoding="utf-8")
    load_soft_voice_pack.cache_clear()
    appended = append_surfaces(
        [{"from": "một cách hợp lý", "to": "hợp lý", "hits": 3}],
        pack_path=path,
    )
    assert appended == [{"from": "một cách hợp lý", "to": "hợp lý"}]
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["version"] == 5
    assert any(x["from"] == "một cách hợp lý" for x in data["surface_fixes"])
    # idempotent
    assert append_surfaces(
        [{"from": "một cách hợp lý", "to": "hợp lý"}],
        pack_path=path,
    ) == []
