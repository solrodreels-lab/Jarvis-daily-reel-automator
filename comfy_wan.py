"""Animate scene stills into short video clips with Wan2.2 5B in a local ComfyUI.

Used when VIDEO_ENGINE=wan. Runs on the self-hosted runner on the user's PC,
where ComfyUI listens on COMFYUI_URL (default http://127.0.0.1:8188).
Every function fails soft: if ComfyUI is down or a clip fails, the caller keeps
the still image for that scene, so a video is always produced.
"""
import math
import os
import shutil
import subprocess
import time
import uuid
from pathlib import Path

import requests

COMFY = os.getenv("COMFYUI_URL", "http://127.0.0.1:8188").rstrip("/")
UNET = os.getenv("WAN_UNET", "wan2.2_ti2v_5B_fp16.safetensors")
TEXT_ENCODER = os.getenv("WAN_TEXT_ENCODER", "umt5_xxl_fp8_e4m3fn_scaled.safetensors")
VAE = os.getenv("WAN_VAE", "wan2.2_vae.safetensors")
# Render size. 544x960 is about twice as fast as Wan's native 704x1280 and is
# upscaled to 1080x1920 at render time. Cost on an RTX 5080 at 20 steps is about
# 23 s of GPU per second of clip, so a full 12-shot Short is about 25 minutes.
WAN_W = int(os.getenv("WAN_WIDTH", "544"))
WAN_H = int(os.getenv("WAN_HEIGHT", "960"))
WAN_FPS = 24
# Each shot is generated at its full on-screen length (no slow-motion stretch), up to this cap.
MAX_SECONDS = float(os.getenv("WAN_MAX_SECONDS", "5"))
# "t2v" generates every shot as animation from the shot direction (fluid, cartoon-like).
# "i2v" animates the scene's still image instead (closer to the still, much less motion).
WAN_MODE = os.getenv("WAN_MODE", "t2v").strip().lower()
ANIM_STYLE = {
    "cartoon": ("Fluid 2D cartoon animation, smooth expressive Disney-style character animation, "
                "bright saturated colors, clean bold outlines"),
    "anime": ("Fluid stylized 3D anime animation, cel-shaded 3D characters with smooth expressive motion, "
              "cinematic lighting, vibrant colors"),
    "blocky": ("Fluid 3D blocky toy video game animation, characters built from cubes and simple shapes, "
               "smooth lively character motion, bright saturated colors"),
}
STEPS = int(os.getenv("WAN_STEPS", "20"))
# Reusable end-card shots (host waving) are made once per style+outfit at higher
# quality and cached here, e.g. "/mnt/g/Jarvis Wan2.2/cache". Empty = no cache.
CACHE_DIR = os.getenv("WAN_CACHE", "").strip()
CTA_STEPS = int(os.getenv("WAN_CTA_STEPS", "30"))
# The old "host waves goodbye" end card. Off: videos now end on the payoff shot written by the script.
END_WAVE = os.getenv("END_WAVE", "0") == "1"
# Every shot starts from a keyframe drawn in the host picture's art style (1 = on).
STYLE_KEYS = os.getenv("WAN_STYLE_KEYS", "1") == "1"
CTA_SCENE = ("in his bright cartoon science lab studio, the host faces the camera, smiles, waves goodbye "
             "with one hand and then points at the viewer, friendly and upbeat")
