"""Generate one story short and post it everywhere.

    python main.py             # make + post
    python main.py --dry-run   # make the video only, don't post
"""
import argparse
import json
import os
import re
import sys
import tempfile
from datetime import datetime, timezone

import yaml

from src.assemble import render_video
from src.captions import build_captions
from src.footage import fetch_footage
from src.publish import publish_all
from src.story import write_story
from src.util import ROOT, load_history, log, save_history
from src.voice import make_voiceover


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="make the video but don't post it")
    args = ap.parse_args()

    with open(os.path.join(ROOT, "config.yaml"), encoding="utf-8") as f:
        cfg = yaml.safe_load(f)

    missing = [k for k in ["PEXELS_API_KEY"] + ([] if args.dry_run else ["BLOTATO_API_KEY"])
               if not os.environ.get(k)]
    if not (os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("OPENAI_API_KEY")):
        missing.append("ANTHROPIC_API_KEY or OPENAI_API_KEY")
    if missing:
        sys.exit(f"Missing secrets: {', '.join(missing)}")

    history = load_history()
    out_dir = os.path.join(ROOT, "output")
    os.makedirs(out_dir, exist_ok=True)

    with tempfile.TemporaryDirectory() as work:
        story = write_story(cfg, history)
        make_voiceover(cfg, story, work)
        fetch_footage(cfg, story, history, work)
        captions = build_captions(cfg, story, os.path.join(work, "captions.ass"))
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M")
        slug = re.sub(r"[^a-z0-9]+", "-", story["title"].lower()).strip("-")[:40]
        video = os.path.join(out_dir, f"{stamp}-{slug}.mp4")
        render_video(cfg, story, captions, work, video)

        results = {"dry_run": True} if args.dry_run else publish_all(cfg, story, video)

    record = {
        "date": datetime.now(timezone.utc).isoformat(timespec="minutes"),
        "title": story["title"], "premise": story["premise"], "genre": story["genre"],
        "voice": story.get("voice"), "duration": round(story["duration"], 1),
        "file": os.path.basename(video), "results": results,
    }
    with open(os.path.join(out_dir, "last_run.json"), "w", encoding="utf-8") as f:
        json.dump({**record, "script": [s["narration"] for s in story["scenes"]]}, f, indent=2)

    if not args.dry_run:
        history["videos"].append(record)
        save_history(history)

    failed = [k for k, v in results.items() if isinstance(v, dict) and v.get("status") == "failed"]
    log("Done. " + (f"FAILED on: {', '.join(failed)}" if failed else "All good."))
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
