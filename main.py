# ---------------------------------------------------------------------------
# Daily Reel Automator - 4 videos/day (one per run), 60-70s Shorts
# Gemini/Groq/Pollinations scripts + Pollinations cartoon images (Pixabay fallback)
# Posts to YouTube, then cross-posts to Instagram Reels + TikTok via Buffer (free)
# ---------------------------------------------------------------------------
import json
import os
import random
import re
import shutil
import tempfile
import subprocess
import sys
import time
import urllib.parse
from pathlib import Path

import requests
from PIL import Image, ImageDraw, ImageOps

import openrouter
import trending
from crosspost import crosspost
import comfy_wan
import factcheck
import limits
import local
import oai
import notify
import voicestudio
import voice_engine
import speechcheck
import captions
import quiz_cards
import fftools

# "topics" (default) = VIDEOS_PER_RUN standalone videos on different topics
# "story" = 1 topic split into Parts 1-4
MODE = os.getenv("REEL_MODE", "topics")
VIDEOS_PER_RUN = max(1, int(os.getenv("VIDEOS_PER_RUN", "1")))

# Channel language: "en" (default) or "es" (Latin American Spanish). Each language keeps its
# own topic list, history and trending file, e.g. topics_es.txt / used_topics_es.txt.
LANG = os.getenv("LANGUAGE", "en").strip().lower() or "en"
SUFFIX = "" if LANG == "en" else f"_{LANG}"

# Final video length target (seconds). The voice speed is nudged to land in this window.
TARGET_MIN_SEC, TARGET_MAX_SEC = 62.0, 68.0   # ~65 s; TikTok only pays for videos over 60 s
PAD_MAX_SEC = float(os.getenv("PAD_MAX_SEC", "5"))   # at most this much music-only ending to reach 62 s
ALLOW_FALLBACK_UPLOAD = os.getenv("ALLOW_FALLBACK_UPLOAD", "0") == "1"
# "wan" animates each scene still with Wan2.2 in a local ComfyUI (self-hosted runner);
# "stills" (default) keeps the zoom-on-image look. Wan falls back to stills on any failure.
VIDEO_ENGINE = os.getenv("VIDEO_ENGINE", "stills").strip().lower()
# No spoken call to action: Shorts that end on the payoff keep viewers to the last second.
# "Follow for more" lives in the description instead (CHANNEL_PITCH).
CHANNEL_PITCH = {
    "en": "Two Caribbean scientists, one curious question. Can you answer before they do? Follow for a new one every day.",
    "es": "Dos científicos caribeños, una pregunta curiosa. ¿La respondes antes que ellos? Síguenos para una nueva cada día.",
}
# DRY_RUN=1 renders the video but never uploads or cross-posts it (for tests).
DRY_RUN = os.getenv("DRY_RUN", "0") == "1"
# Render-ahead buffer (PC runner). RENDER_ONLY=1 renders videos into QUEUE_DIR
# instead of posting; POST_FROM_QUEUE=1 posts the oldest queued video for this
# language+style and only makes a new one if the queue is empty.
QUEUE_DIR = os.getenv("QUEUE_DIR", "").strip()
RENDER_ONLY = os.getenv("RENDER_ONLY", "0") == "1"
POST_FROM_QUEUE = os.getenv("POST_FROM_QUEUE", "0") == "1"
# DUO=1: two hosts talk back and forth - speaker A is the Puerto Rican host (the
# channel's character), speaker B the Dominican co-host. Voices are cloned with
# VoiceStudio from G:\Jarvis Wan2.2\voice (falls back to one Piper voice).
DUO = os.getenv("DUO", "0") == "1"
# Co-host look per style, used once her reference pictures exist in
# assets/cohost_<style>_<outfit>.png; until then her lines get scene-only shots.
COHOST = {
    "cartoon": os.getenv("COHOST_CARTOON", "a friendly Dominican woman scientist with long straight black hair, warm brown skin, clear glasses, gold hoop earrings and layered gold necklaces"),
    "anime": os.getenv("COHOST_ANIME", "a stylized 3D anime Dominican woman with long straight black hair, warm brown skin, clear round glasses, gold hoop earrings, layered gold necklaces and a curvy build"),
    "blocky": os.getenv("COHOST_BLOCKY", "a blocky game-avatar woman scientist with a square head, long straight black hair, warm brown skin, clear glasses and gold hoop earrings"),
}
# Background music level under the voice (before ducking).
MUSIC_VOLUME = float(os.getenv("MUSIC_VOLUME", "0.25"))
# Voice level in the mix and the final loudness target (LUFS). Lower = softer.
VOICE_VOLUME = float(os.getenv("VOICE_VOLUME", "0.55"))
LOUDNESS = os.getenv("LOUDNESS", "-26")

WIDTH, HEIGHT = 1080, 1920
FPS = 30

# Narration length accepted from the LLM (about 2.6 words per second -> ~65 s)
# The voice tempo (0.85-1.2) and up to PAD_MAX_SEC of music-only ending even out the rest. Floors from real renders
# (2026-12-09/11): scripts of 131 words came out at 55-59 s and failed the 60 s check after a full render. The fastest
# voices seen: English kittentts ~2.8 words/s (needs ~133+), Spanish CosyVoice ~3.2 words/s (needs ~150+).
MAX_WORDS = 190
MIN_WORDS = int(os.getenv("MIN_WORDS", "150" if LANG == "es" else "140"))

WORK = Path("work")
OUT = Path("output")
VOICES = Path(".voices")
HISTORY = Path(f"used_topics{SUFFIX}.txt")

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
GROQ_MODELS_URL = "https://api.groq.com/openai/v1/models"
POLLINATIONS_URL = "https://text.pollinations.ai/openai"
POLLINATIONS_IMAGE_URL = "https://gen.pollinations.ai/image/"
PIXABAY_VIDEO_URL = "https://pixabay.com/api/videos/"
PIXABAY_PHOTO_URL = "https://pixabay.com/api/"
HF_VOICES_ROOT = "https://huggingface.co/rhasspy/piper-voices/resolve/v1.0.0"
YT_CHANNEL = {"en": "SolRodReels", "es": "SolRod en 60"}
YT_TOKEN_URI = "https://oauth2.googleapis.com/token"
YT_SCOPE = "https://www.googleapis.com/auth/youtube.upload"

# Models change often. Override with GEMINI_MODELS / GROQ_MODELS / POLLINATIONS_IMAGE_MODEL env vars.
DEFAULT_GEMINI_MODELS = ["gemini-flash-latest", "gemini-flash-lite-latest"]
DEFAULT_GROQ_MODELS = ["openai/gpt-oss-120b", "openai/gpt-oss-20b"]

# Visual style of the scene images. Each channel alternates by time slot (set by the workflow):
# 8 AM and 4 PM = "cartoon", 12 PM and 8 PM = "blocky". Each style has ONE fixed host character
# so the videos stay consistent and recognizable.
STYLES = {
    "cartoon": {
        "image": ("flat 2D cartoon characters with bold clean outlines and vibrant colors, "
                  "rich stylized 3D background with soft depth of field and warm lighting, "
                  "vertical 9:16, no text, no letters, no numbers, no watermark"),
        "visuals": "flat 2D cartoon visuals",
        "kind": "flat 2D cartoon",
        "host": ("a friendly Puerto Rican scientist with short dark hair faded on the sides, a thick full dark beard, "
                 "light tan skin, dark eyes, a heavyset build, tattooed forearms and a thick silver chain"),
    },
    # Owner's call 2026-12-08: the owner's 3D anime host sheets replace BOTH old looks once approved
    # (tools/make_anime_hosts.py; pc_day.sh / catch_up.sh pick "anime" when characters/approved has them).
    "anime": {
        "image": ("stylized 3D anime characters like a modern anime video game, cel-shaded 3D render with clean "
                  "outlines, detailed 3D environments, soft cinematic lighting, vibrant colors, "
                  "vertical 9:16, no text, no letters, no numbers, no logos, no watermark"),
        "visuals": "stylized 3D anime visuals (cel-shaded 3D characters, like a modern anime game)",
        "kind": "stylized 3D anime",
        "host": ("a stylized 3D anime Puerto Rican man with a jet-black short fade haircut, a thick full black beard, "
                 "light tan skin, a heavyset build, tattoo sleeves on both arms and a thick silver chain"),
    },
    "blocky": {
        "image": ("blocky 3D game-avatar characters built from simple cubes and cylinders, square heads with "
                  "simple printed faces, glossy plastic toy materials, chunky low-poly environments, bright "
                  "saturated colors, soft studio lighting, video-game screenshot look, vertical 9:16, "
                  "no text, no letters, no numbers, no logos, no brand names, no watermark"),
        "visuals": "blocky 3D game-avatar visuals (characters built from cubes, like a toy video game)",
        "kind": "blocky 3D game-avatar",
        "host": ("a blocky 3D game-avatar scientist with a square head, short dark hair faded on the sides, "
                 "a thick full dark beard, light tan skin, a heavyset blocky build, a friendly smile, block hands and a thick silver chain"),
    },
}

# The host's wardrobe. The script writer picks one outfit per video to fit its tone.
# Each outfit has a reference picture per style in assets/host_<style>_<outfit>.png.
WARDROBE = {
    "lab": ("a white lab coat with an original monogram pattern of tiny atoms and beakers and a black dripping-paint "
            "hem, a black shirt with a small atom logo, black pants, a black belt and black-and-white high-top sneakers"),
    "detective": "a long tan trench coat with the collar up, a black turtleneck, dark pants and black boots",
    "explorer": "an olive field jacket with many pockets, a black t-shirt, tan cargo pants, hiking boots and a brown backpack",
    "space": "a plain white and orange astronaut suit with no patches or flags, holding the helmet under one arm",
    "winter": "a puffy red parka with a fur-lined hood, a knit beanie, dark snow pants and snow boots",
}
DEFAULT_OUTFIT = "lab"
STYLE = os.getenv("VIDEO_STYLE", "cartoon").strip().lower()
if STYLE not in STYLES:
    STYLE = "cartoon"
if STYLE == "anime":
    # same outfit keys (outfit_for_setting still matches them to the setting), the owner's anime outfits:
    # his look; hers is in her own reference picture (tools/make_anime_hosts.py PAIRS)
    WARDROBE = {
        "lab": "a black sleeveless hoodie, black cargo joggers and white high-top sneakers",
        "detective": "a black three-piece suit with a black shirt and tie",
        "explorer": "a black tactical vest with glowing cyan trim, black cargo pants and black boots",
        "space": "dark gray sci-fi armor with glowing cyan and purple lights",
        "winter": "a black techwear hooded jacket with glowing cyan lines and black cargo pants",
    }
IMAGE_STYLE = STYLES[STYLE]["image"]

# Owner's call 2026-12-08: half the videos are TRUE-STORY episodes of a numbered series (people who beat a casino,
# a game show, a lottery or a company's system), modeled on a viral casino-cheat explainer Short; the other half stay
# question-hook quizzes. tools/pc_day.sh picks the format per day (EPISODE_FORMAT). Reserve videos stay quizzes.
FORMAT = os.getenv("EPISODE_FORMAT", "quiz").strip().lower()
if FORMAT not in ("quiz", "story") or os.getenv("RESERVE", "0") == "1":
    FORMAT = "quiz"
SERIES = {"en": "Beat the System", "es": "Ganándole al sistema"}
# JC's call 2026-12-11: story lines ending in "[history]" / "[historia]" are a second story series about wild,
# well-documented moments of history (one story per video), told in the same two-host explainer style.
HISTORY_SERIES = {"en": os.getenv("HISTORY_SERIES_EN", "Forgotten History"),
                  "es": os.getenv("HISTORY_SERIES_ES", "Historia olvidada")}
_TAG_RE = re.compile(r"\s*\[([^\[\]]{2,30})\]\s*$")


def topic_tag(topic):
    """The category tag at the end of a topic line ("... [what if]" -> "what if"), or ""."""
    m = _TAG_RE.search(str(topic or ""))
    return m.group(1).strip().lower() if m else ""


def plain_topic(topic):
    """The topic without its category tag (what the writer sees)."""
    return _TAG_RE.sub("", str(topic or "")).strip()


def story_series(topic):
    return "history" if topic_tag(topic) in ("history", "historia") else "system"


# Owner's call 2026-12-16: no new casino-themed videos in either language (TikTok blocked the Spanish roulette
# stories). Finished ones still post everywhere. CASINO_STORIES=1 brings the topics back.
CASINO_STORIES = os.getenv("CASINO_STORIES", "0") == "1"
_CASINO_RE = re.compile(r"\b(?:casinos?|roulettes?|ruletas?|blackjack|baccarat|poker|craps|slot machines?|"
                        r"tragamonedas|tragaperras|monte ?carlo)\b", re.I)


def casino_blocked(text):
    return not CASINO_STORIES and bool(_CASINO_RE.search(str(text or "")))


def series_name(series):
    return (HISTORY_SERIES if series == "history" else SERIES).get(LANG, SERIES["en"])


CURRENT = {"series": "system"}   # the story series of the script being written (writer and judge prompts)
# Quizzes are a numbered series too, so viewers have a reason to follow (Command Center recommendation, 2026-12-08).
QUIZ_SERIES = {"en": os.getenv("QUIZ_SERIES_EN", "Science Duel"), "es": os.getenv("QUIZ_SERIES_ES", "Duelo de Ciencia")}
# Episode 1 is the first quiz recorded after this many lines of used_topics*.txt (the length when the series began).
QUIZ_SERIES_FROM = {"en": 18, "es": 15}
# Length by platform: TikTok only pays for videos over 60 s, but YouTube and Instagram viewers stay best near 50-55 s.
# Quiz scripts carry a self-contained BONUS question (segments 10-11); the YouTube/Instagram cut leaves it out.
LENGTH_SPLIT = os.getenv("LENGTH_SPLIT", "0") == "1"   # off: owner keeps one length everywhere (2026-12-08)
BONUS_SEGS = (9, 10)   # 0-based: segments 10 and 11; segment 12 stays the payoff
AI_STATE = {"fail": 0}

VOICES_BY_LANG = {
    "en": [
        "en_US-libritts_r-medium",
        "en_US-joe-medium",
        "en_US-bryce-medium",
        "en_GB-cori-medium",
    ],
    "es": [
        "es_MX-ald-medium",
        "es_MX-claude-high",
    ],
}
SAFE_VOICES = VOICES_BY_LANG.get(LANG, VOICES_BY_LANG["en"])
ESPEAK_VOICE = {"en": "en-us", "es": "es-419"}.get(LANG, "en-us")

HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/126.0 Safari/537.36"
}

STOP_WORDS = {
    "a", "an", "the", "and", "or", "but", "if", "then", "else", "when", "where",
    "why", "how", "what", "who", "whom", "which", "that", "this", "these", "those",
    "to", "of", "in", "on", "at", "by", "for", "with", "about", "against", "between",
    "into", "through", "during", "before", "after", "above", "below", "from", "up",
    "down", "out", "off", "over", "under", "again", "further", "once", "here", "there",
    "is", "am", "are", "was", "were", "be", "been", "being", "have", "has", "had",
    "do", "does", "did", "will", "would", "shall", "should", "can", "could", "may",
    "might", "must", "your", "you", "we", "our", "they", "their", "it", "its", "as",
    "seems", "seem", "get", "gets", "got", "happens", "happen", "no", "one", "nobody",
    "actually", "really", "very", "just", "more", "most", "some", "any", "all",
}


def sh(cmd):
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode != 0:
        print(f"$ {' '.join(cmd)}", file=sys.stderr)
        print(p.stderr[-3000:], file=sys.stderr)
        raise SystemExit(f"command failed: {cmd[0]}")


def http(method, url, retries=3, **kw):
    """requests with retry/backoff on network errors, 429 and 5xx."""
    kw.setdefault("timeout", 60)
    last = None
    for attempt in range(retries):
        try:
            r = requests.request(method, url, **kw)
            if r.status_code != 429 and r.status_code < 500:
                return r
            last = r
        except requests.RequestException as e:
            last = e
        time.sleep(2 ** attempt)
    if isinstance(last, Exception):
        raise last
    return last


def load_topics():
    f = Path(f"topics{SUFFIX}.txt")
    if f.exists():
        lines = [
            l.strip() for l in f.read_text(encoding="utf-8").splitlines()
            if l.strip() and not l.startswith("#")
        ]
        if lines:
            return lines
    return [
        "The mystery of the Voynich manuscript",
        "Why time speeds up as you age",
        "What happens to your brain when you sleep",
        "Falling into a black hole",
    ]


def load_history():
    used = set()
    if HISTORY.exists():
        used = {l.strip() for l in HISTORY.read_text(encoding="utf-8").splitlines() if l.strip()}
    return used | queued_topics() | bank_topics()  # never reuse a topic already queued or banked


# Script bank (tools/bank_scripts.py, workflow script-bank.yml): scripts written and checked ahead of
# time on GitHub's free runners, so a night when every free AI service is out still has scripts.
BANK_DIR = Path("script_bank")


def bank_dir(lang=None, style=None, fmt=None):
    fmt = fmt or FORMAT
    if RESERVE and fmt != "story":   # spare videos: timeless topics, written ahead by script-bank.yml (2026-12-12)
        return BANK_DIR / f"{lang or LANG}_{style or STYLE}_reserve"
    return BANK_DIR / (f"{lang or LANG}_{style or STYLE}" + ("_story" if fmt == "story" else ""))


