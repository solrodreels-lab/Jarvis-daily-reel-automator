"""Phone notifications for Jarvis, through ntfy (free app, no account).

Setup once: install the ntfy app (Android / iPhone), subscribe to a private topic name,
and save that name as the GitHub secret NTFY_TOPIC (and in the PC runner's env).
With no NTFY_TOPIC set, send() just prints and returns False, so nothing ever fails
because of a notification.

Also keeps virality_log.csv: one row per finished video with its virality score.
"""
import csv
import json
import os
from datetime import datetime, timezone
from pathlib import Path

import requests

NTFY_SERVER = os.getenv("NTFY_SERVER", "https://ntfy.sh").rstrip("/")
LOG = Path("virality_log.csv")
LOG_FIELDS = ["time_utc", "lang", "style", "event", "score", "title", "topic", "shape", "breakdown", "link"]


def send(title, message, priority="default", tags="", click=""):
    topic = os.getenv("NTFY_TOPIC", "").strip()
    print(f"  [notify] {title}: {message}")
    digest = os.getenv("NOTIFY_DIGEST", "").strip()
    if digest:
        # overnight render: collect everything into one morning summary (tools/send_digest.py)
        with open(digest, "a", encoding="utf-8") as f:
            f.write(json.dumps({"title": title, "message": message, "tags": tags}, ensure_ascii=False) + "\n")
        return True
    if not topic:
        return False
    headers = {"Title": title.encode("utf-8"), "Priority": priority}
    if tags:
        headers["Tags"] = tags
    if click:
        headers["Click"] = click
    try:
        r = requests.post(f"{NTFY_SERVER}/{topic}", data=message.encode("utf-8"), headers=headers, timeout=20)
        return r.status_code == 200
    except Exception as e:  # noqa: BLE001 - a notification must never break a run
        print(f"  [notify] failed: {e}")
        return False


def score_tag(score):
    if score is None:
        return "grey_question"
    return "fire" if score >= 75 else ("ok_hand" if score >= 55 else "warning")


def log_row(lang, style, event, data, link=""):
    v = data.get("virality") or {}
    new = not LOG.exists()
    with LOG.open("a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=LOG_FIELDS)
        if new:
            w.writeheader()
        w.writerow({
            "time_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M"),
            "lang": lang, "style": style, "event": event,
            "score": v.get("score", ""), "title": data.get("title", ""), "topic": data.get("_topic", ""),
            "shape": data.get("shape", ""),
            "breakdown": " ".join(f"{k}={v['parts'][k]}" for k in v.get("parts", {})),
            "link": link,
        })


def video_ready(lang, style, slot, data):
    """After a render: title + virality score + fact-check result."""
    v = data.get("virality") or {}
    score = v.get("score")
    head = f"{slot or lang.upper()} {style} ready - {score if score is not None else '?'}/100"
    fs = data.get("fact_status") or ("verified" if data.get("verified") else "flagged")
    label = {"verified": "facts checked", "skipped": "fact-check off (2-week test)", "unchecked": "facts not checked (checkers were out)",
             "flagged": "FACTS FLAGGED"}.get(fs, fs)
    body = data.get("title", "") + f"  [{label}]"
    if v.get("tip"):
        body += f"\nWeakest spot: {v['tip']}"
    if data.get("_voice"):
        body += f"\nVoices: {data['_voice']}"
    if data.get("_notes"):
        body += "\nNotes: " + "; ".join(data["_notes"])
    send(head, body, tags=score_tag(score))


def video_posted(lang, style, data, link):
    v = data.get("virality") or {}
    score = v.get("score")
    send(f"Posted {lang.upper()} {style} - {score if score is not None else '?'}/100",
         f"{data.get('title', '')}\n{link}".strip(), tags="white_check_mark", click=link)
