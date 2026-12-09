"""Whisper on the PC (free, local): word timestamps and "does the audio say the script?" checks."""
import os
import re
import unicodedata
from difflib import SequenceMatcher

import extras

MODEL = os.getenv("WHISPER_MODEL", "large-v3-turbo")
LINE_MATCH_MIN = float(os.getenv("LINE_MATCH_MIN", "0.6"))   # below this, a line is said again


def available():
    return os.getenv("WHISPER", "1") != "0" and extras.available("faster_whisper")


def transcribe(files, language, first_seconds=0):
    """{file: [{"w", "s", "e"}]} or {} when Whisper isn't available."""
    if not files or not available():
        return {}
    job = {"lang": language, "model": MODEL, "files": [str(f) for f in files], "first_seconds": first_seconds}
    return extras.run("whisper_words.py", job, timeout=1200) or {}


def tokens(text):
    """Lower-case words without accents or punctuation (so "¡Keloke!" == "keloke")."""
    t = unicodedata.normalize("NFKD", str(text).lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    return re.findall(r"[a-z0-9]+", t)


def match(expected, words):
    """0-1: how closely the heard words follow the script line."""
    a, b = tokens(expected), tokens(" ".join(w["w"] for w in words))
    if not a:
        return 1.0
    if not b:
        return 0.0
    return SequenceMatcher(None, a, b, autojunk=False).ratio()
