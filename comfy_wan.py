"""Animate scene stills into short video clips with Wan2.2 5B in a local ComfyUI.

Used when VIDEO_ENGINE=wan. Runs on the self-hosted runner on the user's PC,
where ComfyUI listens on COMFYUI_URL (default http://127.0.0.1:8188).
Every function fails soft: if ComfyUI is down or a clip fails, the caller keeps
the still image for that scene, so a video is always produced.
"""
import os
import time
import uuid
from pathlib import Path

import requests

COMFY = os.getenv("COMFYUI_URL", "http://127.0.0.1:8188").rstrip("/")
UNET = os.getenv("WAN_UNET", "wan2.2_ti2v_5B_fp16.safetensors")
TEXT_ENCODER = os.getenv("WAN_TEXT_ENCODER", "umt5_xxl_fp8_e4m3fn_scaled.safetensors")
VAE = os.getenv("WAN_VAE", "wan2.2_vae.safetensors")
# Wan2.2 5B's native vertical size. Clips are scaled to 1080x1920 at render time.
WAN_W, WAN_H = 704, 1280
WAN_FPS = 24
# Clip length per scene. Cost is roughly 45 s of GPU per second of clip on an
# RTX 5080 at 20 steps, so 3 s clips keep a 12-scene Short near 18 minutes.
MAX_SECONDS = float(os.getenv("WAN_MAX_SECONDS", "3"))
STEPS = int(os.getenv("WAN_STEPS", "20"))
CFG = float(os.getenv("WAN_CFG", "5"))
CLIP_TIMEOUT = int(os.getenv("WAN_CLIP_TIMEOUT", "600"))
MOTION = os.getenv(
    "WAN_MOTION",
    "smooth natural motion, subtle character movement, slow gentle camera push-in",
)
NEGATIVE = (
    "blurry, low quality, distorted, deformed face, extra limbs, text, letters, "
    "watermark, logo, static image, flicker, overexposed"
)


def available():
    """True if ComfyUI answers and has the Wan models installed."""
    try:
        r = requests.get(f"{COMFY}/system_stats", timeout=5)
        if not r.ok:
            return False
        models = requests.get(f"{COMFY}/models/diffusion_models", timeout=5).json()
        if UNET not in models:
            print(f"  Wan: {UNET} not found in ComfyUI - using still images")
            return False
        return True
    except Exception as e:
        print(f"  Wan: ComfyUI not reachable at {COMFY} ({e}) - using still images")
        return False


def frames_for(seconds):
    """Wan latents need 4n+1 frames."""
    n = max(1, round(min(seconds, MAX_SECONDS) * WAN_FPS / 4))
    return 4 * n + 1


def _upload(image: Path):
    name = f"jarvis_{uuid.uuid4().hex[:10]}{image.suffix or '.jpg'}"
    with open(image, "rb") as f:
        r = requests.post(
            f"{COMFY}/upload/image",
            files={"image": (name, f, "image/jpeg")},
            data={"overwrite": "true", "subfolder": "jarvis"},
            timeout=60,
        )
    r.raise_for_status()
    j = r.json()
    sub = j.get("subfolder") or ""
    return f"{sub}/{j['name']}" if sub else j["name"]


