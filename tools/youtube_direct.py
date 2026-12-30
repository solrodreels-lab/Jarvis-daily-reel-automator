"""Move the YouTube Shorts Buffer refused, or still holds, to direct YouTube uploads. One language per run.

Each Short is uploaded private with a publish time, then its Buffer post is deleted so it can't go out twice.
Queued Shorts keep their time; refused ones go out at MISSED_HOUR local time, one a day, after the regular ones.
Safe to run again: a Short whose Buffer post is gone isn't touched. If a delete fails the run stops.
Usage: python tools/youtube_direct.py          list the plan, change nothing
       python tools/youtube_direct.py --go N   do the first N (0 = all)
       ... --redo "<start of title>"           rebuild one Short from its Instagram post (its YouTube post is gone)
"""
import os
import re
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from tools.buffer_status import channels, posts, when  # noqa: E402
from crosspost import IG_CTAS, _gql  # noqa: E402

MISSED_HOUR = 12
TZ = ZoneInfo("America/Mexico_City" if os.getenv("LANGUAGE") == "es" else "America/New_York")
DELETE = """mutation($i: DeletePostInput!) { deletePost(input: $i) { __typename } }"""


def plan(rows, now):
    """[(publish time, post)]: queued posts at their own time, refused ones one a day at MISSED_HOUR."""
    soon = now + timedelta(minutes=30)
    out = [(when(p), p) for p in rows if p["status"] == "scheduled" and when(p) > soon]
    slot = now.astimezone(TZ).replace(hour=MISSED_HOUR, minute=0, second=0, microsecond=0)
    for p in (p for p in rows if p["status"] == "error"):
        while slot <= soon:
            slot += timedelta(days=1)
        out.append((slot.astimezone(timezone.utc), p))
        slot += timedelta(days=1)
    return sorted(out, key=lambda x: x[0])


def from_instagram(p):
    """The YouTube version of an Instagram post: caption minus the title and the 'link in bio' line, plus #shorts."""
    title, *rest = p["text"].split("\n\n")
    text = "\n\n".join([x for x in rest if x not in IG_CTAS] + ["#shorts"])
    return {**p, "metadata": {"title": title[:100]}, "text": text, "status": "scheduled", "id": None}


def redo(start, now):
    rows = [p for org, c in channels() if c["service"] == "instagram" for p in posts(org, c["id"], now - timedelta(days=7))]
    hits = [from_instagram(p) for p in rows if p["text"].startswith(start)]
    if len(hits) != 1:
        sys.exit(f"{len(hits)} Instagram posts start with {start!r} - need exactly 1")
    at = when(hits[0])
    while at <= now + timedelta(minutes=30):
        at += timedelta(days=1)
    return [(at, hits[0])]


def main():
    now = datetime.now(timezone.utc)
    if "--redo" in sys.argv:
        todo = redo(sys.argv[sys.argv.index("--redo") + 1], now)
        print(todo[0][1]["text"])
    else:
        rows = [p for org, c in channels() if c["service"] == "youtube" for p in posts(org, c["id"], now - timedelta(days=7))]
        todo = plan(rows, now)
    for at, p in todo:
        print(f"{at.astimezone(TZ):%a %b %d %H:%M %Z}  {p['status']:<9} {p['metadata']['title']}")
    if "--go" not in sys.argv:
        return
    from main import upload_to_youtube
    n = int(sys.argv[sys.argv.index("--go") + 1])
    for at, p in todo[:n or None]:
        video = Path(tempfile.mkdtemp()) / "short.mp4"
        r = requests.get(p["assets"][0]["source"], timeout=300)
        r.raise_for_status()
        video.write_bytes(r.content)
        os.environ["BUFFER_DUE_AT"] = at.strftime("%Y-%m-%dT%H:%M:%S.000Z")
        vid = upload_to_youtube(video, {"title": p["metadata"]["title"], "description": p["text"],
                                        "tags": [t for t in re.findall(r"#(\w+)", p["text"]) if t != "shorts"]})
        print(f"uploaded https://youtu.be/{vid} for {at}", flush=True)
        if not p["id"]:
            continue
        res = _gql(DELETE, {"i": {"id": p["id"]}})["deletePost"]["__typename"]
        if res != "DeletePostSuccess":
            sys.exit(f"Buffer post {p['id']} was NOT deleted ({res}): delete it by hand, or the Short may go out twice")


if __name__ == "__main__":
    main()
