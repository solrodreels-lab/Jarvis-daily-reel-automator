"""Preview the new scripts without rendering or posting anything.

Writes N scripts (with their virality scores) for the first topics of the topic draft
(or this month's list) to preview/<lang>_<style>_<n>.json and prints a summary.
Usage: LANGUAGE=en DUO=1 VIDEO_STYLE=cartoon [EPISODE_FORMAT=story] python tools/preview_scripts.py 2
"""
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import main  # noqa: E402
import trending  # noqa: E402

n = int(sys.argv[1]) if len(sys.argv) > 1 else 2
_, items = trending.read(trending.NEXT)
if not items:
    _, items = trending.read(trending.TRENDING)
topics = [t for t in items if trending.safe(t)] or main.load_topics()
if main.FORMAT == "story":   # EPISODE_FORMAT=story previews the true-story episodes from stories*.txt
    topics = main.load_story_topics()
offset = 0 if main.STYLE == "cartoon" else n
out = Path("preview")
out.mkdir(exist_ok=True)
for i, topic in enumerate(topics[offset:offset + n], 1):
    shape = list(main.SHAPES)[(i - 1 + offset) % len(main.SHAPES)]  # show different shapes
    main.pick_shape = lambda shape=shape: shape
    d = main.write_and_score(topic)
    if not d:
        print(f"!! no script for: {topic}")
        continue
    v = d["virality"]
    secs = len(d["narration"].split()) / 2.55
    print(f"\n=== {main.LANG}/{main.STYLE} #{i} | shape={d['shape']} | virality {v['score']}/100 {v['parts']} flags={v['flags']}")
    print(f"TITLE: {d['title']}\n~{secs:.0f} s of speech, {len(d['narration'].split())} words | tags {d['tags']}")
    print(f"TIP: {v['tip']}")
    for who, line in d["lines"]:
        print(f"  {who}: {line}")
    print("DESCRIPTION:\n" + d["description"])
    (out / f"{main.LANG}_{main.STYLE}_{main.FORMAT}_{i}.json").write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
