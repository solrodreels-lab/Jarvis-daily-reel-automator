"""Uploads the finished video to Blotato and posts it to YouTube, Instagram and TikTok."""
import os
import time

import requests

from .util import log, retry

BASE = "https://backend.blotato.com/v2"


def _headers():
    return {"blotato-api-key": os.environ["BLOTATO_API_KEY"], "Content-Type": "application/json"}


def upload_media(path):
    def go():
        r = requests.post(f"{BASE}/media/uploads", headers=_headers(),
                          json={"filename": os.path.basename(path)}, timeout=60)
        if r.status_code >= 400:
            raise RuntimeError(f"Blotato upload URL error {r.status_code}: {r.text[:300]}")
        data = r.json()
        with open(path, "rb") as f:
            put = requests.put(data["presignedUrl"], data=f, timeout=600)
        if put.status_code >= 400:
            raise RuntimeError(f"Upload PUT failed {put.status_code}: {put.text[:300]}")
        return data["publicUrl"]

    url = retry(go, tries=3, wait=10, what="media upload")
    log(f"Uploaded media: {url}")
    return url


def _caption(story, cfg, platform):
    tags = ["#" + t for t in story["hashtags"][: cfg["publish"].get("hashtags_max", 5)]]
    if platform == "youtube" and "#shorts" not in [t.lower() for t in tags]:
        tags.append("#shorts")
    body = story["description"].strip()
    if platform == "tiktok":
        return f"{story['title']} {' '.join(tags)}"[:2000]
    return f"{body}\n\n{' '.join(tags)}"


def _post(body):
    r = requests.post(f"{BASE}/posts", headers=_headers(), json={"post": body}, timeout=60)
    if r.status_code >= 400:
        raise RuntimeError(f"Blotato post error {r.status_code}: {r.text[:500]}")
    return r.json()["postSubmissionId"]


def _status(sid):
    r = requests.get(f"{BASE}/posts/{sid}", headers=_headers(), timeout=30)
    r.raise_for_status()
    return r.json()


def publish_all(cfg, story, video_path):
    p = cfg["publish"]
    media_url = upload_media(video_path)
    jobs = {}

    if p["youtube"]["enabled"]:
        y = p["youtube"]
        jobs["youtube"] = {
            "accountId": str(y["account_id"]),
            "content": {"text": _caption(story, cfg, "youtube"), "mediaUrls": [media_url], "platform": "youtube"},
            "target": {"targetType": "youtube", "title": story["title"][:100],
                       "privacyStatus": y.get("privacy", "public"),
                       "shouldNotifySubscribers": bool(y.get("notify_subscribers", True)),
                       "isMadeForKids": bool(y.get("made_for_kids", False)),
                       "containsSyntheticMedia": bool(y.get("ai_disclosure", True))},
        }
    if p["instagram"]["enabled"]:
        jobs["instagram"] = {
            "accountId": str(p["instagram"]["account_id"]),
            "content": {"text": _caption(story, cfg, "instagram"), "mediaUrls": [media_url], "platform": "instagram"},
            "target": {"targetType": "instagram", "mediaType": "reel",
                       "shareToFeed": bool(p["instagram"].get("share_to_feed", True))},
        }
    if p["tiktok"]["enabled"]:
        t = p["tiktok"]
        jobs["tiktok"] = {
            "accountId": str(t["account_id"]),
            "content": {"text": _caption(story, cfg, "tiktok"), "mediaUrls": [media_url], "platform": "tiktok"},
            "target": {"targetType": "tiktok", "privacyLevel": t.get("privacy", "PUBLIC_TO_EVERYONE"),
                       "disabledComments": False, "disabledDuet": False, "disabledStitch": False,
                       "isBrandedContent": False, "isYourBrand": False,
                       "isAiGenerated": bool(t.get("ai_generated_label", True))},
        }

    for name, body in jobs.items():
        if not body["accountId"]:
            raise RuntimeError(f"publish.{name}.account_id is empty in config.yaml")

    results = {}
    for name, body in jobs.items():
        try:
            sid = retry(lambda b=body: _post(b), tries=3, wait=10, what=f"post to {name}")
            results[name] = {"submission": sid, "status": "submitted"}
            log(f"{name}: submitted ({sid})")
        except Exception as e:  # noqa: BLE001
            results[name] = {"status": "failed", "error": str(e)}
            log(f"{name}: FAILED - {e}")

    deadline = time.time() + 60 * p.get("wait_for_publish_minutes", 15)
    pending = {k for k, v in results.items() if v["status"] == "submitted"}
    while pending and time.time() < deadline:
        time.sleep(20)
        for name in list(pending):
            try:
                st = _status(results[name]["submission"])
            except Exception as e:  # noqa: BLE001
                log(f"{name}: status check error {e}")
                continue
            status = str(st.get("status", "")).lower()
            if status in ("published", "failed"):
                results[name]["status"] = status
                results[name]["detail"] = {k: st[k] for k in st if k in ("publicUrl", "errorMessage", "error")}
                log(f"{name}: {status} {results[name]['detail']}")
                pending.discard(name)
    for name in pending:
        results[name]["status"] = "still processing"
        log(f"{name}: still processing when we stopped checking (it may still go live)")
    return results