CFG = float(os.getenv("WAN_CFG", "5"))
CLIP_TIMEOUT = int(os.getenv("WAN_CLIP_TIMEOUT", "600"))
# Wan2.2 I2V A14B (fp8, two experts) + Lightx2v 4-step LoRAs: much steadier hosts and motion than 5B.
# Same graph JC uses for Frutas IA: 720x1280, 81 frames at 16 fps, 2 high-noise + 2 low-noise steps,
# cfg 1, about 4.3 min per 5 s shot on the RTX 5080. Clips are smoothed to 24 fps afterwards.
# Any shot 14B can't make (models missing, error, timeout, no start image) is made with 5B as before.
WAN_MODEL = os.getenv("WAN_MODEL", "14b").strip().lower()
UNET_14B = os.getenv("WAN_UNET_14B", "wan2.2_i2v_{}_noise_14B_fp8_scaled.safetensors")
LORA_14B = os.getenv("WAN_LORA_14B", "wan2.2_i2v_lightx2v_4steps_lora_v1_{}_noise.safetensors")
VAE_14B = os.getenv("WAN_VAE_14B", "wan_2.1_vae.safetensors")
W14 = int(os.getenv("WAN_14B_WIDTH", "720"))
H14 = int(os.getenv("WAN_14B_HEIGHT", "1280"))
FPS_14B = 16
USE_14B = None  # decided once by available()
NEGATIVE = (
    "static, still image, slideshow, slow motion, frozen pose, blurry, low quality, distorted face, "
    "extra limbs, text, letters, watermark, logo, flicker, photorealistic, live action, "
    "style change, inconsistent art style, morphing character, changing face, changing outfit"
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
        global USE_14B
        if USE_14B is None:
            USE_14B = False
            if WAN_MODEL == "14b":
                need = {"diffusion_models": [UNET_14B.format(n) for n in ("high", "low")],
                        "loras": [LORA_14B.format(n) for n in ("high", "low")], "vae": [VAE_14B]}
                missing = [m for folder, names in need.items() for m in names if not _has_model(folder, m)]
                USE_14B = not missing
                print("  Wan: 14B model ON (5B backup)" if USE_14B else f"  Wan: 14B files missing {missing} - using 5B")
        return True
    except Exception as e:
        print(f"  Wan: ComfyUI not reachable at {COMFY} ({e}) - using still images")
        return False


def frames_for(seconds):
    """Frames to cover the shot's on-screen length. Wan latents need 4n+1 frames."""
    n = max(1, math.ceil(min(seconds, MAX_SECONDS) * WAN_FPS / 4))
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


def _graph(image_name, prompt, frames, seed, prefix, steps=None):
    g = {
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
            "seed": seed, "steps": steps or STEPS, "cfg": CFG, "sampler_name": "uni_pc",
            "scheduler": "simple", "denoise": 1}},
        "9": {"class_type": "VAEDecode", "inputs": {"samples": ["8", 0], "vae": ["3", 0]}},
        "10": {"class_type": "CreateVideo", "inputs": {"images": ["9", 0], "fps": WAN_FPS}},
        "11": {"class_type": "SaveVideo", "inputs": {
            "video": ["10", 0], "filename_prefix": prefix, "format": "auto", "codec": "auto"}},
    }
    if not image_name:  # text to video: no start image
        del g["12"]
        del g["7"]["inputs"]["start_image"]
    return g


def _graph_14b(image_name, prompt, frames, seed, prefix):
    """Wan2.2 I2V A14B fp8 + Lightx2v 4-step: 2 high-noise steps, then 2 low-noise steps, cfg 1."""
    g = {
        "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": TEXT_ENCODER, "type": "wan", "device": "default"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": VAE_14B}},
        "4": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["2", 0], "text": prompt}},
        "5": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["2", 0], "text": NEGATIVE}},
        "12": {"class_type": "LoadImage", "inputs": {"image": image_name}},
        "13": {"class_type": "ImageScale", "inputs": {"image": ["12", 0], "upscale_method": "lanczos",
                                                      "width": W14, "height": H14, "crop": "center"}},
        "7": {"class_type": "WanImageToVideo", "inputs": {
            "positive": ["4", 0], "negative": ["5", 0], "vae": ["3", 0], "start_image": ["13", 0],
            "width": W14, "height": H14, "length": frames, "batch_size": 1}},
        "9": {"class_type": "VAEDecode", "inputs": {"samples": ["8low", 0], "vae": ["3", 0]}},
        "10": {"class_type": "CreateVideo", "inputs": {"images": ["9", 0], "fps": float(FPS_14B)}},
        "11": {"class_type": "SaveVideo", "inputs": {
            "video": ["10", 0], "filename_prefix": prefix, "format": "auto", "codec": "auto"}},
    }
    for n in ("high", "low"):
        hi = n == "high"
        g["1" + n] = {"class_type": "UNETLoader", "inputs": {"unet_name": UNET_14B.format(n), "weight_dtype": "default"}}
        g["l" + n] = {"class_type": "LoraLoaderModelOnly", "inputs": {
            "model": ["1" + n, 0], "lora_name": LORA_14B.format(n), "strength_model": 1.0}}
        g["6" + n] = {"class_type": "ModelSamplingSD3", "inputs": {"model": ["l" + n, 0], "shift": 5.0}}
        g["8" + n] = {"class_type": "KSamplerAdvanced", "inputs": {
            "model": ["6" + n, 0], "positive": ["7", 0], "negative": ["7", 1],
            "latent_image": ["7", 2] if hi else ["8high", 0],
            "add_noise": "enable" if hi else "disable", "noise_seed": seed, "steps": 4, "cfg": 1.0,
            "sampler_name": "euler", "scheduler": "simple", "start_at_step": 0 if hi else 2,
            "end_at_step": 2 if hi else 4, "return_with_leftover_noise": "enable" if hi else "disable"}}
    return g


