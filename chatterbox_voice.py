"""The two hosts' voices with Chatterbox (Resemble AI, MIT license - commercial use OK).

Free and local: runs on the PC's GPU through the extras venv (tools/extras/cb_say.py).
Every line is cloned from the same master clips VoiceStudio uses (VOICE_DIR/pr.wav and dr.wav,
voices designed in VoiceStudio - never a real person's recording), so the hosts sound the
same in every episode.

CHATTERBOX_LANGS (default "es"): languages that use Chatterbox. English keeps the KittenTTS
preset voices the owner picked on 2026-12-05 unless "en" is added here.
CHATTERBOX_T3_ES: optional path to the Latin-American Spanish finetune
(t3_es_mx_latam.safetensors from ResembleAI/Chatterbox-Multilingual-es-mx-latam).
Every Chatterbox clip carries Resemble's inaudible PerTh watermark (it changes nothing for posting).
"""
import os
from pathlib import Path

import extras

LANGS = {x.strip() for x in os.getenv("CHATTERBOX_LANGS", "es").split(",") if x.strip()}
VOICE_DIR = Path(os.getenv("VOICE_DIR", "/mnt/g/Jarvis Wan2.2/voice"))
REFS = {"A": VOICE_DIR / "pr.wav", "B": VOICE_DIR / "dr.wav"}
EXAGGERATION = float(os.getenv("CHATTERBOX_EXAGGERATION", "0.55"))   # 0.5 = neutral, higher = livelier
CFG = float(os.getenv("CHATTERBOX_CFG", "0.5"))
_last = {"model": "chatterbox"}


def available(language):
    if (language or "").lower() not in LANGS:
        return False
    if not all(p.exists() for p in REFS.values()):
        print(f"  Chatterbox: master clips missing in {VOICE_DIR}")
        return False
    return extras.available("chatterbox")


def say(lines, indices, outdir: Path, language, seed=7):
    """Say lines[i] for every i in indices into outdir/line_<i>_raw.wav. Returns the indices that worked."""
    t3 = os.getenv(f"CHATTERBOX_T3_{language.upper()}", "").strip()
    if not t3:
        default = VOICE_DIR.parent / "models" / "chatterbox" / f"t3_{language}_mx_latam.safetensors"
        t3 = str(default) if default.exists() else ""
    job = {"lang": language, "outdir": str(outdir), "refs": {k: str(v) for k, v in REFS.items()},
           "exaggeration": EXAGGERATION, "cfg_weight": CFG, "t3_ckpt": t3,
           "lines": [{"i": i, "speaker": lines[i][0], "text": lines[i][1], "seed": seed + i} for i in indices]}
    res = extras.run("cb_say.py", job, timeout=1800) or {}
    _last["model"] = res.get("model", "chatterbox")
    return set(res.get("ok", []))


def label():
    return _last["model"]
