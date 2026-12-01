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
                    "response_format": {"type": "json_object"},
                    "messages": [
                        {"role": "system", "content": SCRIPT_PROMPT},
                        {"role": "user", "content": f"Topic: {topic}"},
                    ],
                },
                timeout=90,
            )
            print(f"  {model} → HTTP {r.status_code}")
            if r.status_code == 200:
                data = json.loads(r.json()["choices"][0]["message"]["content"])
                if data.get("narration") and data.get("scenes"):
                    return data
        except Exception as e:
            print(f"  {model} error: {e}")
    return None


def script_local(topic):
    rng = random.Random(topic)
    openers = [
        "There is a story about this that almost nobody talks about.",
        "This is one of those things that sounds invented. It isn't.",
        "For years the official explanation was simple, and wrong.",
        "Somewhere in the record there is a detail that never added up.",
    ]
    middles = [
        "Witnesses described the same impossible thing, independently, without ever meeting.",
        "The evidence was gathered, catalogued, and then quietly sealed away.",
        "Every expert who looked at it walked away with a different answer.",
        "The timeline has a gap in it, and nobody has ever filled it in.",
        "Documents that should have been public were suddenly classified.",
        "The people closest to the event stopped talking about it overnight.",
    ]
    closers = [
        "Which leaves only one question worth asking.",
        "And that is where the story stops being history, and becomes something else.",
        "The file is still open. It has simply stopped moving.",
        "Whatever happened there was never explained. Only archived.",
    ]
    narration = (
        f"{topic.capitalize()}. {rng.choice(openers)} "
        f"{rng.choice(middles)} {rng.choice(middles)} "
        f"{rng.choice(middles)} {rng.choice(closers)} "
        "The more you dig, the less the official story holds together. "
        "Follow for the parts of history that never made it into the textbook."
    )
    style = [
        "fog at night", "abandoned interior, dust in light",
        "cold landscape at dusk", "candlelit room, deep shadow",
        "empty road in rain", "old photograph grain, dim light",
        "misty forest at dawn", "dimly lit archive room",
        "stormy coastline", "flickering street lamp at night",
        "deserted hallway"
    ]
    return {
        "title": topic[:90].capitalize(),
        "narration": narration,
        "description": f"The strange story behind {topic}. Keep the lights on. #shorts",
        "tags": ["mystery", "unexplained", "conspiracy", "history", "shorts"],
        "scenes": [{"prompt": f"{topic}, {style[i % len(style)]}, cinematic, moody"} for i in range(11)],
    }


def ensure_voice(voice_id: str):
    VOICES.mkdir(exist_ok=True)
    onnx = VOICES / f"{voice_id}.onnx"
    cfg = VOICES / f"{voice_id}.onnx.json"

    if onnx.exists() and cfg.exists() and onnx.stat().st_size > 1000:
        return onnx

    parts = voice_id.split("-")
    lang_region = parts[0]
    name = parts[1]
    quality = parts[2]
    lang = lang_region.split("_")[0]

    base = f"https://huggingface.co/rhasspy/piper-voices/resolve/v1.0.0/{lang}/{lang_region}/{name}/{quality}/{voice_id}"

    print(f"  Downloading voice: {voice_id} ...")
    for dest, ext in ((onnx, ".onnx"), (cfg, ".onnx.json")):
        try:
            r = requests.get(base + ext, timeout=300)
            if r.status_code == 200:
                dest.write_bytes(r.content)
                print(f"    {dest.name} ({len(r.content)//1024} KB)")
            else:
                print(f"    Failed {ext}: HTTP {r.status_code}")
                return None
        except Exception as e:
            print(f"    Download error: {e}")
            return None
    return onnx if onnx.exists() else None


def generate_voiceover(text, out_wav):
    voice_id = random.choice(SAFE_VOICES)
    print(f"  Using voice: {voice_id}")
    onnx = ensure_voice(voice_id)

    if onnx:
        try:
            p = subprocess.run(
                ["piper", "--model", str(onnx), "--output_file", str(out_wav)],
                input=text, capture_output=True, text=True
            )
            if p.returncode == 0 and out_wav.exists() and out_wav.stat().st_size > 10000:
                print("  voiceover via piper")
                return voice_id
            print(f"  piper failed: {p.stderr[-400:]}")
        except FileNotFoundError:
            print("  piper binary not found")

    # Fallback
    p = subprocess.run(
        ["espeak-ng", "-v", "en-us", "-s", "150", "-w", str(out_wav), text],
        capture_output=True, text=True
    )
    if p.returncode != 0 or not out_wav.exists():
        raise SystemExit("All TTS methods failed")
    print("  voiceover via espeak-ng")
    return "espeak-ng"


