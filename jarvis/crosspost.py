"""Cross-post a finished video to Instagram Reels and TikTok through Blotato.

Drop this file next to Jarvis's main.py and call, after the YouTube upload:

    from crosspost import crosspost
    crosspost(video_path, title, description, hashtags=["story", "cartoon"])

It never raises: if Blotato fails, the error is printed and Jarvis keeps going,
so a problem on Instagram/TikTok can't break your YouTube uploads.

Needs these GitHub secrets (passed in as environment variables):
    BLOTATO_API_KEY        - from blotato.com > Settings > API
    BLOTATO_INSTAGRAM_ID   - account id (run: python crosspost.py --list-accounts)
    BLOTATO_TIKTOK_ID      - account id
Leave an ID empty to skip that platform.

Test from the command line:
    python crosspost.py --list-accounts
    python crosspost.py path/to/video.mp4 "Title" "Description"
"""
import json
import os
import sys
import time

import requests

BASE = "https://backend.blotato.com/v2"


def _log(msg):
    print(f"[crosspost] {msg}", flush=True)


def _headers():
    return {"blotato-api-key": os.environ["BLOTATO_API_KEY"], "Content-Type": "application/json"}


def _retry(fn, what, tries=3, wait=10):
    for i in range(1, tries + 1):
        try:
            return fn()
        except Exception as e:  # noqa: BLE001
            _log(f"{what} failed (attempt {i}/{tries}): {e}")
            if i == tries:
                raise
            time.sleep(wait * i)


def _upload(path):
    def go():
        r = requests.post(f"{BASE}/media/uploads", headers=_headers(),
                          json={"filename": os.path.basename(path)}, timeout=60)
        if r.status_code >= 400:
            raise RuntimeError(f"upload URL error {r.status_code}: {r.text[:300]}")
        data = r.json()
        with open(path, "rb") as f:
            put = requests.put(data["presignedUrl"], data=f, timeout=600)
        if put.status_code >= 400:
            raise RuntimeError(f"upload failed {put.status_code}: {put.text[:300]}")
        return data["publicUrl"]

    return _retry(go, "media upload")


def _post(body):
    r = requests.post(f"{BASE}/posts", headers=_headers(), json={"post": body}, timeout=60)
    if r.status_code >= 400:
        raise RuntimeError(f"post error {r.status_code}: {r.text[:500]}")
    return r.json()["postSubmissionId"]


def _wait(submissions, minutes=10):
    deadline = time.time() + minutes * 60
    pending = dict(submissions)
    final = {}
    while pending and time.time() < deadline:
        time.sleep(20)
        for name, sid in list(pending.items()):
            try:
                r = requests.get(f"{BASE}/posts/{sid}", headers=_headers(), timeout=30)
                r.raise_for_status()
                st = r.json()
            except Exception as e:  # noqa: BLE001
                _log(f"{name}: status check error {e}")
                continue
            status = str(st.get("status", "")).lower()
            if status in ("published", "failed"):
                extra = {k: st[k] for k in st if k in ("publicUrl", "errorMessage", "error")}
                _log(f"{name}: {status} {extra}")
                final[name] = "published" if status == "published" else f"failed: {extra}"
                pending.pop(name)
    for name in pending:
        _log(f"{name}: still processing (it may still go live)")
    return final


def crosspost(video_path, title, description="", hashtags=None, ai_generated=True, wait_minutes=10):
    """Post one video to Instagram + TikTok. Returns {platform: 'published' | 'submitted' | 'failed: ...'}. Never raises."""
    results = {}
    try:
        if not os.environ.get("BLOTATO_API_KEY"):
            _log("BLOTATO_API_KEY not set - skipping Instagram/TikTok")
            return results
        ig_id = os.environ.get("BLOTATO_INSTAGRAM_ID", "").strip()
        tt_id = os.environ.get("BLOTATO_TIKTOK_ID", "").strip()
        if not (ig_id or tt_id):
            _log("No BLOTATO_INSTAGRAM_ID / BLOTATO_TIKTOK_ID set - skipping")
            return results

        tags = " ".join("#" + str(h).lstrip("#").replace(" ", "") for h in (hashtags or [])[:5])
        media_url = _upload(video_path)
        _log(f"uploaded {os.path.basename(video_path)}")

        jobs = {}
        if ig_id:
            jobs["instagram"] = {
                "accountId": ig_id,
                "content": {"text": f"{title}\n\n{description}\n\n{tags}".strip()[:2200],
                            "mediaUrls": [media_url], "platform": "instagram"},
                "target": {"targetType": "instagram", "mediaType": "reel", "shareToFeed": True},
            }
        if tt_id:
            jobs["tiktok"] = {
                "accountId": tt_id,
                "content": {"text": f"{title} {tags}".strip()[:2000],
                            "mediaUrls": [media_url], "platform": "tiktok"},
                "target": {"targetType": "tiktok", "privacyLevel": "PUBLIC_TO_EVERYONE",
                           "disabledComments": False, "disabledDuet": False, "disabledStitch": False,
                           "isBrandedContent": False, "isYourBrand": False,
                           "isAiGenerated": bool(ai_generated)},
            }

        submissions = {}
        for name, body in jobs.items():
            try:
                submissions[name] = _retry(lambda b=body: _post(b), f"post to {name}")
                results[name] = "submitted"
                _log(f"{name}: submitted")
            except Exception as e:  # noqa: BLE001
                results[name] = f"failed: {e}"
        if wait_minutes and submissions:
            results.update(_wait(submissions, wait_minutes))
    except Exception as e:  # noqa: BLE001
        _log(f"cross-post error (YouTube unaffected): {e}")
        results["error"] = str(e)
    return results


def _list_accounts():
    r = requests.get(f"{BASE}/users/me/accounts", headers=_headers(), timeout=30)
    r.raise_for_status()
    data = r.json()
    items = data.get("items", data) if isinstance(data, dict) else data
    for a in items if isinstance(items, list) else []:
        print(f"  {str(a.get('platform')):<10} id={a.get('id')}  {a.get('username') or a.get('name') or ''}")
    print(json.dumps(data, indent=2))


if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1] == "--list-accounts":
        _list_accounts()
    elif len(sys.argv) >= 3:
        print(crosspost(sys.argv[1], sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else ""))
    else:
        print(__doc__)
