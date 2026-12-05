"""Cloned host voices through a local VoiceStudio (https://github.com/debpalash/voicestudio).

Runs on the PC runner next to the VoiceStudio desktop app (local API on
127.0.0.1:3900). Every line is cloned from a fixed master clip per host, so the
voices sound the same in every video:

    VOICE_DIR/pr.wav + pr.txt   speaker "A" - Puerto Rican host (man)
    VOICE_DIR/dr.wav + dr.txt   speaker "B" - Dominican co-host (woman)

Engine defaults to CosyVoice 3 (Apache-2.0, commercial use OK). Never uses
OmniVoice, whose weights are non-commercial.

English (owner's call, 2026-12-05) uses built-in preset voices instead of the
cloned clips: KittenTTS (Apache-2.0), a male voice for A and a female for B.
Set PRESET_VOICES_EN="" to go back to cloning for English. Every function here returns
False/None on failure instead of raising, so the caller can fall back to Piper.
"""
import os
import subprocess
import time
from pathlib import Path

import requests

API = os.getenv("VOICESTUDIO_URL", "http://127.0.0.1:3900").rstrip("/")
ENGINE = os.getenv("VOICESTUDIO_ENGINE", "cosyvoice").strip()
VOICE_DIR = Path(os.getenv("VOICE_DIR", "/mnt/g/Jarvis Wan2.2/voice"))
SPEAKERS = {"A": "pr", "B": "dr"}
NON_COMMERCIAL = {"omnivoice", "omnivoice-subprocess", "omnivoice-gguf", "audiocpp"}
# language -> (engine, {speaker: preset voice}); a language listed here needs no master clips
_en = os.getenv("PRESET_VOICES_EN", "A:expr-voice-3-m,B:expr-voice-4-f").strip()
PRESETS = {}
if _en:
    PRESETS["en"] = (os.getenv("PRESET_ENGINE_EN", "kittentts").strip(),
                     dict(p.split(":", 1) for p in _en.split(",") if ":" in p))
LINE_TIMEOUT = int(os.getenv("VOICESTUDIO_TIMEOUT", "240"))
GAP = float(os.getenv("DUO_GAP", "0.18"))  # seconds of air between speakers


def ref(speaker):
    """(wav, transcript) master clip for speaker A or B, or None."""
    stem = SPEAKERS.get(speaker)
    if not stem:
        return None
    wav = VOICE_DIR / f"{stem}.wav"
    txt = VOICE_DIR / f"{stem}.txt"
    if not wav.exists():
        return None
    return wav, (txt.read_text(encoding="utf-8").strip() if txt.exists() else "")


def available(language=None):
    """VoiceStudio is up, the engine is commercial-OK and both voices exist."""
    preset = PRESETS.get((language or "").lower())
    engine = preset[0] if preset else ENGINE
    if engine in NON_COMMERCIAL:
        print(f"  VoiceStudio: engine '{engine}' is non-commercial - not using it")
        return False
    if not preset and not (ref("A") and ref("B")):
        print(f"  VoiceStudio: master clips missing in {VOICE_DIR}")
        return False
    try:
        requests.get(f"{API}/engines/tts", timeout=10).raise_for_status()
        return True
    except Exception as e:
        print(f"  VoiceStudio not reachable at {API} ({e})")
        return False


def speak(text, speaker, out_wav: Path, language="en", seed=7):
    """Say one line in the speaker's voice (preset voice or clone). Returns True on success."""
    preset = PRESETS.get(language)
    if preset:
        engine, voices = preset
        voice = voices.get(speaker)
        if not voice:
            return False
    else:
        r = ref(speaker)
        if not r:
            return False
        wav, transcript = r
    for attempt in range(3):
        try:
            data = {"text": text, "language": language, "seed": str(seed), "effect_preset": "raw",
                    "wav_bits": "16", "speed": "1.0"}
            if preset:
                data.update(engine=engine, preset_voice=voice)
                resp = requests.post(f"{API}/generate", data=data, timeout=LINE_TIMEOUT)
            else:
                data.update(engine=ENGINE, ref_text=transcript)
                with open(wav, "rb") as f:
                    resp = requests.post(f"{API}/generate", data=data,
                                         files={"ref_audio": (wav.name, f, "audio/wav")},
                                         timeout=LINE_TIMEOUT)
            if resp.status_code in (429, 503) and attempt < 2:
                time.sleep(int(resp.headers.get("Retry-After", "20")))
                continue
            resp.raise_for_status()
            if not resp.headers.get("content-type", "").startswith("audio"):
                print(f"  VoiceStudio: unexpected reply {resp.headers.get('content-type')}: {resp.text[:200]}")
                return False
            out_wav.write_bytes(resp.content)
            dropped = resp.headers.get("X-OmniVoice-Dropped-Chunks")
            if dropped:
                print(f"  VoiceStudio: {dropped} chunk(s) came out silent - retrying")
                seed += 1
                continue
            if out_wav.stat().st_size > 2000:
                return True
            print(f"  VoiceStudio: empty audio for this line - retrying with another seed")
            seed += 1
        except Exception as e:
            print(f"  VoiceStudio line failed ({e})")
            time.sleep(5)
    return False


def _dur(p):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(p)],
                         capture_output=True, text=True).stdout.strip()
    try:
        return float(out)
    except ValueError:
        return 0.0


def dialogue(lines, out_wav: Path, language="en"):
    """lines: [(speaker, text)]. Writes one 48 kHz mono WAV and returns each line's length in seconds
    (spoken part plus the gap after it), or None if any line fails."""
    work = out_wav.parent / "duo"
    work.mkdir(parents=True, exist_ok=True)
    parts, lengths = [], []
    for i, (spk, text) in enumerate(lines):
        raw = work / f"line_{i:02d}_raw.wav"
        clean = work / f"line_{i:02d}.wav"
        print(f"  line {i + 1}/{len(lines)} [{spk}] {text[:60]}")
        if not speak(text, spk, raw, language, seed=7 + i):
            return None
        # same format for every line, trim the engine's leading/trailing silence, then add a short gap
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(raw), "-af",
                        "aresample=48000,silenceremove=start_periods=1:start_threshold=-45dB,"
                        "areverse,silenceremove=start_periods=1:start_threshold=-45dB,areverse,"
                        f"apad=pad_dur={GAP}", "-ac", "1", "-ar", "48000", str(clean)], check=True)
        parts.append(clean)
        lengths.append(_dur(clean))
    lst = work / "list.txt"
    lst.write_text("".join(f"file '{p.resolve()}'\n" for p in parts), encoding="utf-8")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(lst),
                    "-c", "pcm_s16le", str(out_wav)], check=True)
    return lengths


def label(language="en"):
    """Which voices a video used, for the summary."""
    p = PRESETS.get(language)
    return f"{p[0]} presets {'/'.join(p[1].values())}" if p else ENGINE


def release():
    """Unload VoiceStudio's models so ComfyUI gets the whole 16 GB card for video."""
    try:
        loaded = requests.get(f"{API}/model/loaded", timeout=10).json().get("models", [])
        for m in loaded:
            mid = m.get("id") if isinstance(m, dict) else m
            if mid:
                requests.post(f"{API}/model/unload/{mid}", timeout=60)
        if loaded:
            print(f"  VoiceStudio: unloaded {len(loaded)} model(s) to free the GPU")
    except Exception as e:
        print(f"  VoiceStudio: could not unload models ({e})")
