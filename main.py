# ---------------------------------------------------------------------------
# Daily Reel Automator — 4 videos/day • 30–60s Shorts
# 100% Free & Hands-Off: Pixabay Video B-roll + Auto Captions + Piper TTS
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
from PIL import Image, ImageDraw, ImageFont, ImageOps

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


def pick_topics(n=4):
    f = Path("topics.txt")
    if f.exists():
        lines = [l.strip() for l in f.read_text(encoding="utf-8").splitlines()
                 if l.strip() and not l.startswith("#")]
        if lines:
            start = time.gmtime().tm_yday % len(lines)
            return [lines[(start + i) % len(lines)] for i in range(n)]
    return [f"Mystery topic {i+1}" for i in range(n)]


def extract_keywords(text, max_words=3):
    words = re.findall(r"[a-zA-Z]{3,}", text.lower())
    filtered = [w for w in words if w not in STOP_WORDS]
    return filtered[:max_words]


def normalize_for_reel(path: Path):
    """Resize and center-crop any downloaded image to exact 1080x1920 (9:16)."""
    with Image.open(path) as img:
        img = img.convert("RGB")
        fitted = ImageOps.fit(img, (WIDTH, HEIGHT), method=Image.Resampling.LANCZOS)
        fitted.save(path, format="JPEG", quality=92)


SCRIPT_PROMPT = """You write scripts for 45-second vertical YouTube Shorts.
Return ONLY valid JSON, no markdown fences:
{
  "title": "under 90 characters",
  "narration": "spoken voiceover, 105-130 words (40 to 55 seconds when spoken), gripping hook, conversational, no emojis",
  "scenes": [
    {
      "prompt": "detailed cinematic vertical visual description matching that part of the story, no text in image",
      "search": "1 to 2 simple concrete nouns for stock video search (e.g. clock, galaxy, forest, brain, ocean)"
    }
  ],
  "description": "2-3 sentences with #shorts",
  "tags": ["tag1","tag2","tag3","tag4","tag5"]
}
Give exactly 9 scenes.
"""