def _smooth(path: Path):
    """16 fps 14B clip -> 24 fps with motion interpolation (keeps the raw clip if ffmpeg fails)."""
    tmp = path.with_suffix(".24fps.mp4")
    try:
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(path), "-vf",
                        f"minterpolate=fps={WAN_FPS}:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1:scd=none",
                        "-c:v", "libx264", "-preset", "veryfast", "-crf", "14", "-an", str(tmp)],
                       check=True, timeout=300)
        if tmp.stat().st_size > 10000:
            tmp.replace(path)
    except Exception as e:
        print(f"  Wan: 24 fps smoothing skipped ({e})")
        tmp.unlink(missing_ok=True)


def animate(image, prompt: str, seconds: float, out_path: Path, seed: int, steps=None):
    """Make one shot: 14B from the start image when it's on, else (or if 14B fails) 5B. Never raises."""
    if USE_14B and image:
        if _animate(image, prompt, seconds, out_path, seed, steps, big=True):
            _smooth(out_path)
            return True
        print("  Wan: 14B shot failed - making it with 5B instead")
    return _animate(image, prompt, seconds, out_path, seed, steps)


def _animate(image, prompt: str, seconds: float, out_path: Path, seed: int, steps=None, big=False):
    try:
        t0 = time.time()
        if big:
            n = max(1, math.ceil(min(seconds, MAX_SECONDS) * FPS_14B / 4))
            frames = 4 * min(n, 20) + 1   # 81 frames = 5 s at 16 fps, what the 14B model was trained on
        else:
            frames = frames_for(seconds)
        name = _upload(image) if image else None
        prefix = f"jarvis/{time.strftime('%Y%m%d')}_{uuid.uuid4().hex[:6]}"
        graph = _graph_14b(name, prompt, frames, seed, prefix) if big else _graph(name, prompt, frames, seed, prefix, steps)
        r = requests.post(f"{COMFY}/prompt", json={"prompt": graph}, timeout=30)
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
        print(f"  Wan{' 14B' if big else ''}: {frames} frames in {time.time() - t0:.0f}s")
        return len(v.content) > 10000
    except Exception as e:
        print(f"  Wan: clip error ({e})")
        return False


# ---------- shared runner ----------

