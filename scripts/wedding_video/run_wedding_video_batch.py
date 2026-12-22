#!/usr/bin/env python3
"""Batch Wan 2.2 TI2V 5B wedding story clips via ComfyUI API."""
from __future__ import annotations

import argparse
import copy
import json
import random
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any

import requests

COMFY_URL = "http://127.0.0.1:8188"
COMFY_OUTPUT = Path("/home/yuki/Desktop/python/ComfyUI/output")
COMFY_INPUT = Path("/home/yuki/Desktop/python/ComfyUI/input")
PROJECT_ROOT = Path(__file__).resolve().parents[2]
SHOTS_FILE = Path(__file__).resolve().parent / "shots.json"

STYLE_PRESETS: dict[str, dict[str, str]] = {
    "realistic": {
        "character": (
            "Same Vietnamese couple throughout: man — short black hair, black rectangular glasses, "
            "oval face, warm brown skin; woman — oval face, fair skin, natural gentle features, "
            "consistent identity, photorealistic, cinematic 24fps look, soft natural lighting, "
            "no face morphing, no identity change"
        ),
        "negative": (
            "different faces, face swap, morphing face, deformed face, extra limbs, blurry face, "
            "wrong glasses, missing glasses, cartoon, anime, watermark, text, logo, distorted hands, "
            "duplicate people, age change, ugly, low quality, static image"
        ),
        "scene_prefix": "",
        "image_prefix": "",
        "cfg": "5.0",
        "subdir": "realistic",
    },
    "anime": {
        "character": (
            "Same cute chibi anime Vietnamese couple throughout, consistent kawaii character design: "
            "man — short black hair, soft round face, cute black rectangular glasses, gentle smile; "
            "woman — soft round face, big sparkling gentle eyes, long dark brown hair (short black hair "
            "in early flashback scenes), adorable chibi-influenced proportions, slightly larger expressive "
            "eyes, wholesome healing iyashikei mood, bright soft pastel palette pink cream sky blue mint, "
            "airy luminous daylight, warm comforting atmosphere, soft cel shading clean lineart, gentle "
            "sparkles soft bloom, relaxing slice-of-life romance anime, smooth 24fps animation, same "
            "character model sheet, no identity change"
        ),
        "negative": (
            "photorealistic, live action, real photograph, hyperrealistic, 3D CGI, dark moody horror gritty, "
            "dull desaturated colors, harsh shadows, angst, scary, violent, uncanny, mature realistic proportions, "
            "different faces, face swap, morphing face, deformed face, extra limbs, blurry, wrong glasses, "
            "missing glasses, watermark, text, logo, distorted hands, duplicate people, ugly, low quality, "
            "static frame, noise, grain, western edgy cartoon"
        ),
        "scene_prefix": (
            "Cute chibi anime scene, bright soft pastel illustration, cozy healing iyashikei aesthetic, "
            "wholesome comforting mood, light and airy, gentle warm glow, "
        ),
        "image_prefix": (
            "Cute chibi anime adaptation of reference pose, kawaii soft pastel colors, rounded adorable faces, "
        ),
        "cfg": "7.0",
        "subdir": "cute",
    },
    "3d": {
        "character": (
            "Same 3D animated Vietnamese couple throughout, consistent character model: "
            "man — short black hair, black rectangular glasses, soft friendly face; "
            "woman — gentle expressive face, long dark brown hair (short black hair in early "
            "flashback scenes), modern high-end 3D animated romance film style, smooth CGI "
            "like recent Pixar or Disney shorts, subsurface skin shading, soft global illumination, "
            "bright clean colors, rounded appealing features, fluid natural motion, cinematic 3D "
            "camera, wholesome comforting mood, NOT 2D NOT cel-shaded flat cartoon, same identities, "
            "no face morphing"
        ),
        "scenic_character": (
            "Modern high-quality 3D animated scenic shot, bright soft global illumination, "
            "peaceful healing atmosphere, smooth CGI, wholesome comforting mood, fluid gentle motion"
        ),
        "negative": (
            "2D anime, cel shading, flat cartoon, 90s animation style, hand-drawn sketch, low poly "
            "retro, photorealistic live action, hyperrealistic photograph, dark gritty horror scary, "
            "harsh shadows, uncanny valley, plastic doll, different faces, face swap, morphing face, "
            "deformed face, extra limbs, blurry, wrong glasses, missing glasses, watermark, text, logo, "
            "distorted hands, duplicate people, ugly, low quality, static frame, noise, grain"
        ),
        "scene_prefix": (
            "Modern 3D animated film scene, bright airy lighting, soft comforting atmosphere, "
        ),
        "image_prefix": (
            "3D animated scenic interpretation inspired by reference layout and colors, gentle motion, "
        ),
        "cfg": "6.5",
        "subdir": "3d",
    },
}


