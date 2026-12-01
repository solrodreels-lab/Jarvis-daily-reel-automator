# ---------------------------------------------------------------------------
# Daily Reel Automator — 4 videos/day • ~2 min each
# Monetization-safe voices + strong image fallbacks
# ---------------------------------------------------------------------------
import json
import os
import random
import shutil
import subprocess
import sys
import time
import urllib.parse
from pathlib import Path

import requests
from PIL import Image, ImageDraw, ImageFont

WIDTH, HEIGHT = 1080, 1920
FPS = 30
GROQ_MODEL = os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile")

WORK = Path("work")
OUT = Path("output")
VOICES = Path(".voices")

# Only monetization-safe voices
SAFE_VOICES = [
    "en_US-libritts_r-medium",   # Best for narration
    "en_US-joe-medium",          # Clean male
    "en_US-bryce-medium",        # Natural male
    "en_GB-cori-medium",         # British female
]


def sh(cmd):
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode != 0:
        print(f"$ {' '.join(cmd)}", file=sys.stderr)
        print(p.stderr[-3000:], file=sys.stderr)
        raise SystemExit(f"command failed: {cmd[0]}")


def pick_topics(n=4):
    f = Path("topics.txt")
    if f.exists():
        lines = [l.strip() for l in f.read_text(encoding="utf-8").splitlines()
                 if l.strip() and not l.startswith("#")]
        if lines:
            start = time.gmtime().tm_yday % len(lines)
            return [lines[(start + i) % len(lines)] for i in range(n)]
    return [f"Mystery topic {i+1}" for i in range(n)]


SCRIPT_PROMPT = """You write scripts for 2-minute vertical short-form videos.
Return ONLY valid JSON, no markdown fences:
{
  "title": "under 90 characters",
  "narration": "spoken voiceover, 280-320 words, conversational, no emojis",
  "scenes": [{"prompt": "cinematic visual description, no text in image"}],
  "description": "2-3 sentences",
  "tags": ["tag1","tag2","tag3","tag4","tag5"]
}
Give exactly 11 scenes.
"""


def script_from_groq(topic):
    key = os.environ.get("GROQ_API_KEY", "").strip()
    if not key:
        print("  no GROQ_API_KEY — using local template")
        return None

    models = [
        "llama-3.3-70b-versatile",
        "llama-3.1-8b-instant",
        "gemma2-9b-it",
        "mixtral-8x7b-32768",
    ]

    for model in models:
        try:
            r = requests.post(
                "https://api.groq.com/openai/v1/chat/completions",
                headers={
                    "Authorization": f"Bearer {key}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": model,
                    "temperature": 0.85,