def audio_duration(path):
    p = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", str(path)],
        capture_output=True, text=True, check=True
    )
    return float(p.stdout.strip())


def create_fallback_image(text, index):
    img = Image.new("RGB", (WIDTH, HEIGHT))
    draw = ImageDraw.Draw(img)

    for y in range(HEIGHT):
        r = int(15 + (y / HEIGHT) * 35)
        g = int(15 + (y / HEIGHT) * 25)
        b = int(35 + (y / HEIGHT) * 55)
        draw.line([(0, y), (WIDTH, y)], fill=(r, g, b))

    try:
        font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 58)
    except Exception:
        font = ImageFont.load_default()

    words = text.split()
    lines, current = [], ""
    for word in words:
        test = f"{current} {word}".strip()
        if draw.textlength(test, font=font) < WIDTH - 120:
            current = test
        else:
            if current:
                lines.append(current)
            current = word
    if current:
        lines.append(current)
    lines = lines[:7]

    total_h = len(lines) * 72
    y = (HEIGHT - total_h) // 2

    for line in lines:
        bbox = draw.textbbox((0, 0), line, font=font)
        w = bbox[2] - bbox[0]
        x = (WIDTH - w) // 2
        draw.text((x + 3, y + 3), line, font=font, fill=(0, 0, 0))
        draw.text((x, y), line, font=font, fill=(235, 235, 240))
        y += 72

    return img


def fetch_images(prompts, out_dir):
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    seed = int(time.time()) % 100000
    pollinations_key = os.environ.get("POLLINATIONS_API_KEY", "").strip()
    pixabay_key = os.environ.get("PIXABAY_API_KEY", "").strip()

    for i, prompt in enumerate(prompts):
        dest = out_dir / f"scene_{i:02d}.jpg"
        success = False

        # 1. Pollinations (authenticated endpoint if key is set)
        if pollinations_key:
            styled = f"{prompt}, cinematic lighting, shallow depth of field, highly detailed"
            url = (
                "https://gen.pollinations.ai/image/"
                + urllib.parse.quote(styled)
                + f"?width={WIDTH}&height={HEIGHT}&nologo=true&model=flux&seed={seed+i}"
            )
            headers = {"Authorization": f"Bearer {pollinations_key}"}
            for attempt in range(2):
                try:
                    r = requests.get(url, headers=headers, timeout=60)
                    if r.status_code == 200 and len(r.content) > 20000:
                        dest.write_bytes(r.content)
                        print(f"  scene {i+1} → Pollinations")
                        success = True
                        break
                    print(f"  scene {i+1} Pollinations {attempt+1}: HTTP {r.status_code}")
                except Exception as e:
                    print(f"  scene {i+1} Pollinations error: {e}")
                time.sleep(1.5)

        # 2. Pixabay (free keyword-matched stock photos if key is set)
        if not success and pixabay_key:
            try:
                query = " ".join(prompt.split(",")[0].split()[:4])
                r = requests.get(
                    "https://pixabay.com/api/",
                    params={
                        "key": pixabay_key,
                        "q": query,
                        "image_type": "photo",
                        "orientation": "vertical",
                        "safesearch": "true",
                        "per_page": 10,
                    },
                    timeout=25,
                )
                if r.status_code == 200:
                    hits = r.json().get("hits", [])
                    if hits:
                        hit = hits[i % len(hits)]
                        img_url = hit.get("largeImageURL") or hit.get("webformatURL")
                        img_r = requests.get(img_url, timeout=25)
                        if img_r.status_code == 200 and len(img_r.content) > 10000:
                            dest.write_bytes(img_r.content)
                            print(f"  scene {i+1} → Pixabay")
                            success = True
                else:
                    print(f"  scene {i+1} Pixabay: HTTP {r.status_code}")
            except Exception as e:
                print(f"  scene {i+1} Pixabay error: {e}")

        # 3. Lorem Picsum
        if not success:
            try:
                r = requests.get(f"https://picsum.photos/seed/{seed+i}/{WIDTH}/{HEIGHT}", timeout=25)
                if r.status_code == 200 and len(r.content) > 8000:
                    dest.write_bytes(r.content)
                    print(f"  scene {i+1} → Picsum")
                    success = True
            except Exception as e:
                print(f"  scene {i+1} Picsum failed: {e}")

        # 4. Generated fallback
        if not success:
            try:
                short = prompt.split(",")[0][:55]
                img = create_fallback_image(short, i)
                img.save(dest, quality=92)
                print(f"  scene {i+1} → Generated fallback")
                success = True
            except Exception as e:
                print(f"  scene {i+1} fallback failed: {e}")

        if not success:
            raise SystemExit("All image sources failed")
        paths.append(dest)

    return paths