def story_output_dir(style: str) -> Path:
    return COMFY_OUTPUT / "wedding_story" / STYLE_PRESETS[style]["subdir"]


FINAL_VIDEO_NAMES: dict[str, str] = {
    "realistic": "wedding_full.mp4",
    "anime": "wedding_full_cute.mp4",
    "3d": "wedding_full_3d.mp4",
}


def probe_duration(path: Path) -> float:
    return float(
        subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(path),
            ],
            text=True,
        ).strip()
    )


def load_shots() -> list[dict[str, Any]]:
    data = json.loads(SHOTS_FILE.read_text(encoding="utf-8"))
    return data["shots"]


def is_comfy_up() -> bool:
    try:
        r = requests.get(f"{COMFY_URL}/system_stats", timeout=5)
        return r.status_code == 200
    except requests.RequestException:
        return False


def build_workflow(
    *,
    positive: str,
    negative: str,
    image_name: str | None,
    filename_prefix: str,
    width: int,
    height: int,
    length: int,
    steps: int,
    seed: int,
    fps: float,
    cfg: float,
) -> dict[str, Any]:
    full_positive = f"{positive.strip()}"
    graph: dict[str, Any] = {
        "unet": {
            "class_type": "UNETLoader",
            "inputs": {
                "unet_name": "wan2.2_ti2v_5B_fp16.safetensors",
                "weight_dtype": "default",
            },
        },
        "clip_loader": {
            "class_type": "CLIPLoader",
            "inputs": {
                "clip_name": "umt5_xxl_fp8_e4m3fn_scaled.safetensors",
                "type": "wan",
                "device": "default",
            },
        },
        "vae_loader": {
            "class_type": "VAELoader",
            "inputs": {"vae_name": "wan2.2_vae.safetensors"},
        },
        "model_sample": {
            "class_type": "ModelSamplingSD3",
            "inputs": {"model": ["unet", 0], "shift": 8},
        },
        "pos": {
            "class_type": "CLIPTextEncode",
            "inputs": {"clip": ["clip_loader", 0], "text": full_positive},
        },
        "neg": {
            "class_type": "CLIPTextEncode",
            "inputs": {"clip": ["clip_loader", 0], "text": negative},
        },
        "latent": {
            "class_type": "Wan22ImageToVideoLatent",
            "inputs": {
                "vae": ["vae_loader", 0],
                "width": width,
                "height": height,
                "length": length,
                "batch_size": 1,
            },
        },
        "sampler": {
            "class_type": "KSampler",
            "inputs": {
                "model": ["model_sample", 0],
                "positive": ["pos", 0],
                "negative": ["neg", 0],
                "latent_image": ["latent", 0],
                "seed": seed,
                "steps": steps,
                "cfg": cfg,
                "sampler_name": "uni_pc",
                "scheduler": "simple",
                "denoise": 1.0,
            },
        },
        "decode": {
            "class_type": "VAEDecode",
            "inputs": {"samples": ["sampler", 0], "vae": ["vae_loader", 0]},
        },
        "create_video": {
            "class_type": "CreateVideo",
            "inputs": {"images": ["decode", 0], "fps": fps},
        },
        "save": {
            "class_type": "SaveVideo",
            "inputs": {
                "video": ["create_video", 0],
                "filename_prefix": filename_prefix,
                "format": "mp4",
                "codec": "h264",
            },
        },
    }
    if image_name:
        graph["load_image"] = {
            "class_type": "LoadImage",
            "inputs": {"image": image_name, "upload": "image"},
        }
        graph["latent"]["inputs"]["start_image"] = ["load_image", 0]
    return graph


