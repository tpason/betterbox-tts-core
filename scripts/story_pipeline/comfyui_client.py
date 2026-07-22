"""Thin ComfyUI HTTP client for BetterBox cover generation (stdlib + requests)."""
from __future__ import annotations

import copy
import json
import time
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import requests

# Workflow node IDs — must match scripts/story_pipeline/workflows/cover_sdxl*.json
NODE_SAMPLER = "3"
NODE_CHECKPOINT = "4"
NODE_LATENT = "5"
NODE_POSITIVE = "6"
NODE_NEGATIVE = "7"
NODE_SAVE = "9"
NODE_LORA = "10"

DEFAULT_COMFY_URL = "http://127.0.0.1:8188"
DEFAULT_OUTPUT_DIR = Path("/home/yuki/Desktop/python/ComfyUI/output")

WORKFLOWS_DIR = Path(__file__).resolve().parent / "workflows"


class ComfyUIError(RuntimeError):
    pass


def is_up(base_url: str = DEFAULT_COMFY_URL, timeout: float = 5.0) -> bool:
    try:
        r = requests.get(f"{base_url.rstrip('/')}/system_stats", timeout=timeout)
        return r.status_code == 200
    except requests.RequestException:
        return False


def load_workflow(name: str) -> dict[str, Any]:
    path = WORKFLOWS_DIR / name
    if not path.is_file():
        raise ComfyUIError(f"Workflow not found: {path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ComfyUIError(f"Invalid workflow JSON: {path}")
    return data


def patch_cover_workflow(
    graph: dict[str, Any],
    *,
    positive: str,
    negative: str,
    width: int,
    height: int,
    seed: int,
    steps: int,
    cfg: float,
    filename_prefix: str,
    lora_strength: float | None = None,
) -> dict[str, Any]:
    """Return a deep-copied graph with cover parameters patched."""
    out = copy.deepcopy(graph)
    required = (NODE_SAMPLER, NODE_LATENT, NODE_POSITIVE, NODE_NEGATIVE, NODE_SAVE)
    missing = [n for n in required if n not in out]
    if missing:
        raise ComfyUIError(f"Workflow missing nodes: {missing}")

    out[NODE_POSITIVE]["inputs"]["text"] = positive
    out[NODE_NEGATIVE]["inputs"]["text"] = negative
    out[NODE_LATENT]["inputs"]["width"] = int(width)
    out[NODE_LATENT]["inputs"]["height"] = int(height)
    out[NODE_SAMPLER]["inputs"]["seed"] = int(seed)
    out[NODE_SAMPLER]["inputs"]["steps"] = int(steps)
    out[NODE_SAMPLER]["inputs"]["cfg"] = float(cfg)
    out[NODE_SAVE]["inputs"]["filename_prefix"] = filename_prefix

    if lora_strength is not None and NODE_LORA in out:
        out[NODE_LORA]["inputs"]["strength_model"] = float(lora_strength)
        out[NODE_LORA]["inputs"]["strength_clip"] = float(lora_strength)

    return out


def queue_prompt(
    graph: dict[str, Any],
    *,
    base_url: str = DEFAULT_COMFY_URL,
    client_id: str | None = None,
    timeout: float = 60.0,
) -> str:
    client_id = client_id or str(uuid.uuid4())
    payload = {"prompt": graph, "client_id": client_id}
    r = requests.post(f"{base_url.rstrip('/')}/prompt", json=payload, timeout=timeout)
    if r.status_code != 200:
        raise ComfyUIError(f"ComfyUI /prompt failed ({r.status_code}): {r.text[:500]}")
    data = r.json()
    prompt_id = data.get("prompt_id")
    if not prompt_id:
        raise ComfyUIError(f"ComfyUI /prompt missing prompt_id: {data}")
    if data.get("node_errors"):
        raise ComfyUIError(f"ComfyUI node_errors: {data['node_errors']}")
    return str(prompt_id)


def wait_for_history(
    prompt_id: str,
    *,
    base_url: str = DEFAULT_COMFY_URL,
    timeout: float = 600.0,
    poll_interval: float = 1.5,
) -> dict[str, Any]:
    deadline = time.time() + timeout
    url = f"{base_url.rstrip('/')}/history/{prompt_id}"
    while time.time() < deadline:
        r = requests.get(url, timeout=30)
        r.raise_for_status()
        hist = r.json()
        entry = hist.get(prompt_id)
        if entry:
            status_block = entry.get("status") or {}
            status = status_block.get("status_str")
            if status == "error":
                messages = status_block.get("messages") or []
                raise ComfyUIError(f"ComfyUI prompt {prompt_id} failed: {messages[:3]!r}")
            outputs = entry.get("outputs") or {}
            if outputs:
                return entry
            # Completed with no images (failed silently) — fail fast.
            if status_block.get("completed") and not outputs:
                raise ComfyUIError(f"ComfyUI prompt {prompt_id} completed with no output images")
        time.sleep(poll_interval)
    raise ComfyUIError(f"Timed out waiting for ComfyUI prompt {prompt_id} ({timeout}s)")


def first_output_image(history_entry: dict[str, Any]) -> dict[str, str]:
    outputs = history_entry.get("outputs") or {}
    for _node_id, payload in outputs.items():
        images = payload.get("images") or []
        if images:
            img = images[0]
            return {
                "filename": str(img.get("filename") or ""),
                "subfolder": str(img.get("subfolder") or ""),
                "type": str(img.get("type") or "output"),
            }
    raise ComfyUIError("ComfyUI history has no output images")


def read_output_image(
    image_meta: dict[str, str],
    *,
    base_url: str = DEFAULT_COMFY_URL,
    output_dir: Path = DEFAULT_OUTPUT_DIR,
) -> bytes:
    filename = image_meta["filename"]
    subfolder = image_meta.get("subfolder") or ""
    local = output_dir / subfolder / filename if subfolder else output_dir / filename
    if local.is_file():
        return local.read_bytes()

    qs = urlencode(
        {
            "filename": filename,
            "subfolder": subfolder,
            "type": image_meta.get("type") or "output",
        }
    )
    r = requests.get(f"{base_url.rstrip('/')}/view?{qs}", timeout=120)
    if r.status_code != 200:
        raise ComfyUIError(f"ComfyUI /view failed ({r.status_code}) for {filename}")
    return r.content


def free_memory(base_url: str = DEFAULT_COMFY_URL, *, timeout: float = 30.0) -> bool:
    """Best-effort unload. Returns False if /free unavailable (do not fail the run)."""
    try:
        r = requests.post(
            f"{base_url.rstrip('/')}/free",
            json={"unload_models": True, "free_memory": True},
            timeout=timeout,
        )
        return r.status_code == 200
    except requests.RequestException:
        return False


def render_cover(
    graph: dict[str, Any],
    *,
    base_url: str = DEFAULT_COMFY_URL,
    output_dir: Path = DEFAULT_OUTPUT_DIR,
    timeout: float = 600.0,
) -> bytes:
    prompt_id = queue_prompt(graph, base_url=base_url)
    entry = wait_for_history(prompt_id, base_url=base_url, timeout=timeout)
    meta = first_output_image(entry)
    return read_output_image(meta, base_url=base_url, output_dir=output_dir)
