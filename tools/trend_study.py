"""Weekly trend study: what the top quiz/science Shorts in our niche SAY in their first seconds.

Free and local (PC, extras venv): yt-dlp searches YouTube for the niche, keeps the most-viewed
Shorts, downloads only the first seconds of their audio, and Whisper writes down each opening line.
The result, insights/trend_hooks.md, feeds the script writers next to the weekly playbook
(main.weekly_playbook reads its "## Hooks that worked" section).

STUDY ONLY: nothing is reposted or reused. Audio is deleted right after transcription, and the
writers are told to copy the hook PATTERN, never the words.

    python tools/trend_study.py            # both languages
    python tools/trend_study.py es         # one language
"""
import json
import subprocess
import sys
import tempfile
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import extras  # noqa: E402
import speechcheck  # noqa: E402

QUERIES = {
    "en": ["grade school quiz shorts", "science quiz shorts", "general knowledge quiz shorts",
           "can you answer this question shorts"],
    "es": ["preguntas de cultura general shorts", "quiz de ciencia shorts", "trivia en español shorts",
           "puedes responder esta pregunta shorts"],
}
PER_QUERY = 25
KEEP = 8                 # top Shorts per language
HOOK_SECONDS = 12
OUT = Path("insights/trend_hooks.md")


def ytdlp():
    p = extras.bin_path("yt-dlp")
    return [str(p)] if p else None


def search(cmd, query):
    """Flat search results: [{"id", "title", "views", "seconds", "channel"}]."""
    r = subprocess.run(cmd + ["--flat-playlist", "-J", "--no-warnings", f"ytsearch{PER_QUERY}:{query}"],
                       capture_output=True, text=True, timeout=180)
    try:
        entries = json.loads(r.stdout).get("entries", [])
    except json.JSONDecodeError:
        return []
    out = []
    for e in entries:
        dur, views = e.get("duration") or 0, e.get("view_count") or 0
        if e.get("id") and 10 <= dur <= 75 and views:
            out.append({"id": e["id"], "title": e.get("title", ""), "views": int(views), "seconds": int(dur),
                        "channel": e.get("channel") or e.get("uploader") or ""})
    return out


def grab_start(cmd, vid, folder):
    """Download only the first HOOK_SECONDS of audio. Returns the file or None."""
    tmpl = str(folder / f"{vid}.%(ext)s")
    subprocess.run(cmd + ["-q", "--no-warnings", "-f", "bestaudio/best", "-x", "--audio-format", "wav",
                          "--download-sections", f"*0-{HOOK_SECONDS}", "-o", tmpl,
                          f"https://www.youtube.com/shorts/{vid}"],
                   capture_output=True, text=True, timeout=180)
    f = folder / f"{vid}.wav"
    return f if f.exists() else None


def study(lang):
    cmd = ytdlp()
    if not cmd:
        print("yt-dlp is not installed in the extras venv (tools/setup_extras.sh)")
        return []
    seen, found = set(), []
    for q in QUERIES[lang]:
        for v in search(cmd, q):
            if v["id"] not in seen:
                seen.add(v["id"])
                found.append(v)
    top = sorted(found, key=lambda v: v["views"], reverse=True)[:KEEP]
    print(f"[{lang}] {len(found)} Shorts found, studying the top {len(top)}")
    with tempfile.TemporaryDirectory() as tmp:
        files = {v["id"]: grab_start(cmd, v["id"], Path(tmp)) for v in top}
        heard = speechcheck.transcribe([f for f in files.values() if f], lang, first_seconds=HOOK_SECONDS)
        for v in top:
            f = files.get(v["id"])
            words = heard.get(str(f), []) if f else []
            v["hook"] = " ".join(w["w"] for w in words).strip()
    return top


def fmt_views(n):
    return f"{n / 1e6:.1f}M" if n >= 1e6 else (f"{n / 1e3:.0f}K" if n >= 1e3 else str(n))


def main():
    langs = sys.argv[1:] or ["en", "es"]
    body = [f"# Trend study ({date.today().isoformat()})\n",
            "Most-viewed quiz/science Shorts this week and their opening lines (Whisper). STUDY ONLY: copy the "
            "pattern (how fast the question lands, the stakes, the challenge), never the words. Nothing is reposted.\n"]
    any_rows = False
    for lang in langs:
        rows = study(lang)
        body.append(f"\n## Hooks that worked this week ({lang.upper()})\n")
        for v in rows:
            if not v.get("hook"):
                continue
            any_rows = True
            body.append(f"- {fmt_views(v['views'])} views, {v['seconds']}s: \"{v['hook'][:180]}\" (title: {v['title'][:80]})\n")
        if not any(v.get("hook") for v in rows):
            body.append("- (no openings could be transcribed this week)\n")
    if any_rows:
        OUT.parent.mkdir(exist_ok=True)
        OUT.write_text("".join(body), encoding="utf-8")
        print(f"wrote {OUT}")
    else:
        print("nothing usable this week - trend_hooks.md left as it was")


if __name__ == "__main__":
    main()