def queue_prompt(graph: dict[str, Any]) -> str:
    client_id = str(uuid.uuid4())
    r = requests.post(
        f"{COMFY_URL}/prompt",
        json={"prompt": graph, "client_id": client_id},
        timeout=60,
    )
    if r.status_code != 200:
        raise RuntimeError(f"ComfyUI /prompt failed ({r.status_code}): {r.text[:800]}")
    data = r.json()
    if data.get("node_errors"):
        raise RuntimeError(f"node_errors: {data['node_errors']}")
    prompt_id = data.get("prompt_id")
    if not prompt_id:
        raise RuntimeError(f"missing prompt_id: {data}")
    return str(prompt_id)


def wait_history(prompt_id: str, timeout: float = 1800.0) -> dict[str, Any]:
    deadline = time.time() + timeout
    url = f"{COMFY_URL}/history/{prompt_id}"
    while time.time() < deadline:
        r = requests.get(url, timeout=30)
        r.raise_for_status()
        entry = r.json().get(prompt_id)
        if entry:
            status = (entry.get("status") or {}).get("status_str")
            if status == "error":
                raise RuntimeError(f"prompt failed: {entry.get('status')}")
            outputs = entry.get("outputs") or {}
            if outputs:
                return entry
            if (entry.get("status") or {}).get("completed"):
                raise RuntimeError("completed with no outputs")
        time.sleep(2.0)
    raise TimeoutError(f"timeout waiting for {prompt_id}")