def _graph(image_name, prompt, frames, seed, prefix):
    return {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": UNET, "weight_dtype": "default"}},
        "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": TEXT_ENCODER, "type": "wan", "device": "default"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": VAE}},
        "4": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["2", 0], "text": prompt}},
        "5": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["2", 0], "text": NEGATIVE}},
        "6": {"class_type": "ModelSamplingSD3", "inputs": {"model": ["1", 0], "shift": 8}},
        "12": {"class_type": "LoadImage", "inputs": {"image": image_name}},
        "7": {"class_type": "Wan22ImageToVideoLatent", "inputs": {
            "vae": ["3", 0], "start_image": ["12", 0],
            "width": WAN_W, "height": WAN_H, "length": frames, "batch_size": 1}},
        "8": {"class_type": "KSampler", "inputs": {
            "model": ["6", 0], "positive": ["4", 0], "negative": ["5", 0], "latent_image": ["7", 0],
            "seed": seed, "steps": STEPS, "cfg": CFG, "sampler_name": "uni_pc",
            "scheduler": "simple", "denoise": 1}},
        "9": {"class_type": "VAEDecode", "inputs": {"samples": ["8", 0], "vae": ["3", 0]}},
        "10": {"class_type": "CreateVideo", "inputs": {"images": ["9", 0], "fps": WAN_FPS}},
        "11": {"class_type": "SaveVideo", "inputs": {
            "video": ["10", 0], "filename_prefix": prefix, "format": "auto", "codec": "auto"}},
    }


def animate(image: Path, scene_prompt: str, seconds: float, out_path: Path, seed: int):
    """Turn one still into a clip. Returns True on success; never raises."""
    try:
        t0 = time.time()
        frames = frames_for(seconds)
        name = _upload(image)
        prompt = f"{scene_prompt.strip().rstrip('.')}. {MOTION}, vertical frame"
        prefix = f"jarvis/{time.strftime('%Y%m%d')}_{uuid.uuid4().hex[:6]}"
        r = requests.post(f"{COMFY}/prompt", json={"prompt": _graph(name, prompt, frames, seed, prefix)}, timeout=30)
        r.raise_for_status()
        body = r.json()
        if body.get("node_errors"):
            print(f"  Wan: workflow error {body['node_errors']}")
            return False
        pid = body["prompt_id"]

        entry = None
        while time.time() - t0 < CLIP_TIMEOUT:
            time.sleep(3)
            h = requests.get(f"{COMFY}/history/{pid}", timeout=15).json()
            if pid in h:
                entry = h[pid]
                break
        if not entry:
            print(f"  Wan: clip timed out after {CLIP_TIMEOUT}s")
            requests.post(f"{COMFY}/interrupt", timeout=10)
            return False
        if entry.get("status", {}).get("status_str") != "success":
            print(f"  Wan: clip failed ({entry.get('status', {}).get('status_str')})")
            return False

        files = entry.get("outputs", {}).get("11", {}).get("images") or []
        if not files:
            print("  Wan: no video in ComfyUI output")
            return False
        f = files[0]
        v = requests.get(
            f"{COMFY}/view",
            params={"filename": f["filename"], "subfolder": f.get("subfolder", ""), "type": f.get("type", "output")},
            timeout=120,
        )
        v.raise_for_status()
        out_path.write_bytes(v.content)
        print(f"  Wan: {frames} frames in {time.time() - t0:.0f}s")
        return len(v.content) > 10000
    except Exception as e:
        print(f"  Wan: clip error ({e})")
        return False


def animate_scenes(media, scenes, durations, out_dir: Path, seed: int):
    """Replace still images in `media` with Wan clips where possible.

    media: list of (kind, path) from fetch_media. Stock videos are left alone.
    Stops trying after 2 failures in a row so a broken setup can't stall a run.
    """
    if not available():
        return media
    out_dir.mkdir(parents=True, exist_ok=True)
    fails = 0
    result = list(media)
    for i, (kind, path) in enumerate(media):
        if kind != "image":
            continue
        if fails >= 2:
            print("  Wan: 2 failures in a row - keeping still images for the rest")
            break
        scene = scenes[i] if i < len(scenes) else {}
        prompt = scene.get("prompt", "") if isinstance(scene, dict) else str(scene)
        clip = out_dir / f"wan_{i:02d}.mp4"
        print(f"  scene {i+1}: animating with Wan2.2")
        if animate(path, prompt, durations[i], clip, seed + i):
            result[i] = ("wan", clip)
            fails = 0
        else:
            fails += 1
    return result