def bank_topics():
    out = set()
    for f in BANK_DIR.glob("*/*.json"):
        try:
            out.add(json.loads(f.read_text(encoding="utf-8"))["topic"])
        except Exception:
            pass
    return out


def take_from_bank():
    """Oldest banked script for this language/style that wasn't posted yet, removed from the bank."""
    d = bank_dir()   # a reserve render reads its own bank (<lang>_<style>_reserve)
    if not d.exists():
        return None
    posted = set(HISTORY.read_text(encoding="utf-8").splitlines()) if HISTORY.exists() else set()
    plan = [t for t, _ in week_plan()]

    def order(f):   # this week's planned episodes first, in plan order, then the oldest
        try:
            return plan.index(json.loads(f.read_text(encoding="utf-8"))["topic"]), f.name
        except Exception:
            return len(plan), f.name

    for f in sorted(d.glob("*.json"), key=order):
        try:
            item = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            f.unlink(missing_ok=True)
            continue
        f.unlink(missing_ok=True)
        if item.get("topic") in posted or not (item.get("data") or {}).get("verified") \
                or (item.get("data") or {}).get("format", "quiz") != FORMAT \
                or casino_blocked(f"{item.get('topic')} {item['data'].get('title')}"):
            continue
        words = sum(len(str(x.get("narration", "")).split()) for x in (item["data"].get("segments") or [])
                    if isinstance(x, dict))
        if words < MIN_WORDS:   # banked before the word floor went up: it would render under 60 s
            print(f"  skipping banked script '{item['data'].get('title')}': {words} words (needs {MIN_WORDS}+)")
            continue
        print(f"  using a banked script (written {item.get('written', '?')}): {item['data'].get('title')}")
        return item["topic"], item["data"]
    return None


# RESERVE=1 renders a spare, fact-checked video on a timeless topic into the reserve
# (tools/reserve.py), used for any slot that ends up without a video.
RESERVE = os.getenv("RESERVE", "0") == "1"


def queue_dir():
    return Path(QUEUE_DIR) / (f"reserve_{LANG}_{STYLE}" if RESERVE else f"{LANG}_{STYLE}")


def queued_topics():
    if not QUEUE_DIR or not Path(QUEUE_DIR).exists():
        return set()
    out = set()
    for f in Path(QUEUE_DIR).glob("*/*.json"):
        try:
            out.add(json.loads(f.read_text(encoding="utf-8"))["topic"])
        except Exception:
            pass
    return out


def add_to_queue(video, topic, data, short=None):
    q = queue_dir()
    q.mkdir(parents=True, exist_ok=True)
    stem = f"{time.strftime('%Y%m%d_%H%M%S')}_{random.randint(100, 999)}"
    shutil.copyfile(video, q / f"{stem}.mp4")
    if short:  # kept as .short (not .mp4) so nothing that counts queued videos counts it twice
        shutil.copyfile(short, q / f"{stem}.short")
    (q / f"{stem}.json").write_text(json.dumps({"topic": topic, "data": data}, ensure_ascii=False), encoding="utf-8")
    print(f"  queued -> {q / (stem + '.mp4')}  ({len(list(q.glob('*.mp4')))} waiting for {LANG}/{STYLE})")


def take_from_queue():
    """Oldest ready video for this language+style, claimed so no other run takes it."""
    q = queue_dir()
    if not QUEUE_DIR or not q.exists():
        return None
    for meta in sorted(q.glob("*.json")):
        mp4 = meta.with_suffix(".mp4")
        if not mp4.exists():
            continue
        claim = q / "posting"
        claim.mkdir(exist_ok=True)
        try:
            meta = meta.rename(claim / meta.name)
            mp4 = mp4.rename(claim / mp4.name)
        except OSError:
            continue  # another run got it first
        item = json.loads(meta.read_text(encoding="utf-8"))
        if not item["data"].get("verified"):
            # rendered before the fact-check existed (or not verified): never post it
            old = q / "unverified"
            old.mkdir(exist_ok=True)
            meta.rename(old / meta.name)
            mp4.rename(old / mp4.name)
            print(f"  {mp4.name} was never fact-checked - moved to {old}, not posted")
            continue
        if not fftools.long_enough(mp4):
            # 60 s or shorter: TikTok won't pay for it - set aside, the next video or a reserve covers the slot
            old = q / "too_short"
            old.mkdir(exist_ok=True)
            secs = fftools.duration(mp4)
            meta.rename(old / meta.name)
            mp4.rename(old / mp4.name)
            print(f"  {mp4.name} is only {secs:.1f}s (needs over {fftools.TIKTOK_MIN_SEC:.0f}s) - moved to {old}, not posted")
            try:
                notify.send("Video held: too short", f"{mp4.name} is {secs:.0f}s - TikTok only pays over 60s. Using the next video or a reserve.", tags="warning")
            except Exception:  # noqa: BLE001
                pass
            continue
        item["data"]["_video"] = str(mp4)
        item["data"]["_meta"] = str(meta)
        short = q / (meta.stem + ".short")
        if short.exists():
            try:
                short = short.rename(claim / short.name)
                item["data"]["_video_short"] = str(short)
            except OSError:
                pass
        print(f"Posting pre-rendered video from the queue: {mp4.name}")
        return item["topic"], item["data"]
    return None


KEEP_POSTED_HOURS = float(os.getenv("KEEP_POSTED_HOURS", "24"))


def _posted_dir():
    # outside the per-language folders, so nothing re-posts or counts these files
    return Path(QUEUE_DIR) / "_posted" / f"{LANG}_{STYLE}"


def _prune_posted():
    """Delete kept copies of posted videos older than KEEP_POSTED_HOURS."""
    root = Path(QUEUE_DIR) / "_posted"
    if not root.exists():
        return
    cutoff = time.time() - KEEP_POSTED_HOURS * 3600
    for f in root.glob("*/*"):
        try:
            if f.is_file() and f.stat().st_mtime < cutoff:
                f.unlink()
        except OSError:
            pass


def finish_queued(data, posted):
    """Posted (YouTube took it, or Buffer accepted it for any platform) -> move it to
    <queue>/_posted/<lang>_<style>/ and keep it KEEP_POSTED_HOURS (24 h), so a post Buffer
    accepted but later failed can be re-posted by hand at the morning check.
    Nothing went out -> put it back in the queue for the next slot."""
    mp4, meta = Path(data["_video"]), Path(data["_meta"])
    files = [mp4, meta] + ([Path(data["_video_short"])] if data.get("_video_short") else [])
    if posted:
        keep = _posted_dir()
        try:
            keep.mkdir(parents=True, exist_ok=True)
            for f in files:
                if f.exists():
                    f.rename(keep / f.name)
                    os.utime(keep / f.name)   # the 24 h starts now, not at render time
            print(f"  posted - kept {mp4.name} in {keep} for {KEEP_POSTED_HOURS:g} h in case a platform didn't take it")
        except OSError as e:
            for f in files:
                f.unlink(missing_ok=True)
            print(f"  posted - could not keep a copy ({e}), deleted {mp4.name} from the PC")
        _prune_posted()
        return
    dest = queue_dir()
    dest.mkdir(parents=True, exist_ok=True)
    for f in files:
        if f.exists():
            f.rename(dest / f.name)
    print(f"  not posted anywhere - {mp4.name} kept in the queue for the next slot")


def record_topics(topics):
    with HISTORY.open("a", encoding="utf-8") as f:
        for t in dict.fromkeys(topics):
            f.write(t + "\n")


def load_story_topics():
    """stories.txt / stories_es.txt: one real, well-documented "beat the system" story per line, used in order."""
    f = Path(f"stories{SUFFIX}.txt")
    if not f.exists():
        return []
    return [l.strip() for l in f.read_text(encoding="utf-8").splitlines() if l.strip() and not l.startswith("#")]


def pick_story_topics(n=1, skip=()):
    used = load_history() | set(skip)
    return [t for t in load_story_topics() if t not in used and not casino_blocked(t)][:n]


def week_plan():
    """week_plan*.txt: this week's episodes picked from the channel's analytics, in order -> [(topic, opening line)]."""
    f = Path(f"week_plan{SUFFIX}.txt")
    lines = f.read_text(encoding="utf-8").splitlines() if f.exists() else []
    rows = [l.partition("||") for l in lines if l.strip() and not l.startswith("#")]
    return [(t.strip(), hook.strip()) for t, _, hook in rows]


def planned_topics(skip=()):
    """Planned episodes of the current format that aren't used, queued or banked yet (never for spare videos)."""
    if RESERVE:
        return []
    stories, used = set(load_story_topics()), load_history() | set(skip)
    return [t for t, _ in week_plan() if (t in stories) == (FORMAT == "story") and t not in used and not casino_blocked(t)]


def pick_topics(n=4):
    global FORMAT
    planned = planned_topics()[:n]
    if len(planned) == n:
        print(f"  picked from the week plan: {planned}")
        return planned
    if FORMAT == "story":
        picked = pick_story_topics(n)
        if len(picked) == n:
            return picked
        FORMAT = "quiz"
        print(f"  the story list (stories{SUFFIX}.txt) is used up - this slot is a quiz instead")
        notify.send(f"{LANG.upper()}: story list used up",
                    f"Add new true stories to stories{SUFFIX}.txt. Story slots are quizzes until then.", tags="warning")
    lines = load_topics()
    used = load_history()
    if RESERVE:
        # reserve videos may wait weeks: timeless evergreen questions only, never this month's seasonal list
        pool = [t for t in lines if t not in used and trending.safe(t)]
        random.shuffle(pool)
        if len(pool) >= n:
            return pool[:n]

    # Trending topics first (refreshed monthly with live Google Search), evergreen list as backup.
    try:
        gk = os.environ.get("GROQ_API_KEY", "").strip()
        trending.ensure_fresh(lines, used, gemini_models(), groq_models(gk) if gk else DEFAULT_GROQ_MODELS)
        picked = trending.pick(n, lines, used)
        if len(picked) == n:
            return picked
    except Exception as e:
        print(f"  trending topics unavailable ({e}) - using topics.txt")

    pool = [t for t in lines if t not in used]
    if len(pool) < n:
        print("  Topic history exhausted - starting over")
        HISTORY.unlink(missing_ok=True)
        pool = lines
    if len(pool) >= n:
        return random.sample(pool, n)
    return [random.choice(pool) for _ in range(n)]


def extract_keywords(text, max_words=3):
    words = re.findall(r"[a-zA-Z]{3,}", text.lower())
    filtered = [w for w in words if w not in STOP_WORDS]
    return filtered[:max_words]


def normalize_for_reel(path: Path):
    with Image.open(path) as img:
        img = img.convert("RGB")
        fitted = ImageOps.fit(img, (WIDTH, HEIGHT), method=Image.Resampling.LANCZOS)
        fitted.save(path, format="JPEG", quality=92)


IMAGE_RULES = """- Use specific facts, names, numbers and dates, all well established. Never give health, medical, money or legal advice.
- Each image field describes ONE {kind} scene: the characters, what they are doing, the key props and the setting. It must match its own narration line, never be generic.
- The channel has ONE recurring host who appears in the first scene and whenever a guide figure fits: {host}. Describe the host with exactly those words every time, plus his outfit for this video.
- Pick ONE outfit for both hosts for the whole video from this wardrobe, matching where the episode takes place:
  space for planets, stars and the Moon; winter for snow, ice and the poles; explorer for maps, rivers, mountains,
  jungles, oceans and animals in the wild; detective for history and ancient civilizations; lab for everything else.
  Wardrobe: {outfits}. Put its name in "outfit". Both hosts wear that same outfit in EVERY scene - never describe
  other clothes, never change outfits mid-video.
- Keep every other recurring character looking the same in every scene (for example: the detective in a brown trench coat and hat).
- Never put text, letters, numbers or logos in an image. Use {kind} characters, not real people's faces.
- Write for teens and adults, not young children.
- You are also the animation director. Every "motion" field is a moving shot, never a still: characters walk, point,
  react with clear expressions, objects float, glow, grow or transform. Give each shot one smooth camera move and vary
  them across the video (slow push-in, tracking shot, gentle pan, crane up, dolly out). No whip pans, no flashing,
  no shaking camera - viewers said fast flashy shots give them a headache. Keep "motion" in English.
- The last shot shows the big reaction to the answer. Nobody waves goodbye.
- When "host" is false, the shot shows NO person who could be mistaken for either host (objects, places, animals).
- Set "host" to true when the host is on screen in that shot (at least the first shot and about half of the shots), false otherwise.
""".format(kind=STYLES[STYLE]["kind"], host=STYLES[STYLE]["host"],
           outfits="; ".join(f"{k} ({v})" for k, v in WARDROBE.items()))

# Episode shapes rotate so no two videos in a row are built the same way (YouTube's
# "generic or repetitive" rule looks for one template on every upload).
# Format since 2026-12-06: QUESTION-HOOK episodes copied from what top trending pages do (insights/playbook.md,
# rewritten every Sunday night): timed reveals, versus, what-would-happen-if, myth busters, bets. Before that:
# the two hosts quiz each other on basic school knowledge; the viewer plays along.
SHAPES = {
    "reveal": ("TIMED REVEAL: A asks B (and the viewer) 2-3 questions on the topic. After each question, a short "
               "countdown or teasing beat lets the viewer guess before the answer. The last answer is the biggest surprise."),
    "versus": ("VERSUS: the hosts compare two things head to head (X vs Y, past vs present, tiny vs giant). Each picks a "
               "side, they check 2-3 rounds, and the final round flips the expected winner."),
    "whatif": ("WHAT WOULD HAPPEN IF: B asks a wild 'what would happen if...' question about the topic; A walks through "
               "it in 3 vivid steps while B reacts and guesses; the last step is the surprising real answer."),
    "myth": ("MYTH BUSTER: B confidently states a common belief about the topic; A calmly busts it with the real answer "
             "and one quick bonus question. Friendly, never arrogant."),
    "stakes": ("THE STAKES: they bet a silly chore on 3 questions about the topic. Keep score out loud; the last line "
               "reveals who lost and has to pay up."),
}


# JC's curated topic bank (topic_bank*.txt, 2026-12-11): the tag at the end of a topic picks the episode shape and
# adds the angle that makes that kind of topic work as a two-host quiz.
CURATED_SAFETY = ("These are not textbook questions, and no fact-checker is running: keep to the main, widely "
                  "documented facts (what the English Wikipedia article says), no exact figure you aren't sure of, and "
                  "if the popular claim is disputed or only partly true, make that part of the reveal.")
CATEGORY_ANGLES = {
    "what if": ("whatif", "3 escalating stages (in time: seconds, hours, years; or in depth or distance). B guesses what "
                "happens at each stage before A reveals it. Only physics scientists agree on; it is a thought "
                "experiment, so say what would really happen, never invent numbers."),
    "myth vs reality": ("myth", "B believes the popular claim, A shows what experiments or records actually show. "
                        "If the truth is 'partly true', say exactly which part. Never mock the viewer."),
    "mind trick": ("reveal", "A runs a quick live test on B (and the viewer) that shows the effect before naming it, "
                   "then explains it in one simple line. Educational only: never diagnose anyone, no mental-health "
                   "or medical claims, no advice."),
    "design": ("reveal", "B guesses why the everyday object is made that way (a wrong guess first), A reveals the real "
               "engineering reason and shows it working."),
    "word origins": ("stakes", "They bet on guessing which language each everyday word came from and what it first "
                     "meant. Only origins every dictionary agrees on; say each word clearly."),
}
for _es, _en in (("qué pasaría si", "what if"), ("mito o realidad", "myth vs reality"), ("truco mental", "mind trick"),
                 ("diseño", "design"), ("falsos amigos", "word origins")):
    CATEGORY_ANGLES[_es] = CATEGORY_ANGLES[_en]
CATEGORY_ANGLES["falsos amigos"] = ("stakes", "They bet on what each English or Spanish word really means or where it "
                                    "came from (false friends like embarrassed / embarazada). Only meanings every "
                                    "dictionary agrees on; say each English word slowly and clearly.")


def pick_shape():
    """Rotate shapes by how many videos this language has made, offset per style."""
    n = len(HISTORY.read_text(encoding="utf-8").splitlines()) if HISTORY.exists() else 0
    keys = list(SHAPES)
    return keys[(n + (0 if STYLE == "cartoon" else 2)) % len(keys)]