def _run(graph, out_node, out_path: Path, timeout):
    """Queue a graph, wait, and save its first output file. Returns True on success."""
    t0 = time.time()
    r = requests.post(f"{COMFY}/prompt", json={"prompt": graph}, timeout=30)
    r.raise_for_status()
    body = r.json()
    if body.get("node_errors"):
        print(f"  ComfyUI workflow error {body['node_errors']}")
        return False
    pid = body["prompt_id"]
    entry = None
    while time.time() - t0 < timeout:
        time.sleep(2)
        h = requests.get(f"{COMFY}/history/{pid}", timeout=15).json()
        if pid in h:
            entry = h[pid]
            break
    if not entry:
        requests.post(f"{COMFY}/interrupt", timeout=10)
        print(f"  ComfyUI job timed out after {timeout}s")
        return False
    if entry.get("status", {}).get("status_str") != "success":
        print(f"  ComfyUI job failed ({entry.get('status', {}).get('status_str')})")
        return False
    outs = entry.get("outputs", {}).get(out_node, {})
    files = next((v for v in outs.values() if isinstance(v, list) and v and isinstance(v[0], dict) and "filename" in v[0]), None)
    if not files:
        print("  ComfyUI job produced no file")
        return False
    f = files[0]
    v = requests.get(f"{COMFY}/view", params={"filename": f["filename"], "subfolder": f.get("subfolder", ""),
                                              "type": f.get("type", "output")}, timeout=120)
    v.raise_for_status()
    out_path.write_bytes(v.content)
    return len(v.content) > 5000


def _has_model(folder, name):
    try:
        return name in requests.get(f"{COMFY}/models/{folder}", timeout=5).json()
    except Exception:
        return False


# ---------- consistent host: Qwen Image Edit 2511 places the reference character in each shot ----------

QWEN_EDIT = os.getenv("QWEN_EDIT_UNET", "qwen_image_edit_2511_int8_convrot.safetensors")
QWEN_TE = "qwen_2.5_vl_7b_fp8_scaled.safetensors"
QWEN_VAE = "qwen_image_vae.safetensors"
QWEN_LORA = "Qwen-Image-Edit-2511-Lightning-4steps-V1.0-bf16.safetensors"
_host_uploads = {}


def host_ready():
    return _has_model("diffusion_models", QWEN_EDIT) and _has_model("loras", QWEN_LORA)


def style_frame(ref: Path, scene_text: str, look: str, out_path: Path, seed: int):
    """Keyframe for a shot WITHOUT the host, drawn in the host picture's exact art style,
    so every shot of the video looks like the same cartoon. Never raises."""
    prompt = (f"Use this picture only as the art-style reference: copy only how it is drawn and ignore what it shows "
              f"(its room, objects, sky and background). Draw a completely new picture in exactly the same "
              f"art style: the same outlines, colors, shading, rendering and level of detail. The new picture shows: "
              f"{scene_text.strip().rstrip('.')}. The character from the reference is NOT in the new picture, "
              f"and no other people or characters are in it either. "
              f"Full vertical 9:16 frame with a fully painted background, never transparent or a checkerboard pattern, no text, letters or logos.")
    return place_host(ref, scene_text, look, out_path, seed, prompt=prompt)


# Owner's rule (2026-12-09): the co-host is a woman and never gets a beard; the host never gets glasses. Image models
# swap features between two reference pictures (v1 anime set gave her a beard), so every host keyframe says it.
def _identity(ref, who):
    name = Path(str(ref)).name.lower()
    if name.startswith("cohost"):
        return (f"The woman in {who} has a smooth face: NO beard, NO mustache, no stubble, no facial hair at all; "
                f"she keeps her glasses, gold hoop earrings and long straight black hair. ") if who != "This character" else (
               "She is a woman with a smooth face: NO beard, NO mustache, no stubble, no facial hair at all; she keeps "
               "her glasses, gold hoop earrings and long straight black hair. ")
    if name.startswith("host"):
        return (f"The man in {who} keeps his thick full black beard and wears NO glasses. ") if who != "This character" else (
               "He keeps his thick full black beard and wears NO glasses. ")
    return ""


