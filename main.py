# ---------------------------------------------------------------------------
# Daily Reel Automator — 100% free stack (Self-Correcting)
# ---------------------------------------------------------------------------
import json
import os
import random
import re
import shutil
import subprocess
import sys
import time
import urllib.parse
from pathlib import Path

import requests

VIDEO_SECONDS = int(os.getenv("VIDEO_SECONDS", "45"))
WIDTH, HEIGHT = 1080, 1920
FPS = 30
VOICE = os.getenv("EDGE_VOICE", "en-US-AriaNeural")

WORK = Path("work")
OUT = Path("output")

def sh(cmd: list[str]) -> None:
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode != 0:
        print(f"$ {' '.join(cmd)}", file=sys.stderr)
        print(p.stdout[-3000:], file=sys.stderr)
        print(p.stderr[-3000:], file=sys.stderr)
        raise SystemExit(f"command failed: {cmd[0]}")

def pick_topic() -> str:
    topics_file = Path("topics.txt")
    if topics_file.exists():
        lines = [l.strip() for l in topics_file.read_text(encoding="utf-8").splitlines()
                 if l.strip() and not l.startswith("#")]
        if lines:
            day = time.gmtime().tm_yday
            return lines[day % len(lines)]
    return "the eerie mystery of the Dyatlov Pass incident"

SCRIPT_PROMPT = """You write scripts for 45-second vertical short-form videos.
Return ONLY valid JSON, no markdown fences, with this exact shape:
{
  "title": "under 90 characters, punchy, no clickbait lies",
  "hook": "one sentence, first 3 seconds, makes people stop scrolling",
  "narration": "the full spoken voiceover, 110-125 words, conversational, no stage directions, no emojis",
  "scenes": [
    {"prompt": "visual description for an image generator, cinematic, no text in image"},
    {"prompt": "..."}
  ],
  "description": "2-3 sentence YouTube description",
  "tags": ["tag1", "tag2", "tag3", "tag4", "tag5"]
}
Give exactly 6 scenes, each matching a beat of the narration.
"""

def generate_script(topic: str) -> dict:
    key = os.environ.get("GROQ_API_KEY")
    if not key:
        raise SystemExit("GROQ_API_KEY is not set")
    
    # Try endpoints and model combinations to ensure success
    urls = [
        "https://api.groq.com/openai/v1/chat/completions",
        "https://api.groq.com/v1/chat/completions"
    ]
    models = ["llama-3.3-70b-versatile", "llama3-70b-8192", "llama3-8b-8192"]
    
    last_err = None
    for url in urls:
        for model in models:
            try:
                resp = requests.post(
                    url,
                    headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                    json={
                        "model": model,
                        "temperature": 0.85,
                        "response_format": {"type": "json_object"},
                        "messages": [
                            {"role": "system", "content": SCRIPT_PROMPT},
                            {"role": "user", "content": f"Topic: {topic}"},
                        ],
                    },
                    timeout=60,
                )
                if resp.status_code == 200:
                    data = json.loads(resp.json()["choices"][0]["message"]["content"])
                    print(f"  script ok using {model} at {url}")
                    return data
                else:
                    last_err = f"{resp.status_code}: {resp.text}"
            except Exception as e:
                last_err = str(e)
                
    raise SystemExit(f"Groq API call failed after trying all options. Last error: {last_err}")

def generate_voiceover(text: str, out_mp3: Path) -> None:
    sh([
        sys.executable, "-m", "edge_tts",
        "--voice", VOICE,
        "--rate", "+8%",
        "--text", text,
        "--write-media", str(out_mp3),
    ])

def audio_duration(path: Path) -> float:
    p = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", str(path)],
        capture_output=True, text=True, check=True,
    )
    return float(p.stdout.strip())

def fetch_images(prompts: list[str], out_dir: Path) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    seed = int(time.time()) % 100000
    for i, prompt in enumerate(prompts):
        styled = f"{prompt}, cinematic lighting, shallow depth of field, highly detailed, vertical composition"
        url = f"https://image.pollinations.ai/prompt/{urllib.parse.quote(styled)}?width={WIDTH}&height={HEIGHT}&nologo=true&model=flux&seed={seed + i}"
        dest = out_dir / f"scene_{i:02d}.jpg"
        for attempt in range(3):
            try:
                r = requests.get(url, timeout=180)
                if r.status_code == 200 and len(r.content) > 20000:
                    dest.write_bytes(r.content)
                    print(f"  scene {i+1} ok")
                    break
            except Exception:
                pass
            time.sleep(5)
        if dest.exists():
            paths.append(dest)
        elif paths:
            paths.append(paths[-1])
    return paths

def render_video(images: list[Path], audio: Path, out_mp4: Path, title: str) -> None:
    total = audio_duration(audio) + 0.6
    per = total / len(images)
    frames = max(int(per * FPS), 2)
    clips = []
    for i, img in enumerate(images):
        clip = WORK / f"clip_{i:02d}.mp4"
        z = "min(zoom+0.0009,1.20)" if i % 2 == 0 else "if(lte(zoom,1.0),1.20,max(1.001,zoom-0.0009))"
        vf = f"scale={WIDTH*2}:{HEIGHT*2}:force_original_aspect_ratio=increase,crop={WIDTH*2}:{HEIGHT*2},zoompan=z='{z}':d={frames}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={WIDTH}x{HEIGHT}:fps={FPS},format=yuv420p"
        sh(["ffmpeg", "-y", "-loop", "1", "-i", str(img), "-t", f"{per:.3f}", "-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-r", str(FPS), "-an", str(clip)])
        clips.append(clip)
    listing = WORK / "concat.txt"
    listing.write_text("".join(f"file '{c.resolve().as_posix()}'\n" for c in clips))
    silent = WORK / "silent.mp4"
    sh(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(listing), "-c", "copy", str(silent)])
    OUT.mkdir(parents=True, exist_ok=True)
    sh(["ffmpeg", "-y", "-i", str(silent), "-i", str(audio), "-af", "loudnorm=I=-16:TP=-1.5:LRA=11", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-shortest", "-movflags", "+faststart", "-metadata", f"title={title}", str(out_mp4)])

def upload_to_youtube(video: Path, meta: dict) -> str:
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
            "description": meta["description"][:4900],
            "tags": meta["tags"][:15],
            "categoryId": "27",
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
    return response["id"]

def main() -> None:
    if WORK.exists(): shutil.rmtree(WORK)
    WORK.mkdir(parents=True)
    topic = pick_topic()
    print(f"topic: {topic}")

    print("[1/5] writing script")
    data = generate_script(topic)

    print("[2/5] generating voiceover")
    audio = WORK / "voice.mp3"
    generate_voiceover(data["narration"], audio)

    print("[3/5] generating scenes")
    images = fetch_images([s["prompt"] for s in data["scenes"]], WORK / "img")

    print("[4/5] rendering video")
    OUT.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d")
    video = OUT / f"reel_{stamp}.mp4"
    render_video(images, audio, video, data["title"])

    print("[5/5] uploading to YouTube")
    vid = upload_to_youtube(video, data)
    print(f"done -> https://youtu.be/{vid}")

if __name__ == "__main__":
    main()