SINGLE_PROMPT = """You write ~65 second vertical YouTube Shorts told with {VISUALS}: QUESTION-HOOK episodes.
The channel: two Caribbean scientists (the two hosts) tackle one curious question per video - quizzes, versus battles,
"what would happen if" scenarios and myth busters about space, geography, animals, science and how the world works.
The viewer plays along and tries to answer before the hosts do. Every answer is a REAL, well-established fact.
Don't use any TV show's name. Follow the CHANNEL PLAYBOOK below (what top trending pages are doing this week).
Return ONLY valid JSON, no markdown fences:
{
  "title": "a short hook: the challenge or the hardest question, under 70 characters",
  "segments": [
    {
      "narration": "1-2 spoken sentences, 10-16 words, conversational, no emojis",
      "image": "one concrete cartoon scene that shows exactly what this narration says",
      "motion": "the ANIMATION for this shot, in English, about 25 words: what the characters DO with clear, smooth action, plus one calm camera move",
      "host": true,
      "search": "1 to 2 simple concrete nouns for a stock footage fallback",
      "card": "on-screen quiz graphic for this line, or empty: 'Q: <the question, max 8 words>', 'X: <wrong guess, 1-3 words>', 'A: <the answer, 1-4 words>' or 'S: <score like 2-1>'"
    }
  ],
  "outfit": "one wardrobe name",
  "music": "background score in English, about 15 words: genre, mood, tempo and 2-3 instruments, game-show energy",
  "description": "2 sentences: the challenge and the grade level. Do not give away the answers.",
  "tags": ["3 to 5 specific tags about THIS quiz's subject, never generic words like quiz, trivia, facts, shorts, viral"],
  "sources": ["1 to 3 exact ENGLISH Wikipedia article titles that confirm the answers"]
}
Rules:
- Give exactly 12 segments. The narration across all segments must total 150-165 words (about 65 seconds).
- HOOK: segment 1 throws down the challenge within 2 seconds (the grade level, the stakes or the first question).
  Segment 1's shot starts mid-action: a host already reacting on screen from the first frame, steady camera,
  no establishing shot, no walk-in.
  Never open with a greeting, "did you know" or a topic announcement. Never invent a statistic like "90% of adults fail".
{OPENER_RULE}- QUESTIONS: 2 or 3 questions on the episode's topic (the episode shape says how many). Ask each question clearly and
  completely, then give the viewer a beat to think (one reaction line or a countdown) BEFORE the answer is said.
- ANSWERS: say the correct answer plainly, then one short line on WHY in kid-simple words. Only textbook facts you are
  certain of - no trick wording, no answers that depend on a definition experts argue about, no recent changing
  numbers (like how many moons a planet has), never an invented year, number or quote. Avoid exact measurements
  (degrees, distances, temperatures, decimals): say "tipped on its side" rather than "tilted 98 degrees".
- Questions get harder as the episode goes. Mix in fun: wrong guesses, teasing, a running score.
- ENDING: the last segment is the payoff - the final answer and the verdict (passed, failed, who pays up) - and the
  video ends there. No goodbye, no recap, no "follow/like/subscribe", no question to the comments.
- TITLE: plain and specific (example style: "Can you name the only planet that spins on its side?"). No filler words
  like terrifying, bizarre, secret, weird, strange, surprising, hidden, shocking, mind-blowing. No ALL CAPS, no emojis.
- Visuals: a fun classroom or quiz-show set, a blank chalkboard, props and cutaway scenes that SHOW each answer
  (the planet, the animal, the map region). Never any written words or numbers in the pictures.
- Keep the pacing calm enough to follow: no flashing, no rapid-fire scene changes.
- CARDS (on-screen quiz graphics, in the video's language): the line that asks each question gets "Q: ..." (the
  question shortened to 8 words or fewer), the line that says the answer gets "A: ..." (1-4 words), a host's wrong
  guess may get "X: ..." and the line right after each scored answer gets "S: ..." with the running score (like "1-0"),
  so the score is always on screen. Every other line: "card": "".
  Never put the answer in a "Q" card, and leave at least one line (the thinking beat) between a Q and its A.
{BONUS_RULE}""" + IMAGE_RULES

STORY_4PART_PROMPT = """You write a gripping 4-part YouTube Shorts mini-series on ONE topic, told with {VISUALS}.
Each part must continue the story seamlessly with ZERO repetition of earlier parts.
- Part 1: Hook & the strange discovery/setup (ends on a cliffhanger: "Part 2 is on my page.")
- Part 2: The deeper mystery / what investigators found (ends on a cliffhanger: "Watch Part 3 next.")
- Part 3: The twist / the wildest theory or evidence (ends on a cliffhanger: "The final answer is in Part 4.")
- Part 4: The shocking conclusion & takeaway.

Return ONLY valid JSON, no markdown fences:
{
  "parts": [
    {
      "title": "catchy title (Part 1/4) - under 90 chars",
      "segments": [
        {
          "narration": "1-2 spoken sentences, 11-14 words, conversational, no emojis",
          "image": "one concrete cartoon scene that shows exactly what this narration says",
          "search": "1 to 2 simple concrete nouns for a stock footage fallback"
        }
      ],
      "description": "2 sentences with #shorts",
      "tags": ["tag1","tag2","tag3","tag4","tag5"]
    }
  ]
}
Rules:
- Give exactly 4 parts. Each part has exactly 12 segments, and its narration totals 140-160 words.
""" + IMAGE_RULES

# Spanish YouTube loses most viewers in second 1 (22% stayed vs 53% in English, Dec 2026 insights): in those
# languages the first spoken line IS the episode's question, short enough to land in about two seconds.
OPENER_LANGS = {x.strip() for x in os.getenv("OPENER_LANGS", "es,en").split(",") if x.strip()}
OPENER_MAX_WORDS = int(os.getenv("OPENER_MAX_WORDS", "8"))
OPENER_ON = FORMAT != "story" and LANG in OPENER_LANGS and OPENER_MAX_WORDS > 0
SINGLE_PROMPT = SINGLE_PROMPT.replace("{OPENER_RULE}", (
    f"- OPENING LINE: segment 1's narration is ONLY the episode's main question, {OPENER_MAX_WORDS} words or fewer, ending\n"
    "  with a question mark. No intro beat, no name, no setup before it: the very first words ARE the question.\n"
) if OPENER_ON else "")
FIRST_SHOT_MOTION = os.getenv("FIRST_SHOT_MOTION", "From the very first frame the host is already mid-reaction "
                              "(leaning in, eyebrows up, pointing at the question), no walk-in or intro; "
                              "the camera holds steady with only a slow push-in.")
BONUS_ON = LENGTH_SPLIT and FORMAT != "story" and not RESERVE
SINGLE_PROMPT = SINGLE_PROMPT.replace("{BONUS_RULE}", (
    "- BONUS QUESTION (segments 10 and 11): segment 10 asks one quick, self-contained bonus question with a short\n"
    "  countdown in the same line (card \"Q: ...\"); segment 11 gives its answer and the why (card \"A: ...\"). It is NOT\n"
    "  part of the score, and no other line mentions it, so the video still makes sense with those two lines cut out.\n"
    "  The main questions and the score are all settled in segments 1-9; segment 12 is the payoff.\n"
) if BONUS_ON else "")
SINGLE_PROMPT = SINGLE_PROMPT.replace("{VISUALS}", STYLES[STYLE]["visuals"])
STORY_4PART_PROMPT = STORY_4PART_PROMPT.replace("{VISUALS}", STYLES[STYLE]["visuals"])

LANG_RULES = {
    "es": """
LANGUAGE: This channel is for Spanish-speaking viewers in Latin America.
- Write "title", every "narration" line, "description" and "tags" in natural, neutral Latin American Spanish
  (Mexican usage, "ustedes" not "vosotros"), spelled with correct accents.
- Keep every "image" and "search" field in ENGLISH (they feed English-language image and stock search tools).
- Any cliffhanger line must also be in Spanish.
""",
}
DUO_RULES = {
    "es": """
DUO FORMAT: This video is a fast, funny back-and-forth between two hosts, never one narrator.
- Speaker "A" is the host (a Puerto Rican man). Speaker "B" is his co-host (a Dominican woman).
- Add "speaker": "A" or "B" to every segment. Alternate naturally: they react to each other, tease, ask and answer.
- A talks in Puerto Rican Spanish (wepa, mano, brutal, diablo, ¿tú sabes?, dímelo, chévere, ahora sí). B talks in
  Dominican Spanish (keloke, vaina, mi pana, ¿oíste?, déjame decirte, tremendo). Always spell it "keloke",
  never "klk" or "qué lo qué", so the voice pronounces it right. Real, warm everyday slang,
  easy to follow for any Latino viewer.
- Use slang lightly: about one expression every two or three lines, never the same one twice in a video. No greeting
  or catchphrase ("keloke", "mano", "mi pana") in the first three lines - open with the question or the bet itself,
  and B's first reply is about the question, not a greeting. Vary the slang from video to video.
- Every "narration" is the exact words that host says out loud, in first person. Never write "A dice..." or "B asegura...".
- Casual swearing (coño, diablo, carajo...) is OK now and then for flavor, never aimed at anyone, never an insult,
  and never in the title or the first two lines. Keep the facts accurate and specific; the humor rides on top of them.
- Segment 1 opens with A's hook. The last segment is A's payoff line.
- In "image" and "motion", never write "A" or "B": call them "the bearded host" and "the co-host". Only these two
  people ever appear on screen: no extra students, crowds or other characters.
""",
    "en": """
DUO FORMAT: This video is a fast, funny back-and-forth between two hosts, never one narrator.
- Speaker "A" is the host (a Puerto Rican guy). Speaker "B" is his co-host (a Dominican woman).
- Add "speaker": "A" or "B" to every segment. Alternate naturally: they react to each other, tease, ask and answer.
- Write in plain, natural everyday English only: no Spanish words, no slang phrases, no Spanglish.
  Their personalities come through in tone - A is hyped and playful, B is witty and teasing.
- Mild swearing is OK now and then, never aimed at anyone, never in the title or the first two lines. No insults. Keep the facts accurate and specific; the humor rides on top of them.
- Segment 1 opens with A's hook. The last segment is A's payoff line.
- In "image" and "motion", never write "A" or "B": call them "the bearded host" and "the co-host". Only these two
  people ever appear on screen: no extra students, crowds or other characters.
""",
}
ACCURACY_RULE = """
FACTS: only use facts you are sure are well established. Never invent a study, a university, a year, a statistic
or a quote. If you are not sure of an exact number or year, say it in general words ("scientists found...")."""
SINGLE_PROMPT += ACCURACY_RULE
if DUO:
    LANG_RULES = dict(LANG_RULES)
    LANG_RULES.pop("es", None)  # the duo speaks Caribbean Spanish, not neutral Mexican Spanish
    SINGLE_PROMPT += DUO_RULES.get(LANG, DUO_RULES["en"])
    if LANG == "es":
        SINGLE_PROMPT += """
LANGUAGE: Write "title", every "narration" line, "description" and "tags" in Spanish with correct accents.
Keep every "image", "motion", "music" and "search" field in ENGLISH.
"""
if LANG in LANG_RULES:
    SINGLE_PROMPT += LANG_RULES[LANG]
    STORY_4PART_PROMPT += LANG_RULES[LANG]

STORY_HEAD = """You write ~65 second vertical YouTube Shorts told with {VISUALS}: TRUE-STORY episodes of the series
"{SERIES}". Each episode tells ONE real, well-documented story of a person who beat a casino, a game show, a lottery or
a company's system with a clever trick, a loophole or pure skill - and what happened next. The two hosts tell it like
friends sharing a crazy story: host A tells most of it, co-host B asks exactly what the viewer is thinking ("wait, on
purpose?", "so how did nobody notice?"), reacts, and tells parts of it too. B speaks in at least 5 of the 12 segments;
A speaks in the rest. Every segment has "speaker".
Return ONLY valid JSON, no markdown fences:
{
  "title": "the hook as one plain sentence, under 60 characters",
  "segments": [
    {
      "speaker": "A or B",
      "narration": "1-2 spoken sentences, 10-16 words, conversational, no emojis",
      "image": "one concrete cartoon scene that shows exactly what this narration says",
      "motion": "the ANIMATION for this shot, in English, about 25 words: what the characters DO with clear, smooth action, plus one calm camera move",
      "host": false,
      "search": "1 to 2 simple concrete nouns for a stock footage fallback"
    }
  ],
  "outfit": "one wardrobe name",
  "music": "background score in English, about 15 words: genre, mood, tempo and 2-3 instruments, sly heist-movie energy",
  "description": "2 sentences: the setup and the question it raises. Do not give away how it ends.",
  "tags": ["3 to 5 specific tags about THIS story (the person, the game, the place), never generic words like story, facts, shorts, viral"],
  "sources": ["1 to 3 exact ENGLISH Wikipedia article titles about this story"]
}
Rules:
- Give exactly 12 segments. The narration across all segments must total 150-165 words (about 65 seconds).
- HOOK: segment 1 is the strangest true fact of the story in one line - a paradox that makes no sense yet (example
  style: "He lost ten dollars at roulette hundreds of times... on purpose."). No greeting, no "did you know", no
  "today we...", no topic announcement.
- STORY ARC: segments 2-4 the setup (who, where, and the one rule of the game in simple words); 5-8 the trick,
  step by step so anyone gets it (B asks the obvious question, A answers); 9-11 the twist (how it paid off, or how
  they got caught); 12 the payoff: how it ended (caught, banned, rich, the rule changed) in one punchy line. The
  video ends there.
- Explain it like to a friend: one idea per line, simple words. Use only well-documented details (the game, the
  place, the decade, the bet size if it's well known). Never invent a quote, a dollar amount, a year or a name.
- It's a story about a clever trick, NOT a how-to: never tell the viewer to gamble, bet or try it, no betting tips,
  no casino, app or brand promotion. If what they did was illegal, say plainly that they were caught or what it cost.
- ENDING: no goodbye, no recap, no "follow/like/subscribe", no question to the comments.
- TITLE: the hook as one plain sentence (example style: "He Lost $10 at Roulette Hundreds of Times on Purpose").
  No filler words like terrifying, bizarre, secret, weird, strange, surprising, hidden, shocking, mind-blowing. No ALL
  CAPS, no emojis. Do NOT add the series name or an episode number - they are added automatically.
- VISUALS (explainer-cartoon look): show the STORY, not a studio. Most shots show the story's scenes: the casino
  floor, the table seen from above, chips, cards, the wheel, the slot machine, the game-show board, the people
  involved. Use a close-up of the key object at the moment the trick happens and a top-down view of the table when
  explaining a rule. Set "host" to true ONLY for segment 1, the last segment and 1-2 reaction shots in between.
- The story's real people appear as ORIGINAL cartoon characters, never a real person's likeness: give each one a
  short fixed look (for example "a clean-shaven gambler with short brown hair in a teal suit and red tie") and repeat
  exactly those words in every shot they are in. Never give them a beard, glasses or gold hoop earrings, so nobody
  mistakes them for the hosts. In host shots, only the hosts are on screen.
- Outfit: "detective" for these stories, unless the story clearly happens somewhere another outfit fits better.
- Never any written words, numbers, logos or brand names in the pictures. Calm pacing: no flashing, no rapid cuts.
"""

STORY_PROMPT = (STORY_HEAD.replace("{VISUALS}", STYLES[STYLE]["visuals"]).replace("{SERIES}", SERIES.get(LANG, SERIES["en"]))
                + re.sub(r'- Set "host" to true when the host is on screen.*?\n', '- "host" follows the episode rule above.\n',
                         IMAGE_RULES.replace("big reaction to the answer", "big reaction to how it ended"))
                + ACCURACY_RULE)
if DUO:
    STORY_PROMPT += re.sub(r"Only these two\s+people ever appear on screen: no extra students, crowds or other characters\.",
                           "The story's people appear only in story shots, never next to the hosts.",
                           DUO_RULES.get(LANG, DUO_RULES["en"]))
    if LANG == "es":
        STORY_PROMPT += """
LANGUAGE: Write "title", every "narration" line, "description" and "tags" in Spanish with correct accents.
Keep every "image", "motion", "music" and "search" field in ENGLISH.
"""
elif LANG in LANG_RULES:
    STORY_PROMPT += LANG_RULES[LANG]


def _history_variant(text, swaps):
    """Turn a "beat the system" story prompt into the history-series one. A swap that no longer matches is skipped
    (the prompt still works, it just keeps that casino-flavored line) and logged, never a crash at 1 AM."""
    for old, new in swaps:
        if old in text:
            text = text.replace(old, new)
        else:
            print(f"  history prompt: no match for {old[:50]!r}")
    return text


HISTORY_WRITER_SWAPS = [
    (f'"{SERIES.get(LANG, SERIES["en"])}"', f'"{HISTORY_SERIES.get(LANG, HISTORY_SERIES["en"])}"'),
    ("Each episode tells ONE real, well-documented story of a person who beat a casino, a game show, a lottery or\n"
     "a company's system with a clever trick, a loophole or pure skill - and what happened next.",
     "Each episode tells ONE real, well-documented moment of history that sounds made up (a strange war, an\n"
     "accidental invention, a famous con, a lost object, an animal that made the news) - and how it ended."),
    ("sly heist-movie energy", "playful old-newsreel mystery energy"),
    ("(example\n  style: \"He lost ten dollars at roulette hundreds of times... on purpose.\")",
     "(example\n  style: \"In 1932, an army declared war on birds... and lost.\")"),
    ("segments 2-4 the setup (who, where, and the one rule of the game in simple words); 5-8 the trick,\n"
     "  step by step so anyone gets it (B asks the obvious question, A answers); 9-11 the twist (how it paid off, or how\n"
     "  they got caught); 12 the payoff: how it ended (caught, banned, rich, the rule changed) in one punchy line.",
     "segments 2-4 the setup (who, where, when, in simple words); 5-8 what happened, step by step\n"
     "  (B asks the obvious question, A answers); 9-11 the twist (the part nobody expects); 12 the payoff: how it\n"
     "  ended or what it changed, in one punchy line."),
    ("(the game, the\n  place, the decade, the bet size if it's well known)", "(the place, the year, the\n  people and the numbers everyone agrees on)"),
    ("- It's a story about a clever trick, NOT a how-to: never tell the viewer to gamble, bet or try it, no betting tips,\n"
     "  no casino, app or brand promotion. If what they did was illegal, say plainly that they were caught or what it cost.",
     "- Tell it with respect: if people were hurt or died, say so in one calm, plain line, with no graphic detail and\n"
     "  no jokes about the victims. If what someone did was illegal, say plainly what it cost them."),
    ("Most shots show the story's scenes: the casino\n  floor, the table seen from above, chips, cards, the wheel, the slot machine, the game-show board, the people\n"
     "  involved. Use a close-up of the key object at the moment the trick happens and a top-down view of the table when\n"
     "  explaining a rule.",
     "Most shots show the story's scenes: the places,\n  the period's streets, vehicles and machines, the key object, the people involved. Use a close-up of the key\n"
     "  object at the turning point and a wide view of the place when setting the scene."),
]
# The fact-checker is off, and history mistakes cost trust: JC's list is full of famous stories whose
# popular version is partly legend, so the writer must keep to what is documented and say when it isn't.
STORY_SAFETY = """
HISTORY ACCURACY (no fact-checker is running, so this is on you): tell only the version in the English Wikipedia
article. Use only numbers, dates and names you are sure of; otherwise say it in general words. If the popular
version is disputed or a legend (the topic may say so), say it on screen ("the story goes...", "legend says...")
and never present it as proven.
NO CASINO THEME: unless the story itself happens there, never mention or show casinos, roulette, cards, chips or
slot machines, even though the examples above do."""
HISTORY_STORY_PROMPT = _history_variant(STORY_PROMPT, HISTORY_WRITER_SWAPS) + STORY_SAFETY
STORY_PROMPT += STORY_SAFETY.replace("HISTORY ACCURACY", "STORY ACCURACY")