def find_video_file(history: dict[str, Any], prefix: str) -> Path | None:
    outputs = history.get("outputs") or {}
    for payload in outputs.values():
        for vid in payload.get("videos") or []:
            fn = vid.get("filename")
            sub = vid.get("subfolder") or ""
            if fn:
                p = COMFY_OUTPUT / sub / fn if sub else COMFY_OUTPUT / fn
                if p.is_file():
                    return p
    # Fallback: newest mp4 under prefix folder
    folder = COMFY_OUTPUT / prefix
    if folder.is_dir():
        mp4s = sorted(folder.glob("*.mp4"), key=lambda p: p.stat().st_mtime, reverse=True)
        if mp4s:
            return mp4s[0]
    candidates = sorted(
        COMFY_OUTPUT.rglob(f"{prefix.split('/')[-1]}*.mp4"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    return candidates[0] if candidates else None


def free_comfy_memory() -> None:
    try:
        requests.post(
            f"{COMFY_URL}/free",
            json={"unload_models": True, "free_memory": True},
            timeout=30,
        )
    except requests.RequestException:
        pass


def run_shot(
    shot: dict[str, Any],
    *,
    style: str,
    width: int,
    height: int,
    length: int,
    steps: int,
    fps: float,
    use_reference_image: bool,
    story_dir: Path,
) -> Path:
    preset = STYLE_PRESETS[style]
    clip_id = shot["id"]
    image_rel = shot.get("image")
    shot_type = shot.get("type", "couple")
    image_name = None
    scene_prompt = shot["prompt"]
    if preset["scene_prefix"]:
        scene_prompt = f"{preset['scene_prefix']}{scene_prompt}"

    if shot_type == "scenic" and image_rel:
        src = COMFY_INPUT / image_rel
        if not src.is_file():
            raise FileNotFoundError(f"Missing image for {clip_id}: {src}")
        image_name = image_rel
        if preset["image_prefix"]:
            scene_prompt = f"{preset['image_prefix']}{scene_prompt}"
        scenic_tail = preset.get("scenic_character", preset["character"])
        scene_prompt = f"{scene_prompt} {scenic_tail}"
    elif image_rel and use_reference_image:
        src = COMFY_INPUT / image_rel
        if not src.is_file():
            raise FileNotFoundError(f"Missing image for {clip_id}: {src}")
        image_name = image_rel
        if preset["image_prefix"]:
            scene_prompt = f"{preset['image_prefix']}{scene_prompt}"
        scene_prompt = f"{scene_prompt} {preset['character']}"
    else:
        scene_prompt = f"{scene_prompt} {preset['character']}"

    prefix = f"wedding_story/{preset['subdir']}/{clip_id}"
    seed = shot.get("seed", random.randint(1, 2**31 - 1))
    graph = build_workflow(
        positive=scene_prompt,
        negative=preset["negative"],
        image_name=image_name,
        filename_prefix=prefix,
        width=width,
        height=height,
        length=length,
        steps=steps,
        seed=seed,
        fps=fps,
        cfg=float(preset["cfg"]),
    )
    print(f"[{clip_id}] queue seed={seed} image={image_name or 'T2V'}")
    prompt_id = queue_prompt(graph)
    print(f"[{clip_id}] prompt_id={prompt_id} — generating…")
    history = wait_history(prompt_id, timeout=1800.0)
    video_path = find_video_file(history, prefix)
    if not video_path:
        raise RuntimeError(f"No video output for {clip_id}")
    dest = story_dir / f"{clip_id}.mp4"
    story_dir.mkdir(parents=True, exist_ok=True)
    if video_path.resolve() != dest.resolve():
        dest.write_bytes(video_path.read_bytes())
    print(f"[{clip_id}] saved -> {dest}")
    free_comfy_memory()
    return dest


def stitch_clips(clip_paths: list[Path], out_path: Path, list_dir: Path, *, smooth: bool, fade: float) -> None:
    paths = [p for p in clip_paths if p.is_file()]
    if not paths:
        raise ValueError("No clip files to stitch")
    if len(paths) == 1 or not smooth:
        list_file = list_dir / "clips_concat.txt"
        lines = [f"file '{p.resolve()}'" for p in paths]
        list_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(list_file),
                "-c",
                "copy",
                str(out_path),
            ],
            check=True,
        )
        print(f"Stitched (concat) -> {out_path}")
        return

    durations = [probe_duration(p) for p in paths]
    inputs: list[str] = ["ffmpeg", "-y"]
    for p in paths:
        inputs.extend(["-i", str(p)])

    parts: list[str] = []
    prev = "0:v"
    for i in range(1, len(paths)):
        offset = sum(durations[:i]) - i * fade
        out_label = "vout" if i == len(paths) - 1 else f"vx{i}"
        parts.append(
            f"[{prev}][{i}:v]xfade=transition=fade:duration={fade}:offset={max(0.0, offset):.3f}[{out_label}]"
        )
        prev = out_label

    subprocess.run(
        inputs
        + [
            "-filter_complex",
            ";".join(parts),
            "-map",
            "[vout]",
            "-c:v",
            "libx264",
            "-preset",
            "fast",
            "-crf",
            "20",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            str(out_path),
        ],
        check=True,
    )
    print(f"Stitched (xfade {fade}s) -> {out_path}")


