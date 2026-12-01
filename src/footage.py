"""Finds and downloads free stock footage from Pexels for each scene."""
import math
import os
import random

import requests

from .util import log, retry

API = "https://api.pexels.com/videos/search"
FALLBACK_QUERIES = ["cinematic clouds sky", "city lights night", "forest path", "ocean waves",
                    "rain on window", "candle flame dark", "mountain fog", "empty road"]
SHOT_SECONDS = 3.8  # target length of each cut; shorts feel better with frequent cuts


def _search(query, cfg, orientation="portrait"):
    params = {"query": query, "per_page": cfg["footage"]["per_page"], "size": "medium"}
    if orientation:
        params["orientation"] = orientation
    r = requests.get(API, params=params, timeout=30,
                     headers={"Authorization": os.environ["PEXELS_API_KEY"]})
    if r.status_code >= 400:
        raise RuntimeError(f"Pexels error {r.status_code}: {r.text[:200]}")
    return r.json().get("videos", [])


def _best_file(video, min_h, portrait):
    files = [f for f in video.get("video_files", [])
             if f.get("file_type") == "video/mp4" and f.get("height") and f.get("width")]
    if portrait:
        files = [f for f in files if f["height"] >= f["width"]]
    files = [f for f in files if f["height"] >= min_h or (not portrait and f["height"] >= 720)]
    if not files:
        return None
    # Prefer the file closest to 1920 tall (avoid huge 4K downloads).
    return min(files, key=lambda f: abs(f["height"] - 1920) + (5000 if f["height"] > 2200 else 0))


def _candidates(query, cfg, used):
    out = []
    for orientation in ("portrait", None):
        try:
            vids = retry(lambda: _search(query, cfg, orientation), tries=2, wait=3,
                         what=f"Pexels search '{query}'")
        except Exception as e:  # noqa: BLE001
            log(str(e))
            vids = []
        for v in vids:
            if v["id"] in used:
                continue
            f = _best_file(v, cfg["footage"]["min_height"], portrait=orientation == "portrait")
            if f:
                out.append({"id": v["id"], "url": f["link"], "duration": v.get("duration", 0)})
        if out:
            break
    random.shuffle(out)
    return out


def _download(url, path):
    with requests.get(url, stream=True, timeout=120) as r:
        r.raise_for_status()
        with open(path, "wb") as f:
            for chunk in r.iter_content(1 << 20):
                f.write(chunk)


def fetch_footage(cfg, story, history, workdir):
    used = set(history.get("used_clips", [])[-cfg["footage"]["avoid_reuse_last"]:])
    used_now = set()
    for i, scene in enumerate(story["scenes"]):
        shots_needed = max(1, math.ceil(scene["duration"] / SHOT_SECONDS))
        shot_len = scene["duration"] / shots_needed
        pool = []
        for q in scene["queries"] + random.sample(FALLBACK_QUERIES, 2):
            pool += [c for c in _candidates(q, cfg, used | used_now) if c["id"] not in {p["id"] for p in pool}]
            if len(pool) >= shots_needed:
                break
        if not pool:
            raise RuntimeError(f"No footage found for scene {i + 1}")
        shots = []
        for k in range(shots_needed):
            clip = pool[k % len(pool)]
            path = os.path.join(workdir, f"clip_{clip['id']}.mp4")
            if not os.path.exists(path):
                retry(lambda: _download(clip["url"], path), tries=3, wait=3,
                      what=f"download clip {clip['id']}")
            used_now.add(clip["id"])
            max_start = max(0.0, (clip["duration"] or 0) - shot_len - 0.5)
            shots.append({"path": path, "start": round(random.uniform(0, max_start), 2) if max_start > 0 else 0.0,
                          "length": shot_len, "clip_id": clip["id"]})
        scene["shots"] = shots
        log(f"Scene {i + 1}: {len(shots)} shot(s) from '{scene['queries'][0]}'")
    history.setdefault("used_clips", []).extend(sorted(used_now))
    return story