def writer_prompt():
    if FORMAT == "story":
        return HISTORY_STORY_PROMPT if CURRENT["series"] == "history" else STORY_PROMPT
    return SINGLE_PROMPT


PART_GOALS = [
    "Part 1: hook and the strange discovery or setup. End with a cliffhanger line: Part 2 is on my page.",
    "Part 2: the deeper mystery and what investigators found. End with a cliffhanger line: Watch Part 3 next.",
    "Part 3: the twist or wildest theory or evidence. End with a cliffhanger line: The final answer is in Part 4.",
    "Part 4: the shocking conclusion and takeaway.",
]


def parse_json_response(text: str):
    """Pull the JSON object out of the reply and tolerate trailing commas."""
    text = text.strip()
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        raise ValueError("no JSON object found in reply")
    body = text[start:end + 1]
    try:
        return json.loads(body)
    except json.JSONDecodeError:
        body = re.sub(r",\s*([}\]])", r"\1", body)
        try:
            return json.loads(body)
        except json.JSONDecodeError:
            # Pollinations Text often drops the comma between two items on separate lines ("}\n {",
            # "\"a\"\n \"b\":"): every reply failed with "Expecting ',' delimiter" on 2026-12-11/12.
            # JSON strings can't hold a raw line break, so a value ending a line followed by a new item needs one.
            body = re.sub(r'([}\]"]|\d|true|false|null)([ \t]*\r?\n\s*)(?=[{\["])', r"\1,\2", body)
            return json.loads(body)


# Casual swearing is fine (the owner's call), but never insults aimed at someone.
INSULT_RE = re.compile(r"\b(?:pendej|cabr[oó]n|hijo de puta|puta\b|mamag[uü]ev|est[uú]pid|idiota|imb[eé]cil|"
                       r"bitch|bastard|idiot|stupid|moron|dumbass|asshole|loser\b)", re.I)
# YouTube limits ads when swearing is in the title or the first ~7 seconds, so keep it out of those.
PROFANITY_RE = re.compile(r"\b(?:co[ñn]o|carajo|mierda|pu[ñn]eta|joder|chingad|verga|culo|damn|shit|hell\b|"
                          r"crap|wtf|fuck)", re.I)


# The outfit must match the episode's setting (owner's rule). Keywords in the title and scenes decide;
# the writer's own pick stays when nothing clearly points elsewhere.
SETTING_WORDS = {
    "space": r"planet|moon\b|solar system|\bsun\b|\bstars?\b|constellation|comet|asteroid|meteor|galax|astronaut|orbit|"
             r"planeta|\bluna\b|sistema solar|\bsol\b|estrella|constelaci|cometa|asteroide|meteor|astronauta|[oó]rbita",
    "winter": r"winter|\bsnow|\bice\b|polar|penguin|hibernat|solstice|arctic|antarctic|blizzard|"
              r"invierno|nieve|hielo|polo norte|polo sur|ping[uü]in|hibern|solsticio|[aá]rtic|ant[aá]rtid",
    "explorer": r"river|mountain|desert|rainforest|jungle|volcano|continent|ocean|island|\bmap\b|compass|coral|dinosaur|fossil|"
                r"\br[ií]o\b|monta[nñ]a|desierto|selva|volc[aá]n|continente|oc[eé]ano|\bisla|mapa|br[uú]jula|coral|dinosaurio|f[oó]sil",
    "detective": r"history|ancient|pyramid|pharaoh|egypt|\brom(e|an)|greece|greek|maya|aztec|inca|viking|explorer[s]? of|invent|"
                 r"historia|antigu|pir[aá]mide|fara[oó]n|egipt|romano|grecia|griego|azteca|inca\b|vikingo|invent",
}


def outfit_for_setting(d):
    text = " ".join([str(d.get("title", ""))] + [str(s.get("image", "")) + " " + str(s.get("narration", ""))
                                               for s in d.get("segments", []) if isinstance(s, dict)]).lower()
    hits = {k: len(re.findall(v, text)) for k, v in SETTING_WORDS.items()}
    best = max(hits, key=hits.get)
    if hits[best] >= 3 and hits[best] >= 2 * sorted(hits.values())[-2]:
        return best
    return d.get("outfit") if d.get("outfit") in WARDROBE else DEFAULT_OUTFIT


# Ollama structured output: the local writer must return exactly 12 segments with every field.
SCRIPT_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "segments": {"type": "array", "minItems": 12, "maxItems": 12, "items": {
            "type": "object",
            "properties": {"speaker": {"type": "string", "enum": ["A", "B"]}, "narration": {"type": "string"},
                           "image": {"type": "string"}, "motion": {"type": "string"}, "host": {"type": "boolean"},
                           "search": {"type": "string"}, "card": {"type": "string"}},
            "required": ["speaker", "narration", "image", "motion", "host", "search", "card"]}},
        "outfit": {"type": "string"}, "music": {"type": "string"}, "description": {"type": "string"},
        "tags": {"type": "array", "items": {"type": "string"}},
        "sources": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["title", "segments", "outfit", "music", "description", "tags", "sources"],
}


def _words(text):
    return re.findall(r"[^\W_]+(?:['’][^\W_]+)?", text)


def _short_opener(seg, title=""):
    """Spanish quizzes open on the question alone. A short question followed by a little extra
    ("¿X? ¡A ver!") keeps just the question; a long or missing question is rejected."""
    narr = seg["narration"]
    m = re.match(r"\s*[¡¿]?[^?]*\?", narr)
    if not m or len(_words(m.group(0))) > OPENER_MAX_WORDS:
        # a short greeting before the question ("¡Keloke! ¿...?", "Okay, quick one. What...?") - keep the
        # first short question in the line instead of throwing the whole script away (2026-12-11: local drafts
        # were rejected for this again and again and the Spanish reserve got nothing all night)
        m = next((q for q in re.finditer(r"(?:¿[^¿?]*|(?<=[.!¡:…]\s)[^.!?¡¿:…]*|(?<=[.!:…])[^.!?¡¿:…\s][^.!?¡¿:…]*)\?", narr)
                  if 2 <= len(_words(q.group(0))) <= OPENER_MAX_WORDS), None)
        if not m:
            # 2026-12-12: the local Spanish writers kept opening with a greeting or a statement and every spare
            # video was rejected all night. When the title is itself a short question, that question opens the video.
            t = re.sub(r"\s*[|(\[].*$", "", str(title or "")).strip()
            if t.endswith("?") and 2 <= len(_words(t)) <= OPENER_MAX_WORDS and t.count("?") == 1:
                seg["narration"] = ("¿" + t.lstrip("¿¡") if LANG == "es" else t)
                print("  opening line replaced by the title's question")
                return True
            return False
    q = m.group(0).strip()
    if q.count("¿") > q.count("?"):
        return False
    if not q.startswith("¿") and LANG == "es":
        q = "¿" + q.lstrip("¡")
    seg["narration"] = q
    return True


def _clean_card(card):
    """Keep only well-formed quiz cards ("Q: ...", "A: ...", "X: ...", "S: ..."); anything else is dropped."""
    c = re.sub(r"\s+", " ", str(card or "")).strip()
    m = re.match(r"(Q|A|X|S)\s*[:\-]\s*(.{1,90})$", c, re.I)
    if not m or PROFANITY_RE.search(c) or INSULT_RE.search(c):
        return ""
    return f"{m.group(1).upper()}: {m.group(2).strip()}"


def valid_single(d):
    """Check one video script and derive narration, scenes and timing weights from segments."""
    if not isinstance(d, dict):
        return False
    segs = d.get("segments")
    if not isinstance(segs, list) or not 10 <= len(segs) <= 14:
        print(f"  script has {len(segs) if isinstance(segs, list) else 0} segments (needs 10-14) - rejected")
        return False
    clean = []
    for s in segs:
        if not isinstance(s, dict):
            return False
        narr = str(s.get("narration", "")).strip()
        # the voice reads "klk" letter by letter - always write it the way it's said
        narr = re.sub(r"\b(?:klk|qu[eé] lo qu[eé])\b", lambda m: "Keloke" if m.group(0)[0].isupper() else "keloke",
                      narr, flags=re.I)
        img = str(s.get("image", "")).strip()
        if not narr or not img:
            print("  a segment is missing its narration or image - rejected")
            return False
        clean.append({"narration": narr, "image": img, "search": str(s.get("search", "")).strip(),
                      "motion": str(s.get("motion", "")).strip(), "host": bool(s.get("host", False)),
                      "speaker": "B" if str(s.get("speaker", "")).strip().upper() == "B" else "A",
                      "card": _clean_card(s.get("card", ""))})
    if OPENER_ON and not _short_opener(clean[0], d.get("title", "")):
        print(f"  first line isn't a question of {OPENER_MAX_WORDS} words or fewer - rejected")
        return False
    # TikTok (Dec 2026): most viewers leave at 0:01. The first shot opens on a host already mid-reaction,
    # with a steady camera - no walk-in, no establishing shot, no fast move.
    first = clean[0]
    first["host"] = True
    if FIRST_SHOT_MOTION and FIRST_SHOT_MOTION.lower() not in first["motion"].lower():
        first["motion"] = f"{FIRST_SHOT_MOTION} {first['motion']}".strip()
    if DUO:
        # both hosts must really talk (a script with every line on one host had slipped through)
        if min(sum(s["speaker"] == w for s in clean) for w in "AB") < 4:
            print("  script doesn't alternate the two hosts - rejected")
            return False
        # the hosts' letters A/B are labels, not names: drop them when a line calls the other host
        # "A" or "B" ("B, I bet you..." -> "I bet you...", "Open it, B!" -> "Open it!")
        for s in clean:
            # a "A:" / "B -" speaker label pasted into the spoken line is dropped, not a reason to reject
            s["narration"] = re.sub(r"^\s*(?:host\s*|speaker\s*)?[AB]\s*[:\-–—]\s*", "", s["narration"], flags=re.I) or s["narration"]
            t = re.sub(r"^(\s*[¡¿]?)[AB]\s*,\s*", r"\1", s["narration"])
            t = re.sub(r"\s*,\s*[AB]\s*(?=[!?.,;:]|$)", "", t)
            if t != s["narration"] and t.strip():
                s["narration"] = re.sub(r"^(\W*)(\w)", lambda m: m.group(1) + m.group(2).upper(), t)
        # lines must be spoken, not narrated about the hosts ("B asegura que...", "A says...")
        if any(re.match(r"\s*[AB]\b\s*(?::|dice|asegura|muestra|cita|exclama|reconoce|sugiere|says|shows|argues|claims)",
                        s["narration"]) for s in clean):
            print("  script narrates the hosts in third person - rejected")
            return False
    if any(INSULT_RE.search(s["narration"]) for s in clean) or INSULT_RE.search(str(d.get("title", ""))):
        print("  script has an insult - rejected")
        return False
    if PROFANITY_RE.search(str(d.get("title", ""))) or any(PROFANITY_RE.search(s["narration"]) for s in clean[:2]):
        print("  swearing in the title or first lines (YouTube limits ads for that) - rejected")
        return False
    words = sum(len(s["narration"].split()) for s in clean)
    if not MIN_WORDS <= words <= MAX_WORDS:
        print(f"  script has {words} words (needs {MIN_WORDS}-{MAX_WORDS}) - rejected")
        return False
    if not str(d.get("title", "")).strip():
        print("  script has no title - rejected")
        return False
    if trending._FILLER_RE.search(str(d["title"])):
        print("  title uses a filler word - rejected")
        return False  # "terrifying/bizarre/secret..." titles all look alike
    d["bonus"] = None
    if BONUS_ON and len(clean) == 12:
        b0, b1 = BONUS_SEGS
        cards = [s.get("card", "") for s in clean]
        if cards[b0].startswith("Q:") and cards[b1].startswith("A:") and \
                not any(c.startswith("S:") for c in cards[b0:b1 + 1]):
            d["bonus"] = [b0, b1]
        else:
            print("  no clean bonus question in segments 10-11 - this video posts at one length everywhere")
    d["narration"] = " ".join(s["narration"] for s in clean)
    d["scenes"] = [{"prompt": s["image"], "search": s["search"], "motion": s["motion"], "host": s["host"],
                    "speaker": s["speaker"], "card": s["card"]} for s in clean]
    d["lines"] = [(s["speaker"], s["narration"]) for s in clean]
    d["outfit"] = str(d.get("outfit", "")).strip().lower()
    if d["outfit"] not in WARDROBE:
        d["outfit"] = DEFAULT_OUTFIT
    d["outfit"] = outfit_for_setting(d)
    d["music"] = str(d.get("music", "")).strip() or "light cinematic documentary score, curious mood, soft piano and strings"
    d["weights"] = [len(s["narration"].split()) for s in clean]
    desc = re.sub(r"#\w+", "", str(d.get("description", ""))).strip()
    d["description"] = f"{desc}\n\n{CHANNEL_PITCH.get(LANG, CHANNEL_PITCH['en'])}\n#shorts".strip()
    d["sources"] = [str(x).strip() for x in (d.get("sources") or []) if str(x).strip()][:4]
    generic = {"science", "facts", "fact", "shorts", "short", "viral", "fyp", "trending", "funny", "education",
               "ciencia", "datos", "curiosidades", "viral", "educación"}
    tags = [str(t).strip().lstrip("#") for t in (d.get("tags") or []) if str(t).strip()]
    d["tags"] = [t for t in tags if t.lower() not in generic][:5]
    return True


def valid_story(res):
    parts = res.get("parts") if isinstance(res, dict) else None
    return isinstance(parts, list) and len(parts) == 4 and all(valid_single(p) for p in parts)


def groq_models(key):
    env = os.getenv("GROQ_MODELS", "").strip()
    if env:
        return [m.strip() for m in env.split(",") if m.strip()]
    try:
        r = http("GET", GROQ_MODELS_URL, headers={"Authorization": f"Bearer {key}"}, timeout=30)
        if r.status_code == 200:
            live = {m.get("id") for m in r.json().get("data", [])}
            avail = [m for m in DEFAULT_GROQ_MODELS if m in live]
            if avail:
                return avail
            print(f"  Groq: preferred models not listed. Some available: {sorted(x for x in live if x)[:12]}")
        else:
            print(f"  Groq model list -> HTTP {r.status_code}")
    except Exception as e:
        print(f"  Groq model list error: {e}")
    return DEFAULT_GROQ_MODELS


def gemini_models():
    env = os.getenv("GEMINI_MODELS", "").strip()
    if env:
        return [m.strip() for m in env.split(",") if m.strip()]
    return DEFAULT_GEMINI_MODELS


def llm_candidates(system_prompt: str, user_prompt: str, judge=False):
    """Yield parsed JSON from each provider in order. English: the PC's local AI first, the online services as
    backups. Spanish: the online services first while their free limits allow (better Spanish), the PC's AI
    (Gemma) as backup (owner's choice, 2026-12-06)."""
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]
    # Grading (2026-12-12): one judge for both languages - the PC's gpt-oss when it runs, then the online services,
    # never Pollinations (2026-12-12 night: with every free quota gone it was the only Spanish judge left and graded
    # every Spanish draft 6-40, so no Spanish spare video was made, while English drafts graded by gpt-oss scored 92-100).
    if judge:
        yield from _local_candidates(messages)
        yield from _online_candidates(messages, pollinations=False)
    elif LANG == "es" and os.getenv("ES_ONLINE_FIRST", "1") == "1":
        yield from _online_candidates(messages)
        yield from _local_candidates(messages)
    else:
        yield from _local_candidates(messages)
        yield from _online_candidates(messages)


def _local_candidates(messages):
    # Local AI on the PC (free, no daily limit), then the online services as backups.
    schema = SCRIPT_SCHEMA if '"segments"' in str(messages) else None
    for text in local.chat(messages, temperature=0.85, schema=schema):
        try:
            d = parse_json_response(text)
        except Exception as e:  # noqa: BLE001
            print(f"  Local reply not usable: {e}")
            break
        yield d
        # The local writer often comes in short: if this script was too short or too long, ask it to fix
        # just the length (keeps the content) before the online services are tried.
        if schema and isinstance(d, dict) and isinstance(d.get("segments"), list):
            for _ in range(2):
                words = sum(len(str(x.get("narration", "")).split()) for x in d["segments"] if isinstance(x, dict))
                if MIN_WORDS <= words <= MAX_WORDS:
                    break
                fix = (f"Your script has {words} spoken words. It must have {MIN_WORDS + 10}-{MAX_WORDS - 20} words in total "
                       f"(about 13-15 words in each of the 12 narrations). Rewrite the narrations to that length - same "
                       f"questions, same answers, same facts, same speakers - and return the full JSON again.")
                more = messages + [{"role": "assistant", "content": text}, {"role": "user", "content": fix}]
                got = list(local.chat(more, temperature=0.6, schema=schema))
                if not got:
                    break
                try:
                    text, d = got[0], parse_json_response(got[0])
                except Exception:  # noqa: BLE001
                    break
                print(f"  local writer fixed the length ({words} words before)")
                yield d