def place_host(ref: Path, scene_text: str, look: str, out_path: Path, seed: int, prompt=None, ref2: Path = None):
    """Keyframe with the exact reference character placed into the scene. With ref2, both hosts are placed
    from their own pictures (so the second one is never invented). Never raises."""
    try:
        if ref not in _host_uploads:
            _host_uploads[ref] = _upload(ref)
        if ref2 is not None and ref2 not in _host_uploads:
            _host_uploads[ref2] = _upload(ref2)
        if ref2 is not None and not prompt:
            prompt = (f"Picture 1 and picture 2 show the two hosts of the show. Keep BOTH exactly as they are: same faces, "
                      f"hair, skin tone, glasses, jewelry, proportions and exactly the same outfits as in their pictures "
                      f"(ignore any other clothing the scene mentions). {_identity(ref, 'picture 1')}"
                      f"{_identity(ref2, 'picture 2')}Never swap features between them. "
                      f"Put both of them together in a new scene, the one "
                      f"from picture 1 in front and talking: {scene_text.strip().rstrip('.')}. {look}. "
                      f"They are two different people and both must be clearly visible: never two copies of the same "
                      f"person, and no other people in the picture. Full vertical 9:16 frame with a fully painted background "
                      f"(never transparent or a checkerboard), no text.")
        prompt = prompt or (f"Keep this exact character: same face, hair, glasses, jewelry, colors and proportions, and "
                  f"EXACTLY the same outfit as in the picture (ignore any other clothing the scene mentions). "
                  f"{_identity(ref, 'This character')}"
                  f"Place this character in a new scene: {scene_text.strip().rstrip('.')}. {look}. "
                  f"This character is the only person in the picture: no other people. "
                  f"Full vertical 9:16 frame with a fully painted background (never transparent or a "
                  f"checkerboard), dynamic pose, no text.")
        g = {
            "1": {"class_type": "LoadImage", "inputs": {"image": _host_uploads[ref]}},
            "2": {"class_type": "FluxKontextImageScale", "inputs": {"image": ["1", 0]}},
            "3": {"class_type": "UNETLoader", "inputs": {"unet_name": QWEN_EDIT, "weight_dtype": "default"}},
            "4": {"class_type": "ModelSamplingAuraFlow", "inputs": {"model": ["3", 0], "shift": 3.1}},
            "5": {"class_type": "CFGNorm", "inputs": {"model": ["4", 0], "strength": 1}},
            "6": {"class_type": "LoraLoaderModelOnly", "inputs": {"model": ["5", 0], "lora_name": QWEN_LORA, "strength_model": 1}},
            "7": {"class_type": "CLIPLoader", "inputs": {"clip_name": QWEN_TE, "type": "qwen_image", "device": "default"}},
            "8": {"class_type": "VAELoader", "inputs": {"vae_name": QWEN_VAE}},
            "9": {"class_type": "TextEncodeQwenImageEditPlus", "inputs": {"clip": ["7", 0], "vae": ["8", 0], "image1": ["2", 0], "prompt": prompt}},
            "10": {"class_type": "TextEncodeQwenImageEditPlus", "inputs": {"clip": ["7", 0], "vae": ["8", 0], "image1": ["2", 0], "prompt": ""}},
            "11": {"class_type": "FluxKontextMultiReferenceLatentMethod", "inputs": {"conditioning": ["9", 0], "reference_latents_method": "index_timestep_zero"}},
            "12": {"class_type": "FluxKontextMultiReferenceLatentMethod", "inputs": {"conditioning": ["10", 0], "reference_latents_method": "index_timestep_zero"}},
            "13": {"class_type": "VAEEncode", "inputs": {"pixels": ["2", 0], "vae": ["8", 0]}},
            "14": {"class_type": "KSampler", "inputs": {"model": ["6", 0], "positive": ["11", 0], "negative": ["12", 0],
                   "latent_image": ["13", 0], "seed": seed, "steps": 4, "cfg": 1, "sampler_name": "euler",
                   "scheduler": "simple", "denoise": 1}},
            "15": {"class_type": "VAEDecode", "inputs": {"samples": ["14", 0], "vae": ["8", 0]}},
            "16": {"class_type": "SaveImage", "inputs": {"images": ["15", 0], "filename_prefix": "jarvis/key"}},
        }
        if ref2 is not None:
            g["17"] = {"class_type": "LoadImage", "inputs": {"image": _host_uploads[ref2]}}
            g["18"] = {"class_type": "FluxKontextImageScale", "inputs": {"image": ["17", 0]}}
            g["9"]["inputs"]["image2"] = ["18", 0]
            g["10"]["inputs"]["image2"] = ["18", 0]
        return _run(g, "16", out_path, 300)
    except Exception as e:
        print(f"  host keyframe error ({e})")
        return False