def render_video(images, audio, out_mp4, title):
    total = audio_duration(audio) + 0.8
    per = total / len(images)
    frames = max(int(per * FPS), 2)
    clips = []

    for i, img in enumerate(images):
        clip = WORK / f"clip_{i:02d}.mp4"
        z = ("min(zoom+0.0005,1.18)" if i % 2 == 0
             else "if(lte(zoom,1.0),1.18,max(1.001,zoom-0.0005))")
        vf = (
            f"scale={WIDTH*2}:{HEIGHT*2}:force_original_aspect_ratio=increase,"
            f"crop={WIDTH*2}:{HEIGHT*2},"
            f"zoompan=z='{z}':d={frames}:x='iw/2-(iw/zoom/2)':"
            f"y='ih/2-(ih/zoom/2)':s={WIDTH}x{HEIGHT}:fps={FPS},format=yuv420p"
        )
        sh(["ffmpeg", "-y", "-loop", "1", "-i", str(img), "-t", f"{per:.3f}",
            "-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", "21",
            "-r", str(FPS), "-an", str(clip)])
        clips.append(clip)

    listing = WORK / "concat.txt"
    listing.write_text("".join(f"file '{c.resolve().as_posix()}'\n" for c in clips))
    silent = WORK / "silent.mp4"
    sh(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(listing), "-c", "copy", str(silent)])

    OUT.mkdir(parents=True, exist_ok=True)
    sh(["ffmpeg", "-y", "-i", str(silent), "-i", str(audio),
        "-af", "loudnorm=I=-16:TP=-1.5:LRA=11",
        "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
        "-shortest", "-movflags", "+faststart",
        "-metadata", f"title={title}", str(out_mp4)])
    print(f"  rendered {out_mp4.name} ({out_mp4.stat().st_size/1_000_000:.1f} MB)")


def upload_to_youtube(video, meta):
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaFileUpload

    creds = Credentials(
        token=None,
        refresh_token=os.environ["YT_REFRESH_TOKEN"],
        token_uri="https://oauth2.googleapis.com/token",
        client_id=os.environ["YT_CLIENT_ID"],
        client_secret=os.environ["YT_CLIENT_SECRET"],
        scopes=["https://www.googleapis.com/auth/youtube.upload"],
    )
    yt = build("youtube", "v3", credentials=creds, cache_discovery=False)
    body = {
        "snippet": {
            "title": meta["title"][:100],
            "description": meta.get("description", "")[:4900],
            "tags": meta.get("tags", [])[:15],
            "categoryId": "24",
        },
        "status": {
            "privacyStatus": os.getenv("YT_PRIVACY", "public"),
            "selfDeclaredMadeForKids": False,
        },
    }
    media = MediaFileUpload(str(video), mimetype="video/mp4", chunksize=8*1024*1024, resumable=True)
    req = yt.videos().insert(part="snippet,status", body=body, media_body=media)
    response = None
    while response is None:
        status, response = req.next_chunk()
        if status:
            print(f"  upload {int(status.progress()*100)}%")
    return response["id"]


def main():
    topics = pick_topics(4)
    print(f"Generating {len(topics)} videos today\n")

    for idx, topic in enumerate(topics, 1):
        print(f"===== VIDEO {idx}/4 =====")
        print(f"topic: {topic}")

        if WORK.exists():
            shutil.rmtree(WORK)
        WORK.mkdir(parents=True)

        print("[1/5] script")
        data = script_from_groq(topic) or script_local(topic)
        print(f"  title: {data['title']}")

        print("[2/5] voiceover")
        audio = WORK / "voice.wav"
        used_voice = generate_voiceover(data["narration"], audio)
        print(f"  audio {audio_duration(audio):.1f}s | voice: {used_voice}")

        print("[3/5] scenes")
        images = fetch_images([s["prompt"] for s in data["scenes"]], WORK / "img")

        print("[4/5] render")
        video = OUT / f"reel_{time.strftime('%Y%m%d')}_{idx:02d}.mp4"
        render_video(images, audio, video, data["title"])

        print("[5/5] upload")
        try:
            vid = upload_to_youtube(video, data)
            print(f"done → https://youtu.be/{vid}")
        except Exception as e:
            print(f"Upload failed: {e}")
            print("Video saved in output/")
        print()


if __name__ == "__main__":
    main()