def _online_candidates(messages, pollinations=True):
    system_prompt, user_prompt = messages[0]["content"], messages[1]["content"]
    gem_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if gem_key and not limits.out("gemini"):
        for model in gemini_models():
            if limits.out("gemini"):
                break
            try:
                r = http(
                    "POST", GEMINI_URL.format(model=model),
                    headers={"x-goog-api-key": gem_key, "Content-Type": "application/json"},
                    json={
                        "systemInstruction": {"parts": [{"text": system_prompt}]},
                        "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
                        "generationConfig": {
                            "temperature": 0.85,
                            "maxOutputTokens": 12000,
                            "responseMimeType": "application/json",
                        },
                    },
                    timeout=150,
                )
                print(f"  Gemini {model} -> HTTP {r.status_code}")
                if r.status_code == 200:
                    raw = r.json()["candidates"][0]["content"]["parts"][0]["text"]
                    yield parse_json_response(raw)
                else:
                    print(f"    detail: {r.text[:140]}")
                    limits.hit("gemini", r.status_code, r.text)
            except Exception as e:
                print(f"  Gemini {model} error: {e}")

    groq_key = os.environ.get("GROQ_API_KEY", "").strip()
    if groq_key and not limits.out("groq"):
        for model in groq_models(groq_key):
            if limits.out("groq"):
                break
            try:
                r = http(
                    "POST", GROQ_URL,
                    headers={"Authorization": f"Bearer {groq_key}", "Content-Type": "application/json"},
                    json={
                        "model": model,
                        "temperature": 0.85,
                        "max_tokens": 8000,
                        "response_format": {"type": "json_object"},
                        "messages": messages,
                    },
                    timeout=120,
                )
                print(f"  Groq {model} -> HTTP {r.status_code}")
                if r.status_code == 200:
                    yield parse_json_response(r.json()["choices"][0]["message"]["content"])
                else:
                    print(f"    detail: {r.text[:140]}")
                    limits.hit("groq", r.status_code, r.text)
            except Exception as e:
                print(f"  Groq {model} error: {e}")

    for text in openrouter.chat(messages):
        try:
            yield parse_json_response(text)
        except Exception as e:  # noqa: BLE001
            print(f"  OpenRouter reply not usable: {e}")

    # OpenAI (paid, cheap): the dependable backup when the free tiers are out
    for text in oai.chat(messages):
        try:
            yield parse_json_response(text)
        except Exception as e:  # noqa: BLE001
            print(f"  OpenAI reply not usable: {e}")

    if not pollinations:
        return
    try:
        pol_key = os.environ.get("POLLINATIONS_API_KEY", "").strip()
        headers = {"Content-Type": "application/json"}
        if pol_key:
            headers["Authorization"] = f"Bearer {pol_key}"
        r = http(
            "POST", POLLINATIONS_URL,
            headers=headers,
            json={"model": "openai", "messages": messages},
            timeout=90,
        )
        print(f"  Pollinations Text -> HTTP {r.status_code}")
        if r.status_code == 200:
            yield parse_json_response(r.json()["choices"][0]["message"]["content"])
    except Exception as e:
        print(f"  Pollinations Text error: {e}")


def call_llm(system_prompt: str, user_prompt: str, validate, attempts=2, judge=False):
    for attempt in range(1, attempts + 1):
        if not local.available():
            limits.wait_for_any(["gemini", "groq", "openrouter", "openai"])
        for res in llm_candidates(system_prompt, user_prompt, judge=judge):
            if validate(res):
                return res
            print("  LLM output failed validation, trying next provider")
        print(f"  LLM attempt {attempt}/{attempts} produced no valid script")
    return None


def generate_story_by_parts(topic):
    """Smaller requests: one part at a time, each told what came before."""
    parts = []
    for i, goal in enumerate(PART_GOALS, 1):
        prior = " | ".join(p["narration"][:250] for p in parts) or "none"
        user = (
            f"Topic: {topic}\n"
            f"This is Part {i} of a 4-part series. {goal}\n"
            f"The title must end with (Part {i}/4).\n"
            f"Earlier parts, do not repeat them: {prior}"
        )
        print(f"  Generating part {i}/4")
        res = call_llm(SINGLE_PROMPT, user, valid_single, attempts=2)
        if not res:
            return None
        parts.append(res)
    return parts


def fallback_single(topic, part_label=""):
    kws = extract_keywords(topic, max_words=2)
    base_search = " ".join(kws) if kws else "night sky"
    title = f"{topic[:75].capitalize()} {part_label}".strip()
    sentences = [
        f"{topic.capitalize()}.",
        "Most people think they already know the whole story, but the real details are far stranger than the textbook version.",
        "When researchers looked closer at the timeline, they found patterns that nobody could easily explain.",
        "Every new piece of evidence raised an even bigger question, forcing experts to rethink what they assumed was true.",
        "Even today, the smartest minds in the field still debate what actually happened here.",
        "Follow for more deep dives into the strangest mysteries in the world.",
    ]
    return {
        "title": title,
        "narration": " ".join(sentences),
        "description": f"The strange story behind {topic}. #shorts",
        "tags": ["mystery", "facts", "unexplained", "science", "shorts"],
        "scenes": [{"prompt": f"{topic}, cartoon scene", "search": base_search} for _ in sentences],
        "weights": [len(s.split()) for s in sentences],
        "fallback": True,
    }


# ---------------------------------------------------------------- virality score
# A second AI pass grades each script against the channel's niche, 0-100. It is an
# estimate to compare videos with each other, not a promise of views: virality_log.csv
# keeps every score so it can be checked against real views later and recalibrated.
# Owner's bars (2026-12-06 evening): 80+ is made for a posting slot, 70-79 only as a reserve, under 70 thrown away.
POST_MIN = int(os.getenv("POST_MIN_VIRALITY", "80"))
RESERVE_MIN = int(os.getenv("RESERVE_MIN_VIRALITY", "70"))
DISCARD_BELOW = int(os.getenv("DISCARD_BELOW_VIRALITY", "70"))
MIN_SCORE = RESERVE_MIN if RESERVE else POST_MIN   # below this the script is rewritten
SCRIPT_TRIES = int(os.getenv("SCRIPT_TRIES", "2"))  # most scripts written per video
SWAP_BELOW = int(os.getenv("SWAP_TOPIC_BELOW", "45"))  # verified but this weak -> try the next topic
TOPIC_TRIES = int(os.getenv("TOPIC_TRIES", "3"))       # most topics tried per video
SCORE_PARTS = {"hook": 25, "tension": 20, "payoff": 15, "broad_appeal": 15, "pacing": 10, "title": 10, "originality": 5}
PENALTIES = {"health_or_money_advice": 30, "shock_bait": 15, "generic_template": 15, "inaccurate": 25, "spoken_cta": 10}

JUDGE_PROMPT = """You are a strict YouTube Shorts editor. You grade one script for a channel whose premise is:
two Caribbean scientists tackle one curious question per video (quiz, versus, what-if, myth buster) and the viewer plays along.
Judge how likely the video is to keep a random Shorts viewer watching to the end and to be shared, compared with the
best quiz Shorts. Most scripts deserve 40-70; only exceptional ones earn 85+.

Score each part (integers, never above the maximum):
- hook (0-25): does the first line make a random viewer want to test themselves in the first 2 seconds?
- tension (0-20): do the viewer have a real moment to guess before each answer, with rising difficulty or stakes?
- payoff (0-15): are the answers satisfying ("oh, I knew that!" or "no way") with a clean verdict at the end?
- broad_appeal (0-15): are the questions about things everyone learned in school or runs into in everyday life, not niche trivia?
- pacing (0-10): does every line add something, with no filler or repetition?
- title (0-10): is the title specific, honest and click-worthy without clickbait words?
- originality (0-5): does it feel different from these recent videos on the channel: {recent}

List any of these flags that apply (else an empty list): health_or_money_advice, shock_bait, generic_template,
inaccurate, spoken_cta.

Return ONLY JSON:
{{"hook": 0, "tension": 0, "payoff": 0, "broad_appeal": 0, "pacing": 0, "title": 0, "originality": 0,
  "flags": [], "tip": "one short sentence: the single weakest spot and how to fix it"}}"""


STORY_JUDGE_PROMPT = """You are a strict YouTube Shorts editor. You grade one script for a channel whose premise is:
two Caribbean scientists tell one true "beat the system" story per video (a person who beat a casino, a game show, a
lottery or a company with a clever trick). Judge how likely the video is to keep a random Shorts viewer watching to the
end and to be shared, compared with the best storytelling explainer Shorts. Most scripts deserve 40-70; only
exceptional ones earn 85+.

Score each part (integers, never above the maximum):
- hook (0-25): is line 1 a true paradox that makes a random viewer NEED to know how, within 2 seconds?
- tension (0-20): does every line raise a question the next one answers, with a twist before the end?
- payoff (0-15): does the ending land cleanly (caught, banned, rich, the rule changed)?
- broad_appeal (0-15): can someone who never played the game follow it with no background?
- pacing (0-10): does every line move the story, with no filler or repetition?
- title (0-10): is the title specific, honest and click-worthy without clickbait words?
- originality (0-5): does it feel different from these recent videos on the channel: {recent}

List any of these flags that apply (else an empty list): health_or_money_advice (includes any gambling tip or
encouragement to bet), shock_bait, generic_template, inaccurate, spoken_cta.

Return ONLY JSON:
{{"hook": 0, "tension": 0, "payoff": 0, "broad_appeal": 0, "pacing": 0, "title": 0, "originality": 0,
  "flags": [], "tip": "one short sentence: the single weakest spot and how to fix it"}}"""


HISTORY_JUDGE_PROMPT = _history_variant(STORY_JUDGE_PROMPT, [
    ('one true "beat the system" story per video (a person who beat a casino, a game show, a\n'
     'lottery or a company with a clever trick)',
     'one wild, true moment of history per video (a strange war, an accidental invention, a\n'
     'famous con, a lost object)'),
    ("(caught, banned, rich, the rule changed)", "(how it ended or what it changed)"),
    ("can someone who never played the game follow it with no background?",
     "can someone who never heard of it follow it with no background?"),
])


def recent_titles(k=15):
    titles = []
    try:
        import csv
        with open(notify.LOG, encoding="utf-8") as f:
            titles = [r["title"] for r in csv.DictReader(f) if r.get("lang") == LANG and r.get("title")]
    except Exception:
        pass
    if len(titles) < k and HISTORY.exists():
        titles += HISTORY.read_text(encoding="utf-8").splitlines()
    return titles[-k:]


# Owner's call 2026-12-08: the grader was too harsh (no English script reached 80 on Dec 8), so every
# grade is eased by 20%. The bars stay 80 to post / 70 reserve, which now means a raw grade of 67 / 58.
SCORE_EASE = float(os.getenv("SCORE_EASE", "1.2"))


def _valid_score(d):
    if not isinstance(d, dict) or any(k not in d for k in SCORE_PARTS):
        return False   # a reply missing grades is not a grade of 0
    try:
        parts = {k: max(0, min(int(round(float(d.get(k, 0)))), mx)) for k, mx in SCORE_PARTS.items()}
    except (TypeError, ValueError):
        return False
    flags = [str(f).strip() for f in (d.get("flags") or []) if str(f).strip() in PENALTIES]
    d["parts"], d["flags"] = parts, flags
    d["raw"] = max(0, min(100, sum(parts.values()) - sum(PENALTIES[f] for f in flags)))
    d["score"] = min(100, int(round(d["raw"] * SCORE_EASE)))
    d["tip"] = str(d.get("tip", "")).strip()[:160]
    return True


LOCAL_JUDGE = os.getenv("LOCAL_JUDGE", "gpt-oss:20b")


def score_script(data):
    """{"score": 0-100, "parts": {...}, "flags": [...], "tip": "..."} or None if no AI answered."""
    script = "\n".join(f"{who}: {line}" for who, line in data.get("lines", []))
    user = f"TITLE: {data.get('title', '')}\nSCRIPT:\n{script}"
    story_judge = HISTORY_JUDGE_PROMPT if CURRENT["series"] == "history" else STORY_JUDGE_PROMPT
    prompt = (story_judge if FORMAT == "story" else JUDGE_PROMPT).format(recent="; ".join(recent_titles()) or "none yet")
    # one fixed judge, so the A/B is fair and both languages are graded alike
    active, local.ACTIVE["writer"] = local.ACTIVE["writer"], (LOCAL_JUDGE if local.has(LOCAL_JUDGE) else None)
    try:
        res = call_llm(prompt, user, _valid_score, attempts=1, judge=True)
    finally:
        local.ACTIVE["writer"] = active
    if res:
        return {k: res[k] for k in ("score", "raw", "parts", "flags", "tip")}
    return None


# Owner's call 2026-12-06: no fact-checking (it was rejecting most scripts). 2026-12-28: off indefinitely, it never
# comes back by itself. To turn it on again, set FACTCHECK_OFF_UNTIL to a past date (or empty).
FACTCHECK_OFF_UNTIL = os.getenv("FACTCHECK_OFF_UNTIL", "9999-12-31")


def FACTCHECK_SKIPPED():
    return bool(FACTCHECK_OFF_UNTIL) and time.strftime("%Y-%m-%d") <= FACTCHECK_OFF_UNTIL


def fact_check(data, topic):
    """Multi-layer check (factcheck.py). Returns (verified, errors)."""
    if FACTCHECK_SKIPPED():
        data["fact_status"], data["fact_checkers"] = "skipped", []
        return True, []
    gk = os.environ.get("GROQ_API_KEY", "").strip()
    res = factcheck.check(data, topic, LANG, gemini_models(), groq_models(gk) if gk else DEFAULT_GROQ_MODELS)
    data["fact_status"] = res.get("status", "verified" if res["verified"] else "flagged")
    data["fact_checkers"] = res.get("checkers", [])
    return res["verified"], res["errors"]