def edit(images, prompt: str, out_path: Path, seed: int, steps: int = 4):
    """Qwen Image Edit with up to 3 input pictures (picture 1, 2, 3 in the prompt). Never raises."""
    try:
        g = {
            "3": {"class_type": "UNETLoader", "inputs": {"unet_name": QWEN_EDIT, "weight_dtype": "default"}},
            "4": {"class_type": "ModelSamplingAuraFlow", "inputs": {"model": ["3", 0], "shift": 3.1}},
            "5": {"class_type": "CFGNorm", "inputs": {"model": ["4", 0], "strength": 1}},
            "6": {"class_type": "LoraLoaderModelOnly", "inputs": {"model": ["5", 0], "lora_name": QWEN_LORA, "strength_model": 1}},
            "7": {"class_type": "CLIPLoader", "inputs": {"clip_name": QWEN_TE, "type": "qwen_image", "device": "default"}},
            "8": {"class_type": "VAELoader", "inputs": {"vae_name": QWEN_VAE}},
        }
        pos = {"clip": ["7", 0], "vae": ["8", 0], "prompt": prompt}
        neg = {"clip": ["7", 0], "vae": ["8", 0], "prompt": ""}
        for k, img in enumerate(images[:3], 1):
            g[f"2{k}"] = {"class_type": "LoadImage", "inputs": {"image": _upload(Path(img))}}
            g[f"3{k}"] = {"class_type": "FluxKontextImageScale", "inputs": {"image": [f"2{k}", 0]}}
            pos[f"image{k}"] = neg[f"image{k}"] = [f"3{k}", 0]
        g["9"] = {"class_type": "TextEncodeQwenImageEditPlus", "inputs": pos}
        g["10"] = {"class_type": "TextEncodeQwenImageEditPlus", "inputs": neg}
        g["11"] = {"class_type": "FluxKontextMultiReferenceLatentMethod", "inputs": {"conditioning": ["9", 0], "reference_latents_method": "index_timestep_zero"}}
        g["12"] = {"class_type": "FluxKontextMultiReferenceLatentMethod", "inputs": {"conditioning": ["10", 0], "reference_latents_method": "index_timestep_zero"}}
        g["13"] = {"class_type": "VAEEncode", "inputs": {"pixels": [f"3{len(images[:3])}", 0], "vae": ["8", 0]}}
        g["14"] = {"class_type": "KSampler", "inputs": {"model": ["6", 0], "positive": ["11", 0], "negative": ["12", 0],
                   "latent_image": ["13", 0], "seed": seed, "steps": steps, "cfg": 1, "sampler_name": "euler",
                   "scheduler": "simple", "denoise": 1}}
        g["15"] = {"class_type": "VAEDecode", "inputs": {"samples": ["14", 0], "vae": ["8", 0]}}
        g["16"] = {"class_type": "SaveImage", "inputs": {"images": ["15", 0], "filename_prefix": "jarvis/char"}}
        return _run(g, "16", out_path, 300)
    except Exception as e:  # noqa: BLE001
        print(f"  edit error ({e})")
        return False


# ---------- background music: ACE-Step 1.5 XL Turbo ----------

ACE_UNET = "acestep_v1.5_xl_turbo_bf16.safetensors"


def music_ready():
    return _has_model("diffusion_models", ACE_UNET)