def script_from_groq(topic):
    key = os.environ.get("GROQ_API_KEY", "").strip()
    if not key:
        print("  no GROQ_API_KEY — using local template")
        return None

    models = [
        "llama-3.3-70b-versatile",
        "llama-3.1-8b-instant",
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
            else:
                print(f"    detail: {r.text[:160]}")
        except Exception as e:
            print(f"  {model} error: {e}")
    return None


def script_local(topic):
    rng = random.Random(topic)
    openers = [
        "There is a strange truth about this that almost nobody talks about.",
        "This sounds like something someone made up, until you look at the facts.",
        "For years, the official explanation seemed simple, and completely wrong.",
        "Somewhere in the record, there is a detail that has never added up.",
    ]
    middles = [
        "People who studied it closely noticed the exact same pattern, independently, without ever comparing notes.",
        "At first, experts assumed it was just a coincidence, a glitch in how we measure or remember things.",
        "Every time researchers tried to close the case, a new layer of evidence forced them to start over.",
        "The deeper you look into the timeline, the harder it becomes to ignore what is hiding in plain sight.",
        "Most people scroll right past this without realizing how much it changes the way we see the world.",
        "Even with modern tools and decades of data, the simplest explanation still falls apart under pressure.",
    ]
    closers = [
        "Which leaves only one question worth asking at the end of the day.",
        "And that is the exact moment an ordinary topic turns into a genuine mystery.",
        "The file is still open, and nobody has managed to write the final chapter.",
        "Whatever is really going on here, we have barely scratched the surface.",
    ]
    chosen_middles = rng.sample(middles, 4)
    narration = (
        f"{topic.capitalize()}. {rng.choice(openers)} "
        f"{' '.join(chosen_middles)} {rng.choice(closers)} "
        "Follow for more strange stories and hidden details that never made it into the textbook."
    )
    kws = extract_keywords(topic, max_words=2)
    base_search = " ".join(kws) if kws else "night sky"
    return {
        "title": topic[:90].capitalize(),
        "narration": narration,
        "description": f"The strange story behind {topic}. #shorts",
        "tags": ["mystery", "facts", "unexplained", "science", "shorts"],
        "scenes": [
            {"prompt": f"{topic}, cinematic dark atmosphere", "search": base_search}
            for _ in range(9)
        ],
    }


def ensure_voice(voice_id: str):
    VOICES.mkdir(exist_ok=True)
    onnx = VOICES / f"{voice_id}.onnx"
    cfg = VOICES / f"{voice_id}.onnx.json"

    if onnx.exists() and cfg.exists() and onnx.stat().st_size > 1000:
        return onnx

    parts = voice_id.split("-")
    lang_region, name, quality = parts[0], parts[1], parts[2]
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


def create_fallback_image(text):
    img = Image.new("RGB", (WIDTH, HEIGHT))
    draw = ImageDraw.Draw(img)
    for y in range(HEIGHT):
        r = int(15 + (y / HEIGHT) * 35)
        g = int(15 + (y / HEIGHT) * 25)
        b = int(35 + (y / HEIGHT) * 55)
        draw.line([(0, y), (WIDTH, y)], fill=(r, g, b))
    return img


def search_pixabay_video(pixabay_key, query, used_ids):
    r = requests.get(
        "https://pixabay.com/api/videos/",
        headers=HEADERS,
        params={
            "key": pixabay_key,
            "q": query,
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

    # Prefer unused clips; prefer medium/small HD streams so downloads stay fast
    for h in hits:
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
    r = requests.get(
        "https://pixabay.com/api/",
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


def fetch_media(scenes, topic, out_dir):
    """Returns a list of (kind, Path) tuples where kind is 'video' or 'image'."""
    out_dir.mkdir(parents=True, exist_ok=True)
    media = []
    pixabay_key = os.environ.get("PIXABAY_API_KEY", "").strip()
    used_vid_ids = set()
    used_img_ids = set()
    topic_kws = extract_keywords(topic, max_words=2)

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

        # 1. Try Pixabay Video (real moving B-roll)
        if pixabay_key:
            for q in unique_queries:
                try:
                    vid_url = search_pixabay_video(pixabay_key, q, used_vid_ids)
                    if vid_url:
                        dest = out_dir / f"scene_{i:02d}.mp4"
                        vr = requests.get(vid_url, headers=HEADERS, timeout=45)
                        if vr.status_code == 200 and len(vr.content) > 50000:
                            dest.write_bytes(vr.content)
                            print(f"  scene {i+1} → Pixabay Video ({q})")
                            found = ("video", dest)
                            break
                except Exception as e:
                    print(f"  scene {i+1} Pixabay Video error ({q}): {e}")
                time.sleep(0.3)

        # 2. Fallback to Pixabay Vertical Photo
        if not found and pixabay_key:
            for q in unique_queries:
                try:
                    img_url = search_pixabay_photo(pixabay_key, q, used_img_ids)
                    if img_url:
                        dest = out_dir / f"scene_{i:02d}.jpg"
                        ir = requests.get(img_url, headers=HEADERS, timeout=25)
                        if ir.status_code == 200 and len(ir.content) > 10000:
                            dest.write_bytes(ir.content)
                            normalize_for_reel(dest)
                            print(f"  scene {i+1} → Pixabay Photo ({q})")
                            found = ("image", dest)
                            break
                except Exception as e:
                    print(f"  scene {i+1} Pixabay Photo error ({q}): {e}")

        # 3. Last-resort dark gradient
        if not found:
            dest = out_dir / f"scene_{i:02d}.jpg"
            create_fallback_image(prompt).save(dest, quality=92)
            print(f"  scene {i+1} → Gradient fallback")
            found = ("image", dest)

        media.append(found)

    return media


def fmt_ass_time(sec: float) -> str:
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = sec % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def build_captions_ass(narration: str, total_dur: float, out_ass: Path):
    """Creates bold, centered Reel-style captions synced proportionally to audio."""
    words = narration.split()
    chunks = [" ".join(words[i:i + 4]) for i in range(0, len(words), 4)]
    if not chunks:
        chunks = [""]

    total_chars = sum(max(len(c), 1) for c in chunks)
    header = (
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        f"PlayResX: {WIDTH}\n"
        f"PlayResY: {HEIGHT}\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding\n"
        "Style: Default,DejaVu Sans,64,&H00FFFFFF,&H0000FFFF,&H00000000,&H80000000,"
        "-1,0,0,0,100,100,0,0,1,5,2,2,80,80,260,1\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    lines = [header]
    t = 0.0
    for c in chunks:
        dur = total_dur * (max(len(c), 1) / total_chars)
        start = fmt_ass_time(t)
        end = fmt_ass_time(min(t + dur, total_dur))
        safe_text = c.replace("{", "").replace("}", "").replace("\n", " ")
        lines.append(f"Dialogue: 0,{start},{end},Default,,0,0,0,,{safe_text}\n")
        t += dur

    out_ass.write_text("".join(lines), encoding="utf-8")


def render_video(media, audio, narration, out_mp4, title):
    dur = audio_duration(audio)
    total = dur + 0.6
    per = total / len(media)
    frames = max(int(per * FPS), 2)
    clips = []

    for i, (kind, path) in enumerate(media):
        clip = WORK / f"clip_{i:02d}.mp4"
        if kind == "video":
            # Loop video if shorter than scene, center-crop cleanly to 1080x1920
            vf = (
                f"scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=increase,"
                f"crop={WIDTH}:{HEIGHT},fps={FPS},format=yuv420p"
            )
            sh(["ffmpeg", "-y", "-stream_loop", "-1", "-i", str(path), "-t", f"{per:.3f}",
                "-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
                "-r", str(FPS), "-an", str(clip)])
        else:
            z = ("min(zoom+0.0003,1.06)" if i % 2 == 0
                 else "if(lte(zoom,1.0),1.06,max(1.001,zoom-0.0003))")
            vf = (
                f"scale={WIDTH*2}:{HEIGHT*2}:flags=lanczos,"
                f"zoompan=z='{z}':d={frames}:x='iw/2-(iw/zoom/2)':"
                f"y='ih/2-(ih/zoom/2)':s={WIDTH}x{HEIGHT}:fps={FPS},format=yuv420p"
            )
            sh(["ffmpeg", "-y", "-loop", "1", "-i", str(path), "-t", f"{per:.3f}",
                "-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
                "-r", str(FPS), "-an", str(clip)])
        clips.append(clip)

    listing = WORK / "concat.txt"
    listing.write_text("".join(f"file '{c.resolve().as_posix()}'\n" for c in clips))
    silent = WORK / "silent.mp4"
    sh(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(listing), "-c", "copy", str(silent)])

    ass_path = WORK / "captions.ass"
    build_captions_ass(narration, dur, ass_path)
    ass_escaped = ass_path.resolve().as_posix().replace(":", "\\:")

    OUT.mkdir(parents=True, exist_ok=True)
    sh(["ffmpeg", "-y", "-i", str(silent), "-i", str(audio),
        "-vf", f"ass='{ass_escaped}'",
        "-af", "loudnorm=I=-16:TP=-1.5:LRA=11",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "21",
        "-c:a", "aac", "-b:a", "192k",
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
        media = fetch_media(data["scenes"], topic, WORK / "media")

        print("[4/5] render")
        video = OUT / f"reel_{time.strftime('%Y%m%d')}_{idx:02d}.mp4"
        render_video(media, audio, data["narration"], video, data["title"])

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
