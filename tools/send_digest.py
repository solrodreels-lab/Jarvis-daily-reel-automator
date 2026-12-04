"""Send the overnight render summary as ONE phone message (about 9 AM).

Reads the messages main.py collected while rendering (NOTIFY_DIGEST file, one JSON per line)
and the problems found in the render log, then sends a single ntfy message.
Usage: python tools/send_digest.py <digest.jsonl> <render.log> <day>
"""
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.pop("NOTIFY_DIGEST", None)  # this time really send
import notify  # noqa: E402

digest, log, day = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
items = []
if digest.exists():
    for line in digest.read_text(encoding="utf-8").splitlines():
        try:
            items.append(json.loads(line))
        except json.JSONDecodeError:
            pass

ready = [i for i in items if " ready - " in i["title"] and "reserve" not in i["title"]]
reserve = [i for i in items if "reserve video ready" in i["title"]]
other = [i for i in items if i not in ready and i not in reserve]

PROBLEM = re.compile(r"Render failed|NO VERIFIED SCRIPT|::error::|::warning::|VoiceStudio failed|Traceback|"
                     r"could not|isn't running|was stopped|timed out", re.I)
problems = []
if log.exists():
    for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
        line = re.sub(r"^\[\d\d:\d\d:\d\d\]\s*", "", line.strip())
        if PROBLEM.search(line):
            line = re.sub(r"::(warning|error)::", "", line).strip()[:160]
            if line and line not in problems:
                problems.append(line)

lines = [f"Videos for today: {len(ready)} ready"]
for i in ready:
    lines.append(f"- {i['title']}: {i['message'].splitlines()[0]}")
    tip = next((l for l in i["message"].splitlines()[1:] if l.startswith("Weakest")), "")
    if tip:
        lines.append(f"    {tip}")
if reserve:
    lines.append(f"Reserve: {len(reserve)} new spare video(s)")
    lines += [f"- {i['title'].split(':')[0]}: {i['message']}" for i in reserve]
for i in other:  # e.g. no verified script, topic draft ready, ComfyUI down
    lines.append(f"! {i['title']}: {i['message']}")
lines.append("Problems: " + ("none" if not problems else ""))
lines += [f"- {p}" for p in problems[:12]]
if len(problems) > 12:
    lines.append(f"- ...and {len(problems) - 12} more (see the GitHub run log)")

bad = bool(problems) or any(i for i in other)
title = f"Jarvis {day}: {len(ready)} videos ready" + (" - check problems" if bad else "")
notify.send(title, "\n".join(lines)[:3900], priority="high" if bad or not ready else "default",
            tags="warning" if bad else "white_check_mark")
digest.unlink(missing_ok=True)