def weekly_playbook(max_chars=2200):
    """insights/playbook.md: script patterns from this week's top trending pages (rewritten every Sunday night)."""
    f = Path("insights/playbook.md")
    if not f.exists():
        return ""
    text = f.read_text(encoding="utf-8")
    parts = re.findall(r"^## (Copy this.*?|Drop this.*?|This week.*?)\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    out = "\n".join(f"{h}:\n{b.strip()}" for h, b in parts)[:max_chars]
    # tools/trend_study.py: the opening lines of this week's most-viewed niche Shorts (pattern only, never the words)
    hooks = Path("insights/trend_hooks.md")
    if hooks.exists():
        m = re.search(rf"^## Hooks that worked this week \({LANG.upper()}\)\s*\n(.*?)(?=^## |\Z)",
                      hooks.read_text(encoding="utf-8"), re.M | re.S)
        if m and m.group(1).strip() and "no openings" not in m.group(1):
            out += ("\nOpening lines of this week's most-viewed Shorts in our niche (copy HOW fast and clearly the "
                    "question lands, never their words):\n" + m.group(1).strip()[:900])
    return out


def channel_lessons(max_chars=1200):
    """The '## Lessons' part of insights/latest.md (written daily from the real analytics)."""
    f = Path("insights/latest.md")
    if not f.exists():
        return ""
    text = f.read_text(encoding="utf-8")
    m = re.search(r"^## Lessons\s*\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    body = (m.group(1) if m else "").strip()
    if not body or "No data yet" in body:
        return ""
    return body[:max_chars]


FIX_ROUNDS = int(os.getenv("FIX_ROUNDS", "2"))


def fix_facts(d, errors):
    """Targeted repair: give the local writer its script and the fact-checker's corrections, and have it change
    only the wrong lines (a full rewrite usually brings new mistakes). Returns a valid script or None."""
    keep = {k: d.get(k) for k in ("title", "segments", "outfit", "music", "description", "tags", "sources")}
    segs = []
    for sc, (who, line) in zip(d.get("scenes", []), d.get("lines", [])):
        segs.append({"speaker": who, "narration": line, "image": sc.get("prompt", ""), "motion": sc.get("motion", ""),
                     "host": bool(sc.get("host")), "search": sc.get("search", ""), "card": sc.get("card", "")})
    if segs:
        keep["segments"] = segs
    fixes = "\n".join(f"- WRONG: {e.get('claim')}\n  TRUE: {e.get('fix')}" for e in errors)
    if FORMAT == "story":
        msg = (f"A fact-checker found these mistakes in your story script:\n{fixes}\n\n"
               "Fix ONLY the lines with mistakes so every detail matches the documented story. If a detail can't be "
               "confirmed, say it in general words or drop it. Keep everything else the same: 12 segments, same speakers, "
               "150-165 words in total. Return the full JSON.\n\n" + json.dumps(keep, ensure_ascii=False))
    else:
      msg = (f"A fact-checker found these mistakes in your quiz script:\n{fixes}\n\n"
           "Fix ONLY the lines with mistakes so every question has one clearly correct answer that the script states "
           "correctly. If a question can't be made clearly correct, replace it with a different easy school question on "
           "the same topic (and update that line's Q/A card to match). Keep everything else the same: 12 segments, same "
           "speakers, 150-165 words in total. Avoid exact "
           "numbers that change over time (moon counts, records). Return the full JSON.\n\n"
           + json.dumps(keep, ensure_ascii=False))
    for text in local.chat([{"role": "system", "content": writer_prompt()}, {"role": "user", "content": msg}],
                           temperature=0.4, schema=SCRIPT_SCHEMA):
        try:
            new = parse_json_response(text)
        except Exception:  # noqa: BLE001
            return None
        return new if valid_single(new) else None
    return None


def write_and_score(topic):
    """Write up to SCRIPT_TRIES scripts for a topic and keep the best-scoring one."""
    """Every script is fact-checked first: a script with wrong facts never wins over an
    accurate one, whatever its score (YouTube won't pay for AI that misleads people)."""
    shape = pick_shape() if FORMAT == "quiz" else "story"
    tag = topic_tag(topic)
    angle = ""
    if FORMAT == "quiz" and tag in CATEGORY_ANGLES:
        shape, angle = CATEGORY_ANGLES[tag]
        angle = f"\nAngle for this kind of topic: {angle}\n{CURATED_SAFETY}"
    CURRENT["series"] = story_series(topic) if FORMAT == "story" else "system"
    best, notes = None, ""
    rank = lambda d: (d["_accurate"], d["virality"]["score"] or 0)
    lessons = channel_lessons()
    if lessons:
        print("  using lessons from the channel's real analytics")
    playbook = weekly_playbook()
    for attempt in range(1, SCRIPT_TRIES + 1):
        if local.available():   # A/B: drafts take turns between the installed local writers
            ws = local.writers()
            local.ACTIVE["writer"] = ws[(attempt - 1) % len(ws)]
        if FORMAT == "story":
            user = f"The true story: {plain_topic(topic)}" + notes
        else:
            user = f"Topic: {plain_topic(topic)}\nEpisode shape: {SHAPES[shape]}" + angle + notes
        hook = dict(week_plan()).get(topic)
        if hook:
            user += f'\nOpening line, chosen from what works on this channel. Use it as segment 1: "{hook}"'
        if playbook and FORMAT == "quiz":   # the weekly playbook is built from quiz-niche trends
            user += "\nCHANNEL PLAYBOOK (copy what works, avoid what doesn't):\n" + playbook
        if lessons:
            user += ("\nWhat the channel's real analytics show so far (use as guidance, never mention it, "
                     "never break the rules above for it):\n" + lessons)
        res = call_llm(writer_prompt(), user, valid_single)
        if not res:
            continue
        res["shape"], res["_topic"], res["format"] = shape, topic, FORMAT
        if FORMAT == "story":
            res["series"] = CURRENT["series"]
        res["virality"] = score_script(res) or {"score": None, "parts": {}, "flags": [], "tip": ""}
        early = res["virality"]["score"]
        if early is not None and early < DISCARD_BELOW:
            CURRENT["best_seen"] = max(CURRENT.get("best_seen") or 0, early)
            print(f"  script {attempt}: virality {early}/100 - under {DISCARD_BELOW}, thrown away  {res['title']}")
            if res["virality"].get("tip"):
                notes = f"\nAn editor said the last draft's weakest spot was: {res['virality']['tip']} Fix that."
            continue
        verified, errors = fact_check(res, plain_topic(topic))
        repaired, first_score = False, res["virality"]
        for _ in range(FIX_ROUNDS if local.available() else 0):
            if verified or not errors:
                break
            try:
                fixed = fix_facts(res, errors)
            except Exception as e:  # noqa: BLE001
                print(f"  fact repair error ({e})")
                fixed = None
            if not fixed:
                break
            fixed["shape"], fixed["_topic"], fixed["format"] = shape, topic, FORMAT
            res, repaired = fixed, True
            verified, errors = fact_check(res, plain_topic(topic))
            print(f"  fixed the flagged facts -> {'VERIFIED' if verified else str(len(errors)) + ' still flagged'}")
        res["_accurate"] = verified   # False also when too few checkers answered: never assumed accurate
        res["verified"] = verified
        res["fact_errors"] = errors
        res["virality"] = (score_script(res) if repaired else first_score) or {"score": None, "parts": {}, "flags": [], "tip": ""}
        if errors:
            v = res["virality"]
            if v["score"] is not None and "inaccurate" not in v["flags"]:  # don't take the points off twice
                v["score"] = max(0, v["score"] - PENALTIES["inaccurate"])
            v["flags"] = sorted(set(v["flags"]) | {"inaccurate"})
        sc = res["virality"]["score"]
        res["writer"] = local.ACTIVE["writer"] or "online"
        print(f"  script {attempt} [{res['writer']}]: virality {sc if sc is not None else '?'}/100  "
              f"facts {'VERIFIED' if verified else (str(len(errors)) + ' flagged' if errors else 'not verified')}  {res['title']}")
        for e in res["fact_errors"]:
            print(f"    wrong: {e.get('claim')} -> {e.get('fix')}")
        if best is None or rank(res) > rank(best):
            best = res
        if res["_accurate"] and (sc is None or sc >= MIN_SCORE):
            break
        notes = ""
        if res["fact_errors"]:
            notes += "\nThe last draft had WRONG FACTS - do not repeat them: " + "; ".join(
                f"{e.get('claim')} (true: {e.get('fix')})" for e in res["fact_errors"])
        if res["virality"].get("tip"):
            notes += f"\nAn editor said the last draft's weakest spot was: {res['virality']['tip']} Fix that."
    if best:
        best.pop("_accurate", None)
    return best


def _story_episode_number(series="system"):
    """Next episode number of a story series: its story topics already used + its story videos queued + 1."""
    stories = {t for t in load_story_topics() if story_series(t) == series}
    used = set(HISTORY.read_text(encoding="utf-8").splitlines()) if HISTORY.exists() else set()
    n = len(stories & used)
    if QUEUE_DIR and Path(QUEUE_DIR).exists():
        for f in Path(QUEUE_DIR).glob(f"{LANG}_*/*.json"):
            try:
                item = json.loads(f.read_text(encoding="utf-8"))
            except Exception:
                continue
            d = item.get("data") or {}
            if (d.get("format") == "story" and item.get("topic") not in used
                    and d.get("series", story_series(item.get("topic"))) == series):
                n += 1
    return n + 1


def _quiz_episode_number():
    """Next quiz-series episode: quiz topics used since the series began + quiz videos waiting in the queue + 1."""
    stories = set(load_story_topics())
    lines = HISTORY.read_text(encoding="utf-8").splitlines() if HISTORY.exists() else []
    since = [t for t in lines[QUIZ_SERIES_FROM.get(LANG, 0):] if t.strip() and t not in stories]
    used = set(lines)
    n = len(dict.fromkeys(since))
    if QUEUE_DIR and Path(QUEUE_DIR).exists():
        for f in Path(QUEUE_DIR).glob(f"{LANG}_*/*.json"):
            try:
                item = json.loads(f.read_text(encoding="utf-8"))
            except Exception:
                continue
            d = item.get("data") or {}
            if d.get("format") != "story" and "#" in str(d.get("title", "")) and item.get("topic") not in used:
                n += 1
    return n + 1


def generate_daily_scripts():
    items = _generate_daily_scripts()
    for topic, data in items:
        if "#" in str(data.get("title", "")):
            continue
        base = re.sub(r"\s*[|:\-–—]\s*$", "", str(data["title"]).strip())
        if data.get("format") == "story":
            series = data.get("series") or story_series(topic)
            data["title"] = f"{base} | {series_name(series)} #{_story_episode_number(series)}"
        elif not RESERVE and QUIZ_SERIES.get(LANG):
            # reserve videos post on any day, so they stay unnumbered
            data["title"] = f"{base} | {QUIZ_SERIES[LANG]} #{_quiz_episode_number()}"
    return items


def _generate_daily_scripts():
    if MODE != "story" and VIDEOS_PER_RUN == 1:
        banked = take_from_bank()
        if banked:
            return [banked]
    if MODE == "story":
        topic = pick_topics(1)[0]
        print(f"MODE: 4-Part Story | Topic: {topic}\n")
        res = call_llm(STORY_4PART_PROMPT, f"Topic: {topic}", valid_story, attempts=1)
        if res:
            return [(topic, p) for p in res["parts"]]
        print("  Full story request failed - generating part by part")
        parts = generate_story_by_parts(topic)
        if parts:
            return [(topic, p) for p in parts]
        print("  Story LLM failed - generating 4 distinct fallback parts")
        return [(topic, fallback_single(topic, f"(Part {i}/4)")) for i in range(1, 5)]

    topics = pick_topics(VIDEOS_PER_RUN)
    print(f"MODE: {VIDEOS_PER_RUN} topic(s): {topics} | style: {STYLE}\n")
    results = []
    for t in topics:
        res, tried = None, [t]
        for n in range(TOPIC_TRIES):
            CURRENT["best_seen"] = 0   # best grade of a draft that was thrown away (else "best 0" hid the real grade)
            cand = write_and_score(tried[-1])
            sc = ((cand or {}).get("virality") or {}).get("score") or CURRENT["best_seen"]
            ok = bool(cand and cand.get("verified")) and sc >= MIN_SCORE   # 70+ to post, 65+ for a reserve
            if ok and (res is None or sc > ((res.get("virality") or {}).get("score") or 0)):
                res, t = cand, tried[-1]
            if res:
                break
            if n == TOPIC_TRIES - 1:
                break
            # not verified, or verified but weak: try the next topic
            try:
                skip = load_history() | set(topics) | set(tried)
                if RESERVE:
                    alt = [x for x in load_topics() if x not in skip and trending.safe(x)][:1]
                elif FORMAT == "story":
                    alt = pick_story_topics(1, skip)
                else:
                    alt = trending.pick(1, load_topics(), skip)
            except Exception:
                alt = []
            if not alt:
                break
            why = f"best {sc}/100" if sc else "no draft passed the script rules"
            print(f"  no script at {MIN_SCORE}+ for '{tried[-1]}' ({why}) - trying: {alt[0]}")
            tried.append(alt[0])
        if res is None:
            print("  NO VERIFIED SCRIPT - nothing will be rendered for this slot (the reserve covers it)")
            bar = "the fact-check and " if not FACTCHECK_SKIPPED() else ""
            notify.send(f"{LANG.upper()} {STYLE}: no script good enough",
                        f"Tried {len(tried)} topics; no script passed {bar}the {MIN_SCORE}+ score. "
                        + ("No spare video was made this time." if RESERVE else "The slot will use a reserve video."),
                        tags="warning")
            continue
        results.append((t, res))
    return results


def ensure_voice(voice_id: str):
    VOICES.mkdir(exist_ok=True)
    onnx = VOICES / f"{voice_id}.onnx"
    cfg = VOICES / f"{voice_id}.onnx.json"

    if onnx.exists() and cfg.exists() and onnx.stat().st_size > 1000:
        return onnx

    parts = voice_id.split("-")
    lang_region, name, quality = parts[0], parts[1], parts[2]
    lang = lang_region.split("_")[0]
    base = f"{HF_VOICES_ROOT}/{lang}/{lang_region}/{name}/{quality}/{voice_id}"

    print(f"  Downloading voice: {voice_id} ...")
    for dest, ext in ((onnx, ".onnx"), (cfg, ".onnx.json")):
        try:
            r = http("GET", base + ext, timeout=300)
            if r.status_code == 200:
                dest.write_bytes(r.content)
                print(f"    {dest.name} ({len(r.content)//1024} KB)")
            else:
                return None
        except Exception:
            return None
    return onnx if onnx.exists() else None


def _piper(onnx, text, out_wav, length_scale=1.0):
    try:
        p = subprocess.run(
            ["piper", "--model", str(onnx), "--length_scale", f"{length_scale:.3f}",
             "--output_file", str(out_wav)],
            input=text, capture_output=True, text=True
        )
    except FileNotFoundError:
        return False
    return p.returncode == 0 and out_wav.exists() and out_wav.stat().st_size > 10000


def _target_scale(dur, current=1.0):
    """Piper length_scale that brings the video (audio + 0.6s tail) into 60-70s."""
    total = dur + 0.6
    if TARGET_MIN_SEC <= total <= TARGET_MAX_SEC:
        return None
    goal = (TARGET_MIN_SEC + TARGET_MAX_SEC) / 2 - 0.6
    # Keep speech natural: never faster than 0.75 or slower than 1.15.
    return min(max(current * goal / dur, 0.75), 1.15)


def _fit_length(wav):
    """Last resort: speed up / slow down the finished audio (pitch kept) to land in 62-68 s."""
    dur = audio_duration(wav)
    total = dur + 0.6
    if TARGET_MIN_SEC <= total <= TARGET_MAX_SEC:
        return
    goal = (TARGET_MIN_SEC + TARGET_MAX_SEC) / 2 - 0.6
    tempo = min(max(dur / goal, 0.85), 1.2)
    tmp = wav.with_name("voice_tempo.wav")
    sh(["ffmpeg", "-y", "-i", str(wav), "-filter:a", f"atempo={tempo:.4f}", str(tmp)])
    tmp.replace(wav)
    print(f"  adjusted tempo x{tempo:.2f}: {dur:.1f}s -> {audio_duration(wav):.1f}s")
    # Still short after the slowest natural tempo (2026-12-09: an ES video ended at 59.6 s and failed the 60 s check,
    # so the slot fell to a reserve): end on a short music-only beat instead of losing the video.
    short = TARGET_MIN_SEC - (audio_duration(wav) + 0.6)
    if 0 < short <= PAD_MAX_SEC:
        sh(["ffmpeg", "-y", "-i", str(wav), "-af", f"apad=pad_dur={short + 0.3:.2f}", str(tmp)])
        tmp.replace(wav)
        print(f"  added {short + 0.3:.1f}s of quiet ending -> {audio_duration(wav):.1f}s")


def generate_voiceover(text, out_wav, voice_id=None):
    voice_id = voice_id or random.choice(SAFE_VOICES)
    print(f"  Using voice: {voice_id}")
    onnx = ensure_voice(voice_id)

    if onnx and _piper(onnx, text, out_wav):
        dur = audio_duration(out_wav)
        scale = _target_scale(dur)
        if scale is not None:
            print(f"  narration {dur:.1f}s is outside 60-70s - re-voicing at length_scale {scale:.2f}")
            if _piper(onnx, text, out_wav, scale):
                print(f"  narration now {audio_duration(out_wav):.1f}s")
        _fit_length(out_wav)
        print("  voiceover via piper")
        return voice_id

    # espeak-ng fallback: pick a speed (words per minute) that lands near 65s.
    words = len(text.split())
    wpm = int(min(max(words / (64.4 / 60), 130), 200))
    p = subprocess.run(
        ["espeak-ng", "-v", ESPEAK_VOICE, "-s", str(wpm), "-w", str(out_wav), text],
        capture_output=True, text=True
    )
    if p.returncode != 0 or not out_wav.exists():
        raise SystemExit("All TTS methods failed")
    _fit_length(out_wav)
    print("  voiceover via espeak-ng")
    return "espeak-ng"


def audio_duration(path):
    p = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", str(path)],
        capture_output=True, text=True, check=True
    )
    return float(p.stdout.strip())


def create_fallback_image():
    img = Image.new("RGB", (WIDTH, HEIGHT))
    draw = ImageDraw.Draw(img)
    for y in range(HEIGHT):
        r = int(15 + (y / HEIGHT) * 35)
        g = int(15 + (y / HEIGHT) * 25)
        b = int(35 + (y / HEIGHT) * 55)
        draw.line([(0, y), (WIDTH, y)], fill=(r, g, b))
    return img


def generate_ai_image(prompt, dest, seed):
    """Cartoon image from Pollinations. Returns True if a good image was saved."""
    key = os.environ.get("POLLINATIONS_API_KEY", "").strip()
    if not key:
        return False
    model = os.getenv("POLLINATIONS_IMAGE_MODEL", "flux").strip() or "flux"
    full = f"{prompt.strip()}, {IMAGE_STYLE}"
    url = POLLINATIONS_IMAGE_URL + urllib.parse.quote(full[:900], safe="")
    try:
        r = http(
            "GET", url,
            headers={"Authorization": f"Bearer {key}"},
            params={"model": model, "width": 720, "height": 1280, "seed": seed, "nologo": "true"},
            timeout=180,
        )
    except Exception as e:
        print(f"    image error: {e}")
        return False
    ctype = r.headers.get("content-type", "")
    if r.status_code == 200 and ctype.startswith("image") and len(r.content) > 10000:
        try:
            dest.write_bytes(r.content)
            normalize_for_reel(dest)
            return True
        except Exception as e:
            print(f"    image decode error: {e}")
            return False
    print(f"    image detail: HTTP {r.status_code} {ctype} {r.text[:140]}")
    return False


def search_pixabay_video(pixabay_key, query, used_ids):
    r = http(
        "GET", PIXABAY_VIDEO_URL,
        headers=HEADERS,
        params={"key": pixabay_key, "q": query, "safesearch": "true", "per_page": 20},
        timeout=25,
    )
    if r.status_code != 200:
        return None
    for h in r.json().get("hits", []):
        if h["id"] in used_ids:
            continue
        vids = h.get("videos", {})
        for quality in ("medium", "large", "small"):
            url = vids.get(quality, {}).get("url")
            if url:
                used_ids.add(h["id"])
                return url
    return None


def search_pixabay_photo(pixabay_key, query, used_ids):
    r = http(
        "GET", PIXABAY_PHOTO_URL,
        headers=HEADERS,
        params={
            "key": pixabay_key,
            "q": query,
            "image_type": "photo",
            "orientation": "vertical",
            "safesearch": "true",
            "per_page": 20,
        },
        timeout=25,
    )
    if r.status_code != 200:
        return None
    hits = r.json().get("hits", [])
    if not hits:
        return None
    vertical = [h for h in hits if h.get("imageHeight", 0) > h.get("imageWidth", 0)]
    pool = vertical if vertical else hits
    for h in pool:
        if h["id"] not in used_ids:
            used_ids.add(h["id"])
            return h.get("largeImageURL") or h.get("webformatURL")
    return pool[0].get("largeImageURL") or pool[0].get("webformatURL")


def fetch_media(scenes, topic, out_dir, used_vid_ids, used_img_ids, local_ai=False):
    """local_ai=True (PC render with ComfyUI up): when Pollinations fails, the scene is left as a plain placeholder
    image and the PC's own Qwen/Wan draws it (owner 2026-12-09: "if pollinations fail use our local ai"), never
    Pixabay stock footage."""
    out_dir.mkdir(parents=True, exist_ok=True)
    media = []
    pixabay_key = os.environ.get("PIXABAY_API_KEY", "").strip()
    ai_enabled = bool(os.environ.get("POLLINATIONS_API_KEY", "").strip())
    topic_kws = extract_keywords(topic, max_words=2)
    video_seed = random.randint(1, 999999)

    for i, scene in enumerate(scenes):
        prompt = scene["prompt"] if isinstance(scene, dict) else str(scene)
        search_hint = scene.get("search", "") if isinstance(scene, dict) else ""

        queries = []
        if search_hint:
            queries.append(search_hint)
        prompt_kws = extract_keywords(prompt.split(",")[0], max_words=2)
        if prompt_kws:
            queries.append(" ".join(prompt_kws))
        if topic_kws:
            queries.append(" ".join(topic_kws))
            queries.append(topic_kws[0])
        queries.extend(["night sky", "dark forest", "abstract dark"])
        unique_queries = list(dict.fromkeys(queries))

        found = None

        if ai_enabled and AI_STATE["fail"] < 3:
            dest = out_dir / f"scene_{i:02d}.jpg"
            if generate_ai_image(prompt, dest, video_seed):
                print(f"  scene {i+1} -> Pollinations cartoon image")
                AI_STATE["fail"] = 0
                found = ("image", dest)
            else:
                AI_STATE["fail"] += 1
                if AI_STATE["fail"] >= 3:
                    print("  Pollinations images failed 3 times in a row - using Pixabay for the rest")
            time.sleep(1)

        if not found and local_ai:
            dest = out_dir / f"placeholder_{i:02d}.jpg"   # comfy_wan draws a keyframe for it (name checked there)
            create_fallback_image().save(dest, quality=92)
            print(f"  scene {i+1} -> drawn by the local AI on the PC")
            found = ("image", dest)

        if not found and pixabay_key:
            for q in unique_queries:
                try:
                    vid_url = search_pixabay_video(pixabay_key, q, used_vid_ids)
                    if vid_url:
                        dest = out_dir / f"scene_{i:02d}.mp4"
                        vr = http("GET", vid_url, headers=HEADERS, timeout=45)
                        if vr.status_code == 200 and len(vr.content) > 50000:
                            dest.write_bytes(vr.content)
                            print(f"  scene {i+1} -> Pixabay Video ({q})")
                            found = ("video", dest)
                            break
                except Exception as e:
                    print(f"  scene {i+1} Pixabay Video error ({q}): {e}")
                time.sleep(0.3)

        if not found and pixabay_key:
            for q in unique_queries:
                try:
                    img_url = search_pixabay_photo(pixabay_key, q, used_img_ids)
                    if img_url:
                        dest = out_dir / f"scene_{i:02d}.jpg"
                        ir = http("GET", img_url, headers=HEADERS, timeout=25)
                        if ir.status_code == 200 and len(ir.content) > 10000:
                            dest.write_bytes(ir.content)
                            normalize_for_reel(dest)
                            print(f"  scene {i+1} -> Pixabay Photo ({q})")
                            found = ("image", dest)
                            break
                except Exception as e:
                    print(f"  scene {i+1} Pixabay Photo error ({q}): {e}")

        if not found:
            dest = out_dir / f"scene_{i:02d}.jpg"
            create_fallback_image().save(dest, quality=92)
            print(f"  scene {i+1} -> Gradient fallback")
            found = ("image", dest)

        media.append(found)

    return media


def fmt_ass_time(sec: float) -> str:
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = sec % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def build_captions_ass(narration: str, total_dur: float, out_ass: Path, lines=None, weights=None, big=False):
    """Burned-in captions. With the per-line voice timings (weights), each caption stays inside its own line's time,
    so they don't drift. big=True is the story look (copied from the explainer Short the owner picked): bold white
    words, 3 at a time, thick black outline, in the lower middle of the frame."""
    if lines and weights and len(lines) == len(weights) and sum(weights) > 0:
        k = total_dur / float(sum(weights))
        spans, t = [], 0.0
        for text, w in zip(lines, weights):
            spans.append((t, w * k, str(text)))
            t += w * k
    else:
        spans = [(0.0, total_dur, narration)]
    per = 3 if big else 4
    style = ("Style: Default,DejaVu Sans,92,&H00FFFFFF,&H0000FFFF,&H00000000,&H80000000,"
             "-1,0,0,0,100,100,0,0,1,7,3,2,60,60,620,1\n\n") if big else (
             "Style: Default,DejaVu Sans,64,&H00FFFFFF,&H0000FFFF,&H00000000,&H80000000,"
             "-1,0,0,0,100,100,0,0,1,5,2,2,80,80,260,1\n\n")
    header = (
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        f"PlayResX: {WIDTH}\n"
        f"PlayResY: {HEIGHT}\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding\n"
        + style +
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    out = [header]
    for start, span, text in spans:
        words = text.split()
        chunks = [" ".join(words[i:i + per]) for i in range(0, len(words), per)] or [""]
        total_chars = sum(max(len(c), 1) for c in chunks)
        t = start
        for c in chunks:
            dur = span * (max(len(c), 1) / total_chars)
            safe_text = c.replace("{", "").replace("}", "").replace("\n", " ")
            out.append(f"Dialogue: 0,{fmt_ass_time(t)},{fmt_ass_time(min(t + dur, total_dur))},Default,,0,0,0,,{safe_text}\n")
            t += dur
    out_ass.write_text("".join(out), encoding="utf-8")


def scene_durations(n, total, weights):
    """Give each scene screen time in proportion to the words narrated over it."""
    if weights and len(weights) == n and sum(weights) > 0:
        s = float(sum(weights))
        return [total * w / s for w in weights]
    return [total / n] * n


def host_text(data):
    """The host's identity plus this video's outfit, for every shot prompt."""
    outfit = data.get("outfit", DEFAULT_OUTFIT)
    return f"{STYLES[STYLE]['host']}, wearing {WARDROBE.get(outfit, WARDROBE[DEFAULT_OUTFIT])}"


# New character pictures approved from the phone live on the PC (tools/make_characters.py); they win over assets/.
CHAR_DIR = Path(os.getenv("CHAR_DIR", "/mnt/g/Jarvis Wan2.2/characters/approved"))


def _asset(name):
    for d in (CHAR_DIR, Path("assets")):
        if (d / name).exists():
            return d / name
    return None


def host_ref(data):
    """Reference picture of the host in this video's outfit (falls back to the signature outfit)."""
    outfit = data.get("outfit", DEFAULT_OUTFIT)
    for name in (f"host_{STYLE}_{outfit}.png", f"host_{STYLE}_{DEFAULT_OUTFIT}.png", f"host_{STYLE}.png"):
        if _asset(name):
            return _asset(name)
    return None


def cohost_ref(data):
    """Reference picture of the co-host in this video's outfit, or None until she is designed."""
    outfit = data.get("outfit", DEFAULT_OUTFIT)
    for name in (f"cohost_{STYLE}_{outfit}.png", f"cohost_{STYLE}_{DEFAULT_OUTFIT}.png"):
        if _asset(name):
            return _asset(name)
    return None


# The writer often labels people in shot descriptions as "A", "B", "Host A", "two scientists"... The picture
# models don't know who that is, and when the other host's picture isn't passed they invent someone (usually a
# second copy of the man). So labels are rewritten to plain descriptions and any hint of the other host brings
# her/his reference picture along.
_VERBS = (r"holds?|holding|points?|pointing|looks?|looking|smiles?|smiling|nods?|nodding|leans?|leaning|lifts?|"
          r"turns?|slides?|watches|watching|listens?|listening|gestures?|gesturing|stands?|standing|counts?|counting|"
          r"flips?|flipping|high-fives?|grins?|grinning|raises?|raising|laughs?|laughing|shrugs?|reacts?|is|was|"
          r"and|with|faces|facing|studies|studying|taps?|tapping|writes?|writing|reads?|reading|shows?|showing|"
          r"jumps?|walks?|sits?|sitting|waves?|waving|claps?|clapping|frowns?|gasps?|whispers?|says|asks|answers")
_LABEL = {w: re.compile(rf"\b{w}['’]s\b|\b{w}\b(?=\s+(?:{_VERBS})\b)") for w in "AB"}
_LABEL_AFTER = {w: re.compile(rf"\b(and|to|at|toward|towards|beside|with|from|behind|near|while|as|than) {w}\b")
                for w in "AB"}
_HOST_A = "the bearded man host"
_HOST_B = "the woman co-host with glasses"
_A_WORDS = re.compile(r"\b(the bearded man host|recurring scientist|he|him|his|man|guy|bearded|beard|puerto rican)\b", re.I)
_B_WORDS = re.compile(r"\b(the woman co-host|co-?host|she|her|woman|girl|lady|ella|compa[nñ]era|dominican)\b", re.I)
# Words that can only mean one of OUR hosts (not any person in a history scene): a shot the writer marked
# "no host" but that describes one of them is cast with her/his reference picture instead of a made-up look-alike.
_A_ID = re.compile(r"\b(the bearded man host|recurring scientist|puerto rican|bearded|thick (?:full )?(?:dark )?beard)\b", re.I)
_B_ID = re.compile(r"\b(the woman co-host|co-?host|dominican|woman scientist)\b", re.I)
_BOTH_WORDS = re.compile(r"\b(both|two|hosts|they|them|their|together|pair|duo|each other|one another|"
                         r"scientists|friends|ambos|los dos|juntos)\b", re.I)


def _name_hosts(text):
    """'A and B at the counter, B points' -> plain descriptions the picture models understand."""
    text = str(text or "")
    text = re.sub(r"\b(?:the\s+)?(?:host|speaker)\s*A\b", _HOST_A, text, flags=re.I)
    text = re.sub(r"\b(?:the\s+)?(?:host|speaker)\s*B\b", _HOST_B, text, flags=re.I)
    for w, name in (("A", _HOST_A), ("B", _HOST_B)):
        text = _LABEL[w].sub(lambda m: name + (m.group(0)[-2:] if m.group(0).endswith(("'s", "’s")) else ""), text)
        text = _LABEL_AFTER[w].sub(lambda m: f"{m.group(1)} {name}", text)
    text = re.sub(r"\bthe recurring scientist\b", _HOST_A, text, flags=re.I)
    return text


def cast_scenes(data):
    """DUO: put whoever is talking on screen. Lines by B show the co-host when her
    picture exists, otherwise a scene-only shot (never the wrong character).
    When the shot also shows the other host, her/his own picture goes along so nobody is invented."""
    if not DUO:
        return data["scenes"]
    b_ref = cohost_ref(data)
    a_ref = host_ref(data)
    out = []
    pairs = fixed = 0
    for sc in data["scenes"]:
        sc = dict(sc)
        for k in ("prompt", "motion"):
            if sc.get(k):
                sc[k] = _name_hosts(sc[k])
        text = str(sc.get("prompt", "")) + " " + str(sc.get("motion", ""))
        who = sc.get("speaker")
        if not sc.get("host"):
            a_id, b_id = _A_ID.search(text), _B_ID.search(text)
            if a_id or b_id:
                sc["host"] = True
                fixed += 1
                if bool(a_id) != bool(b_id):
                    who = "B" if b_id else "A"
        if who == "B" and sc.get("host"):
            if b_ref:
                sc["host_ref"] = str(b_ref)
                sc["host_text"] = COHOST[STYLE]
            else:
                sc["host"] = False
        other_named = _A_WORDS.search(text) if who == "B" else _B_WORDS.search(text)
        if sc.get("host") and a_ref and b_ref and (other_named or _BOTH_WORDS.search(text)):
            sc["other_ref"] = str(a_ref if who == "B" else b_ref)
            if who == "B":
                sc["host_text"] = f"{COHOST[STYLE]}, next to the host, {host_text(data)}"
            else:
                sc["host_text"] = f"{host_text(data)}, next to his co-host, {COHOST[STYLE]}"
            pairs += 1
        out.append(sc)
    print(f"  cast: {pairs} two-host shots get both reference pictures; {fixed} 'no host' shots that described a host now use the real picture")
    return out


def duo_voiceover(data, out_wav):
    """Both hosts' voices (voice_engine: Chatterbox for Spanish, VoiceStudio otherwise; every line checked
    by Whisper). Returns per-line timing weights, or None when no engine could make them."""
    if not (DUO and data.get("lines")):
        return None
    comfy_wan.free()  # the voice engine and Wan share one 16 GB card
    if not voice_engine.engines(LANG):
        return None
    lengths = voice_engine.dialogue(data["lines"], out_wav, language=LANG)
    if not lengths:
        print("  voices failed - trying once more")
        time.sleep(20)
        lengths = voice_engine.dialogue(data["lines"], out_wav, language=LANG, seed=31)
    voicestudio.release()
    if not lengths:
        print("  voices failed twice")
        return None
    if voice_engine.LAST["weak"]:
        data.setdefault("_notes", []).append(f"unclear voice lines {voice_engine.LAST['weak']}")
    before = audio_duration(out_wav)
    _fit_length(out_wav)
    k = audio_duration(out_wav) / before if before else 1.0
    # word timings for the captions, from the FINAL voice track (after the tempo change)
    words = speechcheck.transcribe([out_wav], LANG).get(str(out_wav), [])
    if words:
        data["_words"] = words
    return [x * k for x in lengths]


def render_video(media, audio, narration, out_mp4, title, weights=None, music=None, lines=None, big_captions=False,
                 data=None):
    dur = audio_duration(audio)
    total = dur + 0.6
    durs = scene_durations(len(media), total, weights)
    clips = []

    for i, (kind, path) in enumerate(media):
        clip = WORK / f"clip_{i:02d}.mp4"
        per = durs[i]
        frames = max(int(per * FPS), 2)
        if kind == "wan":
            src = audio_duration(path) or per
            stretch = max(per / src, 1.0)
            vf = (
                f"setpts={stretch:.4f}*PTS,"
                f"scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=increase:flags=lanczos,"
                f"crop={WIDTH}:{HEIGHT},fps={FPS},format=yuv420p"
            )
            sh([
                "ffmpeg", "-y", "-i", str(path), "-t", f"{per:.3f}",
                "-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
                "-r", str(FPS), "-an", str(clip),
            ])
        elif kind == "video":
            vf = (
                f"scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=increase,"
                f"crop={WIDTH}:{HEIGHT},fps={FPS},format=yuv420p"
            )
            sh([
                "ffmpeg", "-y", "-stream_loop", "-1", "-i", str(path), "-t", f"{per:.3f}",
                "-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
                "-r", str(FPS), "-an", str(clip),
            ])
        else:
            z = (
                "min(zoom+0.0003,1.06)"
                if i % 2 == 0
                else "if(lte(zoom,1.0),1.06,max(1.001,zoom-0.0003))"
            )
            vf = (
                f"scale={WIDTH*2}:{HEIGHT*2}:flags=lanczos,"
                f"zoompan=z='{z}':d={frames}:x='iw/2-(iw/zoom/2)':"
                f"y='ih/2-(ih/zoom/2)':s={WIDTH}x{HEIGHT}:fps={FPS},format=yuv420p"
            )
            sh([
                "ffmpeg", "-y", "-loop", "1", "-i", str(path), "-t", f"{per:.3f}",
                "-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
                "-r", str(FPS), "-an", str(clip),
            ])
        clips.append(clip)

    listing = WORK / "concat.txt"
    listing.write_text("".join(f"file '{c.resolve().as_posix()}'\n" for c in clips))
    silent = WORK / "silent.mp4"
    sh(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(listing), "-c", "copy", str(silent)])

    # Captions: word-by-word, timed by Whisper to the real voice (captions.py); the old even spread otherwise.
    ass_path = WORK / "captions.ass"
    data = data or {}
    keys = captions.keywords([sc.get("card", "") for sc in data.get("scenes", [])])
    # stories keep their big 3-word captions; quizzes use the Whisper-timed word captions when available
    if big_captions or not (data.get("lines") and data.get("_words")
                            and captions.build(data["lines"], data["_words"], dur, ass_path, keys)):
        build_captions_ass(narration, dur, ass_path, lines=lines, weights=weights, big=big_captions)
    ass_escaped = ass_path.resolve().as_posix().replace(":", "\\:")
    fonts = (Path(__file__).resolve().parent / "assets" / "fonts").as_posix().replace(":", "\\:")

    # Quiz graphics (quiz_cards.py): question cards, 3-2-1, answer reveal, wrong-guess stamps, score.
    overlays = []
    # The title goes up as a card from the very first frame (HOOK_CARD=0 turns it off).
    hook = (title or data.get("title") or "") if os.getenv("HOOK_CARD", "1") == "1" else ""
    if os.getenv("QUIZ_CARDS", "1") == "1" and (hook or any(sc.get("card") for sc in data.get("scenes", []))) and weights:
        starts, t = [], 0.0
        for w in weights:
            starts.append(t)
            t += w
        try:
            overlays = quiz_cards.plan([sc.get("card", "") for sc in data.get("scenes", [])], starts, list(weights), LANG, total,
                                       hook=hook, bonus=data.get("bonus") if LENGTH_SPLIT else None)
        except Exception as e:  # noqa: BLE001 - graphics are a bonus, never a reason to lose the video
            print(f"  quiz cards skipped ({e})")
    graphics = WORK / "graphics.mp4"

    def _graphics():
        gfx_in, chain = quiz_cards.overlay_filter(overlays, WORK / "cards") if overlays else ([], ["[vin]null[vgfx]"])
        sh(["ffmpeg", "-y", "-i", str(silent), *gfx_in, "-filter_complex",
            ";".join(["[0:v]null[vin]", *chain, f"[vgfx]ass='{ass_escaped}':fontsdir='{fonts}'[vout]"]),
            "-map", "[vout]", "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-r", str(FPS),
            "-pix_fmt", "yuv420p", str(graphics)])
    try:
        _graphics()
    except SystemExit:
        if not any(o[0].info.get("anim") for o in overlays):
            raise
        print("  animated cards failed in this FFmpeg - plain cards instead")
        for o in overlays:
            o[0].info.pop("anim", None)
        _graphics()
    if overlays:
        print(f"  quiz graphics: {len(overlays)} on-screen card(s)")

    OUT.mkdir(parents=True, exist_ok=True)
    if music and Path(music).exists():
        # Music bed: quiet, ducked under the voice (sidechain), faded in and out.
        fade_out = max(total - 2.5, 0)
        audio_args = [
            "-stream_loop", "-1", "-i", str(music),
            "-filter_complex",
            f"[1:a]volume={VOICE_VOLUME},asplit=2[v1][v2];"
            f"[2:a]volume={MUSIC_VOLUME},afade=t=in:d=1.5,afade=t=out:st={fade_out:.2f}:d=2.5[m];"
            f"[m][v1]sidechaincompress=threshold=0.03:ratio=4:attack=30:release=500[md];"
            f"[v2][md]amix=inputs=2:duration=first:normalize=0,loudnorm=I={LOUDNESS}:TP=-2:LRA=11[a]",
            "-map", "0:v", "-map", "[a]",
        ]
    else:
        audio_args = ["-af", f"loudnorm=I={LOUDNESS}:TP=-2:LRA=11"]
    sh([
        "ffmpeg", "-y", "-i", str(graphics), "-i", str(audio), *audio_args,
        "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
        "-shortest", "-movflags", "+faststart",
        "-metadata", f"title={title}", str(out_mp4),
    ])
    # Final check (fftools.py): a broken file never reaches the queue
    hard, soft, facts = fftools.qc(out_mp4, float(LOUDNESS))
    print(f"  quality check: {facts}" + (f" | notes: {'; '.join(soft)}" if soft else ""))
    if soft:
        data.setdefault("_notes", []).extend(soft)
    if hard:
        raise RuntimeError("quality check failed: " + "; ".join(hard))
    print(f"  rendered {out_mp4.name} ({out_mp4.stat().st_size/1_000_000:.1f} MB)")


SHORT_MIN, SHORT_MAX = float(os.getenv("SHORT_MIN_SEC", "48")), float(os.getenv("SHORT_MAX_SEC", "58"))


def make_short_cut(video, data, out_mp4):
    """YouTube/Instagram version: the full video minus the bonus question (data["bonus"] = [first, last] segment).
    Cut points come from the per-line voice lengths in data["weights"]. Returns out_mp4, or None (then every
    platform gets the full video)."""
    b = data.get("bonus")
    w = data.get("weights") or []
    if not (LENGTH_SPLIT and b and len(w) == len(data.get("scenes", [])) and sum(w) > 0):
        return None
    try:
        dur = audio_duration(video)
        k = dur / float(sum(w))  # the final file is as long as the voice track; weights are per-line voice lengths
        a, z = sum(w[:b[0]]) * k, sum(w[:b[1] + 1]) * k
        if not 5 < a < z < dur - 3:
            return None
        f = 0.12  # tiny audio fades so the cut doesn't click
        graph = (f"[0:v]trim=0:{a:.3f},setpts=PTS-STARTPTS[v0];[0:v]trim=start={z:.3f},setpts=PTS-STARTPTS[v1];"
                 f"[0:a]atrim=0:{a:.3f},asetpts=PTS-STARTPTS,afade=t=out:st={max(a - f, 0):.3f}:d={f}[a0];"
                 f"[0:a]atrim=start={z:.3f},asetpts=PTS-STARTPTS,afade=t=in:d={f}[a1];"
                 "[v0][a0][v1][a1]concat=n=2:v=1:a=1[v][a]")
        sh(["ffmpeg", "-y", "-i", str(video), "-filter_complex", graph, "-map", "[v]", "-map", "[a]",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-r", str(FPS), "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-movflags", "+faststart", str(out_mp4)])
        hard, _, facts = fftools.qc(out_mp4, float(LOUDNESS), SHORT_MIN, SHORT_MAX)
        if hard:
            print(f"  short cut not used ({'; '.join(hard)})")
            Path(out_mp4).unlink(missing_ok=True)
            return None
        print(f"  short cut for YouTube/Instagram: {facts.get('seconds')}s (TikTok keeps the full {dur:.0f}s)")
        return out_mp4
    except Exception as e:  # noqa: BLE001 - the full video still posts everywhere
        print(f"  short cut skipped ({e})")
        return None


def upload_to_youtube(video, meta):
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaFileUpload

    creds = Credentials(
        token=None,
        refresh_token=os.environ["YT_REFRESH_TOKEN"].strip(),
        token_uri=YT_TOKEN_URI,
        client_id=os.environ["YT_CLIENT_ID"].strip(),
        client_secret=os.environ["YT_CLIENT_SECRET"].strip(),
        scopes=[YT_SCOPE],
    )
    yt = build("youtube", "v3", credentials=creds, cache_discovery=False)
    body = {
        "snippet": {
            "title": meta["title"][:100],
            "description": meta.get("description", "")[:4900],
            "tags": meta.get("tags", [])[:15],
            "categoryId": "24",
            "defaultLanguage": LANG,
            "defaultAudioLanguage": LANG,
        },
        "status": {
            "privacyStatus": os.getenv("YT_PRIVACY", "public"),
            "selfDeclaredMadeForKids": False,
            "containsSyntheticMedia": True,  # the AI label Buffer used to set
        },
    }
    due = os.getenv("BUFFER_DUE_AT", "").strip()
    if due:  # scheduled ahead: upload private now, YouTube publishes it at the slot time
        body["status"].update(privacyStatus="private", publishAt=due)
    media = MediaFileUpload(str(video), mimetype="video/mp4", chunksize=8 * 1024 * 1024, resumable=True)
    req = yt.videos().insert(part="snippet,status", body=body, media_body=media)
    response = None
    while response is None:
        status, response = req.next_chunk()
        if status:
            print(f"  upload {int(status.progress()*100)}%")
    st = response.get("status", {})
    print(f"  YouTube: {response.get('snippet', {}).get('channelTitle')} | {st.get('privacyStatus')} | "
          f"publishes {st.get('publishAt') or 'now'} | {st.get('uploadStatus')}")
    # A login made for the other channel uploads there without any error (Dec 30, 2026).
    got = (response.get("snippet", {}).get("channelTitle") or "").strip()
    if got and got != YT_CHANNEL[LANG]:
        raise RuntimeError(f"WRONG CHANNEL: the {LANG} login uploaded to {got}, not {YT_CHANNEL[LANG]} - "
                           f"delete https://studio.youtube.com/video/{response['id']}/edit by hand")
    return response["id"]


def main():
    queued = take_from_queue() if POST_FROM_QUEUE else None
    engine = VIDEO_ENGINE
    if POST_FROM_QUEUE and not queued:
        # No slideshow fallback any more: a still-image video with a voice on top is exactly the
        # "mass-produced" look YouTube won't pay for. The slot waits for a real video instead.
        if os.getenv("ALLOW_STILLS", "0") != "1":
            print("Queue empty for this slot - no animated video ready, nothing posted (ALLOW_STILLS=1 overrides)")
            sys.exit(3)
        engine = "stills"
    if not queued and local.available():
        try:  # ComfyUI may still hold Wan from the last video - free the GPU for the local writer
            requests.post("http://127.0.0.1:8188/free", json={"unload_models": True, "free_memory": True}, timeout=20)
        except Exception:  # noqa: BLE001
            pass
    daily_items = [queued] if queued else generate_daily_scripts()
    local.unload_all()  # free the GPU before VoiceStudio / ComfyUI
    story_voice = random.choice(SAFE_VOICES) if MODE == "story" else None
    used_vid_ids = set()
    used_img_ids = set()
    failures = []
    posted_topics = []

    for idx, (topic, data) in enumerate(daily_items, 1):
        print(f"===== VIDEO {idx}/{len(daily_items)} =====")
        print(f"topic: {topic}")
        print(f"title: {data['title']}")
        print(f"script: {len(data['narration'].split())} words, {len(data['scenes'])} scenes")

        if data.get("_video"):
            video = Path(data["_video"])
        else:
            try:
                if WORK.exists():
                    shutil.rmtree(WORK)
                WORK.mkdir(parents=True)

                print("[1/4] voiceover")
                audio = WORK / "voice.wav"
                duo_w = duo_voiceover(data, audio)
                if duo_w:
                    data["weights"], used_voice = duo_w, f"duo ({voice_engine.LAST['engine']})"
                elif DUO and os.getenv("ALLOW_PIPER", "0") != "1":
                    # A stock robot voice is the "AI farm" sound; better a late video than that one.
                    raise SystemExit("the two hosts' voices could not be made - video held (ALLOW_PIPER=1 overrides)")
                else:
                    used_voice = generate_voiceover(data["narration"], audio, voice_id=story_voice)
                print(f"  audio {audio_duration(audio):.1f}s | voice: {used_voice}")
                data["_voice"] = used_voice
                if audio_duration(audio) < fftools.TIKTOK_MIN_SEC:
                    # stop now, not after ~25 min of Wan shots that the 60 s check would throw away (2026-12-11)
                    raise SystemExit(f"voice track is {audio_duration(audio):.1f}s even at the slowest natural tempo - "
                                     f"script too short for a {fftools.TIKTOK_MIN_SEC:.1f}s+ video")

                print("[2/4] scenes")
                music = None
                media = fetch_media(data["scenes"], topic, WORK / "media", used_vid_ids, used_img_ids,
                                    local_ai=engine == "wan" and comfy_wan.available())
                if engine == "wan":
                    durs = scene_durations(len(media), audio_duration(audio) + 0.6, data.get("weights"))
                    media = comfy_wan.animate_scenes(media, cast_scenes(data), durs, WORK / "wan", random.randint(1, 999999),
                                                      style=STYLE, host=host_text(data), host_ref=host_ref(data))
                    for k, (kind, pth) in enumerate(media):   # a local keyframe kept as a still: reel size, like the rest
                        if kind == "image" and Path(pth).name.startswith("key_"):
                            still = WORK / "media" / f"scene_{k:02d}_local.jpg"
                            Image.open(pth).convert("RGB").save(still, quality=92)
                            normalize_for_reel(still)
                            media[k] = ("image", still)
                    left = [k for k, (kind, pth) in enumerate(media) if Path(pth).name.startswith("placeholder_")]
                    if left:   # the local AI couldn't draw these either: the old stock search, never a blank frame
                        print(f"  {len(left)} shot(s) the local AI couldn't draw - stock search for those")
                        sc = data["scenes"]
                        redo = fetch_media([sc[k] for k in left], topic, WORK / "media_retry", used_vid_ids, used_img_ids)
                        for k, m in zip(left, redo):
                            media[k] = m
                    if comfy_wan.music_ready():
                        music = WORK / "music.mp3"
                        if not comfy_wan.compose_music(data.get("music", ""), audio_duration(audio), music, random.randint(1, 999999)):
                            music = None

                print("[3/4] render")
                video = OUT / f"reel_{time.strftime('%Y%m%d')}_{idx:02d}.mp4"
                render_video(media, audio, data["narration"], video, data["title"], data.get("weights"), music=music,
                             lines=[ln for _, ln in data.get("lines") or []] or None,
                             big_captions=data.get("format") == "story", data=data)
                short = make_short_cut(video, data, video.with_name(video.stem + "_short.mp4"))
                if short:
                    data["_video_short"] = str(short)
            except (Exception, SystemExit) as e:
                print(f"Render failed: {e}")
                failures.append(f"video {idx}: render failed")
                continue

        if RENDER_ONLY and QUEUE_DIR:
            print("[4/4] render-ahead - saving to the queue")
            add_to_queue(video, topic, {k: v for k, v in data.items() if not k.startswith("_")},
                         short=data.get("_video_short"))
            if RESERVE:
                notify.send(f"{LANG.upper()} {STYLE}: reserve video ready - "
                            f"{(data.get('virality') or {}).get('score', '?')}/100", data.get("title", ""), tags="package")
            else:
                notify.video_ready(LANG, STYLE, os.getenv("SLOT_LABEL", ""), data)
            continue

        if DRY_RUN:
            print(f"[4/4] DRY_RUN - not uploaded. Video: {video}")
            if data.get("_video"):
                finish_queued(data, posted=False)
            continue

        print("[4/4] upload")
        if data.get("fallback") and not ALLOW_FALLBACK_UPLOAD:
            print("  Fallback script - NOT uploaded (set ALLOW_FALLBACK_UPLOAD=1 to override)")
            failures.append(f"video {idx}: LLM failed, fallback content not uploaded")
            continue
        # Length by platform: YouTube and Instagram get the short cut (no bonus question) when there is one.
        short_mp4 = None
        if data.get("_video_short") and Path(data["_video_short"]).exists():
            short_mp4 = Path(tempfile.mkdtemp()) / (Path(video).stem + "_short.mp4")
            shutil.copyfile(data["_video_short"], short_mp4)
            print(f"  YouTube/Instagram get the {audio_duration(short_mp4):.0f}s cut, TikTok the full {audio_duration(video):.0f}s")
        if os.getenv("YT_DIRECT", "1") == "1":  # Buffer's free plan stopped publishing Shorts (Dec 28, 2026)
            os.environ.pop("BUFFER_YOUTUBE_ID", None)
        yt_via_buffer = bool(os.environ.get("BUFFER_YOUTUBE_ID", "").strip())
        if yt_via_buffer:
            print("  YouTube goes through Buffer (BUFFER_YOUTUBE_ID is set)")
        else:
            try:
                vid = upload_to_youtube(short_mp4 or video, data)
                print(f"done -> https://youtu.be/{vid}")
                posted_topics.append(topic)
                data["_link"] = f"https://youtu.be/{vid}"
            except Exception as e:
                print(f"Upload failed: {e}")
                print("Video saved in output/")
                failures.append(f"video {idx}: upload failed ({e})")
                notify.send(f"{LANG.upper()} YouTube Short did NOT upload", f"{data['title']}\n{str(e)[:300]}",
                            priority="high", tags="rotating_light")

        # Instagram Reels + TikTok. Problems here never fail the run, so they
        # can't cause the same topic to be re-posted on YouTube; they show up
        # as yellow warnings on the Actions run instead.
        print("[+] cross-post through Buffer")
        desc = re.sub(r"#shorts\b", "", data.get("description", ""), flags=re.I).strip()
        results = crosspost(str(video), data["title"], desc, hashtags=data.get("tags", []),
                            short_path=str(short_mp4) if short_mp4 else None)
        if any(s in ("submitted", "published") for s in results.values()) and topic not in posted_topics:
            posted_topics.append(topic)
        if yt_via_buffer and results.get("youtube") not in ("submitted", "published"):
            failures.append(f"video {idx}: YouTube via Buffer failed ({results.get('youtube') or results.get('error')})")
        for platform, status in results.items():
            if status not in ("submitted", "published"):
                print(f"::warning::{platform} cross-post problem for video {idx}: {status}")
        if topic in posted_topics:
            data["_topic"] = topic
            v = (data.get("virality") or {}).get("score")
            print(f"  virality score: {v if v is not None else '?'}/100")
            notify.log_row(LANG, STYLE, "posted", data, data.get("_link", ""))
            notify.video_posted(LANG, STYLE, data, data.get("_link", ""))
        if data.get("_video"):
            finish_queued(data, posted=topic in posted_topics)
        print()

    # Record every topic that went out anywhere, so it is never posted twice.
    if posted_topics:
        record_topics(posted_topics)

    if queued and not posted_topics:
        # The queued video went out nowhere and is back in the queue: exit 4 tells tools/catch_up.sh
        # to free the slot in pc_slots.txt so a later sweep tries again.
        print("\nNothing was posted - the video is back in the queue")
        sys.exit(4)

    if failures:
        print("\nFAILURES:")
        for f in failures:
            print(f" - {f}")
        sys.exit(1)


if __name__ == "__main__":
    main()
