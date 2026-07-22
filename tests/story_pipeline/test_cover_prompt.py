"""Unit tests for cover prompt helpers (no network)."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = ROOT / "scripts" / "story_pipeline"
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from cover_prompt import (  # noqa: E402
    DEFAULT_NEGATIVE,
    GENRE_TIEN_HIEP,
    GENRE_WESTERN_FANTASY,
    build_final_prompts,
    parse_prompt_json,
    uses_ink_lora,
    workflow_name_for_genre,
)
from comfyui_client import load_workflow, patch_cover_workflow  # noqa: E402


def test_ink_lora_genres() -> None:
    assert uses_ink_lora(GENRE_TIEN_HIEP) is True
    assert uses_ink_lora(GENRE_WESTERN_FANTASY) is False
    assert workflow_name_for_genre(GENRE_TIEN_HIEP) == "cover_sdxl_ink_api.json"
    assert workflow_name_for_genre(GENRE_WESTERN_FANTASY) == "cover_sdxl_api.json"


def test_parse_prompt_json_clean() -> None:
    raw = '{"positive": "a knight on a hill at dusk, oil painting", "negative": "blurry"}'
    out = parse_prompt_json(raw)
    assert "knight" in out["positive"]
    assert out["negative"] == "blurry"


def test_parse_prompt_json_fenced_and_think() -> None:
    raw = """
    <think>planning</think>
    ```json
    {"positive": "misty peaks, epic cover", "negative": ""}
    ```
    """
    out = parse_prompt_json(raw)
    assert "misty peaks" in out["positive"]
    assert out["negative"] == DEFAULT_NEGATIVE


def test_build_final_prompts_adds_no_text() -> None:
    final = build_final_prompts(
        GENRE_WESTERN_FANTASY,
        {"positive": "castle on a cliff at sunset", "negative": "lowres"},
    )
    assert "western fantasy" in final["positive"].lower() or "medieval" in final["positive"].lower()
    assert "no text" in final["positive"].lower()
    assert "watermark" in final["negative"].lower()


def test_patch_workflows_load() -> None:
    base = load_workflow("cover_sdxl_api.json")
    patched = patch_cover_workflow(
        base,
        positive="hello",
        negative="bad",
        width=832,
        height=1216,
        seed=42,
        steps=20,
        cfg=7.0,
        filename_prefix="test_cover",
    )
    assert patched["6"]["inputs"]["text"] == "hello"
    assert patched["5"]["inputs"]["width"] == 832
    assert patched["3"]["inputs"]["seed"] == 42

    ink = load_workflow("cover_sdxl_ink_api.json")
    patched_ink = patch_cover_workflow(
        ink,
        positive="ink mountains",
        negative="bad",
        width=832,
        height=1216,
        seed=1,
        steps=28,
        cfg=7.0,
        filename_prefix="ink",
        lora_strength=0.55,
    )
    assert patched_ink["10"]["inputs"]["strength_model"] == 0.55
    assert patched_ink["3"]["inputs"]["model"] == ["10", 0]