def mux_background_music(video_path: Path, music_path: Path, out_path: Path) -> None:
    dur = float(
        subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(video_path),
            ],
            text=True,
        ).strip()
    )
    fade_out = max(0.0, dur - 4.0)
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-i",
            str(video_path),
            "-i",
            str(music_path),
            "-filter_complex",
            f"[1:a]volume=0.38,afade=t=in:st=0:d=2,afade=t=out:st={fade_out}:d=4[a]",
            "-map",
            "0:v:0",
            "-map",
            "[a]",
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-shortest",
            str(out_path),
        ],
        check=True,
    )
    print(f"Music muxed -> {out_path}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate wedding story Wan TI2V clips")
    parser.add_argument("--only", help="Comma-separated shot ids")
    parser.add_argument("--from-id", dest="from_id", help="Start from shot id")
    parser.add_argument("--width", type=int, default=640)
    parser.add_argument("--height", type=int, default=640)
    parser.add_argument("--length", type=int, default=81)
    parser.add_argument("--steps", type=int, default=20)
    parser.add_argument("--fps", type=float, default=24.0)
    parser.add_argument("--stitch", action="store_true", help="Stitch all done clips after run")
    parser.add_argument("--list", action="store_true", help="List shots and exit")
    parser.add_argument(
        "--style",
        choices=sorted(STYLE_PRESETS),
        default="realistic",
        help="Visual style preset (default: realistic)",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Regenerate even if clip file already exists",
    )
    parser.add_argument(
        "--no-reference-image",
        action="store_true",
        help="Skip photo references (pure T2V)",
    )
    parser.add_argument(
        "--reference-image",
        action="store_true",
        help="Use photo references when shot has image (anime default is T2V for chibi look)",
    )
    parser.add_argument(
        "--with-music",
        action="store_true",
        help="After stitch, mux story_data/wedding_video/music/iYuzSlfsgYE.mp3",
    )
    parser.add_argument(
        "--smooth",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Crossfade between clips when stitching (default: on)",
    )
    parser.add_argument(
        "--xfade",
        type=float,
        default=0.65,
        help="Crossfade duration in seconds (default: 0.65)",
    )
    args = parser.parse_args()

    shots = load_shots()
    story_dir = story_output_dir(args.style)
    use_reference_image = not args.no_reference_image
    if args.list:
        for s in shots:
            print(f"{s['id']:12} phase={s['phase']} image={s.get('image') or '-'}")
        return 0

    if not is_comfy_up():
        print("ComfyUI not reachable at", COMFY_URL)
        return 1

    only = {x.strip() for x in args.only.split(",")} if args.only else None
    started = args.from_id is None
    done: list[Path] = []
    errors: list[str] = []

    for shot in shots:
        clip_id = shot["id"]
        if only and clip_id not in only:
            continue
        if not started:
            if clip_id == args.from_id:
                started = True
            else:
                continue
        out = story_dir / f"{clip_id}.mp4"
        if not args.force and out.is_file() and out.stat().st_size > 10000:
            print(f"[{clip_id}] skip existing {out}")
            done.append(out)
            continue
        try:
            done.append(
                run_shot(
                    shot,
                    style=args.style,
                    width=args.width,
                    height=args.height,
                    length=args.length,
                    steps=args.steps,
                    fps=args.fps,
                    use_reference_image=use_reference_image,
                    story_dir=story_dir,
                )
            )
        except Exception as exc:
            print(f"[{clip_id}] ERROR: {exc}")
            errors.append(f"{clip_id}: {exc}")

    if args.stitch and done:
        final_name = FINAL_VIDEO_NAMES.get(args.style, "wedding_full.mp4")
        final_path = story_dir / final_name
        stitch_clips(
            [story_dir / f"{s['id']}.mp4" for s in shots if (story_dir / f"{s['id']}.mp4").is_file()],
            final_path,
            story_dir,
            smooth=args.smooth,
            fade=args.xfade,
        )
        if args.with_music:
            music = PROJECT_ROOT / "story_data/wedding_video/music/iYuzSlfsgYE.mp3"
            if not music.is_file():
                print(f"Music not found: {music}")
            else:
                music_name = final_name.replace(".mp4", "_music.mp4")
                mux_background_music(
                    final_path,
                    music,
                    PROJECT_ROOT / "story_data/wedding_video" / music_name,
                )

    if errors:
        print("Errors:", errors)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