def compose_music(description: str, seconds: float, out_path: Path, seed: int):
    """Original instrumental bed for the whole video. Never raises."""
    try:
        secs = int(min(max(seconds + 3, 30), 120))
        tags = f"{description.strip().rstrip('.')}, instrumental, no vocals, background score for narration"
        g = {
            "1": {"class_type": "UNETLoader", "inputs": {"unet_name": ACE_UNET, "weight_dtype": "default"}},
            "2": {"class_type": "ModelSamplingAuraFlow", "inputs": {"model": ["1", 0], "shift": 3, "sampling": "flow"}},
            "3": {"class_type": "DualCLIPLoader", "inputs": {"clip_name1": "qwen_0.6b_ace15.safetensors",
                  "clip_name2": "qwen_4b_ace15.safetensors", "type": "ace", "device": "default"}},
            "4": {"class_type": "VAELoader", "inputs": {"vae_name": "ace_1.5_vae.safetensors"}},
            "5": {"class_type": "TextEncodeAceStepAudio1.5", "inputs": {"clip": ["3", 0], "tags": tags,
                  "lyrics": "[Instrumental]", "seed": seed, "bpm": 100, "duration": secs, "timesignature": "4",
                  "language": "en", "keyscale": "C major", "generate_audio_codes": True, "cfg_scale": 2,
                  "temperature": 0.85, "top_p": 0.9, "top_k": 0, "min_p": 0}},
            "6": {"class_type": "ConditioningZeroOut", "inputs": {"conditioning": ["5", 0]}},
            "7": {"class_type": "EmptyAceStep1.5LatentAudio", "inputs": {"seconds": secs, "batch_size": 1}},
            "8": {"class_type": "KSampler", "inputs": {"model": ["2", 0], "positive": ["5", 0], "negative": ["6", 0],
                  "latent_image": ["7", 0], "seed": seed, "steps": 8, "cfg": 1, "sampler_name": "euler",
                  "scheduler": "simple", "denoise": 1}},
            "9": {"class_type": "VAEDecodeAudio", "inputs": {"samples": ["8", 0], "vae": ["4", 0]}},
            "10": {"class_type": "SaveAudioAdvanced", "inputs": {"audio": ["9", 0], "filename_prefix": "jarvis/music",
                   "format": "mp3", "format.quality": "V0"}},
        }
        ok = _run(g, "10", out_path, 600)
        if ok:
            print(f"  music: {secs}s instrumental ({description[:60]})")
        return ok
    except Exception as e:
        print(f"  music error ({e})")
        return False


def shot_prompt(scene, style, host):
    """Director's prompt for one shot: look, host, action and camera, then the scene."""
    look = ANIM_STYLE.get(style, ANIM_STYLE["cartoon"])
    motion = (scene.get("motion") or "").strip().rstrip(".")
    picture = (scene.get("prompt") or "").strip().rstrip(".")
    # Only shots that feature the host describe him; otherwise Wan invents look-alikes.
    who = (f"The host is {host}. Only the people described here are in the shot, no extra people"
           if host and scene.get("host") else "")
    parts = [look, who, motion, picture,
             "lively continuous motion, vertical frame"]
    return ". ".join(p for p in parts if p)


def cta_clip(style, host, host_ref, out_dir: Path, seed: int):
    """The closing 'host waves' shot, made once per style+outfit and reused.

    Same look every video, so it is rendered at higher quality (CTA_STEPS) and
    cached in CACHE_DIR. Returns the cached clip path or None.
    """
    if not (CACHE_DIR and host_ref and Path(host_ref).exists()):
        return None
    cache = Path(CACHE_DIR)
    clip = cache / f"cta_{Path(host_ref).stem}_{WAN_W}x{WAN_H}.mp4"
    if clip.exists() and clip.stat().st_size > 10000:
        print(f"  Wan: reusing cached end shot {clip.name}")
        return clip
    if not host_ready():
        return None
    cache.mkdir(parents=True, exist_ok=True)
    key = out_dir / "key_cta.png"
    if not place_host(Path(host_ref), CTA_SCENE, ANIM_STYLE.get(style, ""), key, seed):
        return None
    prompt = shot_prompt({"prompt": CTA_SCENE, "motion": "slow gentle push-in on the host"}, style, host)
    tmp = out_dir / "cta_new.mp4"
    print(f"  Wan: making the reusable end shot ({CTA_STEPS} steps, one time per outfit)")
    if not animate(key, prompt, MAX_SECONDS, tmp, seed, steps=CTA_STEPS):
        return None
    shutil.copyfile(tmp, clip)
    return clip


def free():
    """Ask ComfyUI to unload its models (before the voice engine needs the GPU)."""
    try:
        requests.post(f"{COMFY}/free", json={"unload_models": True, "free_memory": True}, timeout=30)
    except Exception:
        pass


def animate_scenes(media, scenes, durations, out_dir: Path, seed: int, style="cartoon", host="", host_ref=None):
    """Replace still images in `media` with Wan clips where possible.

    media: list of (kind, path) from fetch_media. Stock videos are left alone.
    Stops trying after 2 failures in a row so a broken setup can't stall a run.
    """
    if not available():
        return media
    out_dir.mkdir(parents=True, exist_ok=True)
    use_ref = bool(host_ref and Path(host_ref).exists() and host_ready())
    print(f"  Wan: host reference {'ON (' + str(host_ref) + ')' if use_ref else 'off'}")
    result = list(media)
    shots = [i for i, (kind, _) in enumerate(media) if kind == "image"]
    scene_of = lambda i: scenes[i] if i < len(scenes) and isinstance(scenes[i], dict) else {"prompt": str(scenes[i]) if i < len(scenes) else ""}

    # Closing host shot: reuse the cached high-quality end card when we have one.
    last = shots[-1] if shots else None
    if END_WAVE and use_ref and last is not None and scene_of(last).get("host") and not scene_of(last).get("host_ref") and last == len(media) - 1:
        cta = cta_clip(style, host, host_ref, out_dir, seed + 777)
        if cta:
            result[last] = ("wan", cta)
            shots = shots[:-1]

    # Pass 1: every host keyframe (Qwen Edit) in one go, so the GPU loads that
    # model once instead of swapping with Wan on every shot. Same output, less waiting.
    starts = {}
    for i in shots:
        # a placeholder (Pollinations failed) is never animated as is: the local AI draws the shot
        starts[i] = media[i][1] if WAN_MODE == "i2v" and "placeholder_" not in str(media[i][1]) else None
        ref_i = Path(scene_of(i).get("host_ref") or host_ref or "")
        key = out_dir / f"key_{i:02d}.png"
        if use_ref and scene_of(i).get("host") and ref_i.is_file():
            other = Path(scene_of(i).get("other_ref") or "")
            if place_host(ref_i, scene_of(i).get("prompt", ""), ANIM_STYLE.get(style, ""), key, seed + 100 + i,
                          ref2=other if other.is_file() else None):
                starts[i] = key
        elif use_ref and STYLE_KEYS and starts[i] is None:
            # scene-only shot: same art style as the host picture instead of free text-to-video
            # a character-free style plate works best; the host picture is the fallback
            plate = Path(os.getenv("CHAR_DIR", "/mnt/g/Jarvis Wan2.2/characters/approved")) / f"style_{style}.png"
            if not plate.exists():
                plate = Path("assets") / f"style_{style}.png"
            if style_frame(plate if plate.is_file() else Path(host_ref), scene_of(i).get("prompt", ""),
                           ANIM_STYLE.get(style, ""), key, seed + 100 + i):
                starts[i] = key

    # Pass 2: all the Wan clips.
    fails = 0
    for i in shots:
        if fails >= 2:
            print("  Wan: 2 failures in a row - keeping still images for the rest")
            break
        start = starts[i]
        print(f"  shot {i+1}: Wan2.2 {'from keyframe' if start and 'key_' in str(start) else WAN_MODE}, {durations[i]:.1f}s")
        clip = out_dir / f"wan_{i:02d}.mp4"
        who = scene_of(i).get("host_text") or host
        if animate(start, shot_prompt(scene_of(i), style, who), durations[i], clip, seed + i):
            result[i] = ("wan", clip)
            fails = 0
        else:
            fails += 1
    # A shot Wan couldn't animate keeps the local keyframe (same hosts, same art style) as its still image,
    # instead of the Pollinations/placeholder picture.
    for i in shots:
        if result[i][0] == "image" and starts.get(i) and "key_" in str(starts[i]) and Path(starts[i]).exists():
            result[i] = ("image", starts[i])
    return result
