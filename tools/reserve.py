"""Reserve of finished, fact-checked videos, so a slot is never empty.

Kept in two places:
  - on the PC:  <QUEUE_DIR>/reserve_<lang>_<style>/<stem>.mp4 + .json
  - online:     release "reserve" in MEDIA_REPO, assets "<lang>_<style>_<stem>.mp4" + ".json"
                (so the GitHub backup can post one when the PC is off)

Commands:
  python tools/reserve.py count <queue_dir> <lang> <style>       print how many are on the PC
  python tools/reserve.py sync <queue_dir>                        upload PC items not online yet; drop PC
                                                                  items the backup already used online
  python tools/reserve.py use <queue_dir> <lang> <style>          PC: move one reserve video into the slot
                                                                  queue (same style first) and remove it online
  python tools/reserve.py take <queue_dir> <lang> <style>         GitHub backup: download one into the slot
                                                                  queue and remove it online
Exit code 0 = done, 2 = no reserve video available.
"""
import json
import os
import sys
from pathlib import Path

import requests

GH = "https://api.github.com"
TAG = "reserve"


def _h():
    return {"Authorization": f"Bearer {os.environ['MEDIA_TOKEN']}", "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28"}


def _repo():
    return os.environ.get("MEDIA_REPO", "").strip()


def _release(create=False):
    if not _repo() or not os.environ.get("MEDIA_TOKEN"):
        return None
    r = requests.get(f"{GH}/repos/{_repo()}/releases/tags/{TAG}", headers=_h(), timeout=30)
    if r.status_code == 200:
        return r.json()
    if create:
        r = requests.post(f"{GH}/repos/{_repo()}/releases", headers=_h(), timeout=30,
                          json={"tag_name": TAG, "name": "Jarvis reserve videos", "body": "Fact-checked spare videos"})
        if r.status_code < 400:
            return r.json()
    return None


def _assets(rel):
    if not rel:
        return {}
    out, page = {}, 1
    while True:
        r = requests.get(f"{GH}/repos/{_repo()}/releases/{rel['id']}/assets", headers=_h(), timeout=30,
                         params={"per_page": 100, "page": page})
        batch = r.json() if r.status_code == 200 else []
        out.update({a["name"]: a for a in batch})
        if len(batch) < 100:
            return out
        page += 1


def _delete(asset):
    requests.delete(f"{GH}/repos/{_repo()}/releases/assets/{asset['id']}", headers=_h(), timeout=30)


def _upload(rel, path, name, ctype):
    with open(path, "rb") as f:
        r = requests.post(f"https://uploads.github.com/repos/{_repo()}/releases/{rel['id']}/assets",
                          headers={**_h(), "Content-Type": ctype}, params={"name": name}, data=f, timeout=900)
    return r.status_code < 400


def local_dir(q, lang, style):
    return Path(q) / f"reserve_{lang}_{style}"


def count(q, lang, style):
    return len(list(local_dir(q, lang, style).glob("*.mp4")))


def sync(q):
    rel = _release(create=True)
    if not rel:
        print("reserve: no MEDIA_REPO/MEDIA_TOKEN - kept on the PC only")
        return
    online = _assets(rel)
    for d in Path(q).glob("reserve_*_*"):
        lang, style = d.name.split("_")[1:3]
        for mp4 in sorted(d.glob("*.mp4")):
            meta = mp4.with_suffix(".json")
            name = f"{lang}_{style}_{mp4.stem}"
            flag = mp4.with_suffix(".online")
            if flag.exists() and f"{name}.mp4" not in online:
                # it was online and now isn't: the GitHub backup posted it - drop the PC copy
                for f in (mp4, meta, flag):
                    f.unlink(missing_ok=True)
                print(f"reserve: {name} was used by the backup - removed from the PC")
                continue
            if not flag.exists() and meta.exists():
                ok = _upload(rel, meta, f"{name}.json", "application/json") and \
                    _upload(rel, mp4, f"{name}.mp4", "video/mp4")
                if ok:
                    flag.write_text("1")
                    print(f"reserve: uploaded {name}")


def _long_enough(mp4):
    """Reserve videos of 60 s or less are never used (TikTok only pays over 60 s)."""
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
        import fftools
        return fftools.long_enough(mp4)
    except Exception:  # noqa: BLE001 - can't measure: don't block the slot
        return True


def _pick_local(q, lang, style):
    for st in [style] + [x for x in ("anime", "cartoon", "blocky") if x != style]:
        items = [m for m in sorted(local_dir(q, lang, st).glob("*.mp4")) if _long_enough(m)]
        if items:
            return st, items[0]
    return None, None


def use(q, lang, style):
    st, mp4 = _pick_local(q, lang, style)
    if not mp4:
        return 2
    dest = Path(q) / f"{lang}_{style}"
    dest.mkdir(parents=True, exist_ok=True)
    meta = mp4.with_suffix(".json")
    name = f"{lang}_{st}_{mp4.stem}"
    mp4.with_suffix(".online").unlink(missing_ok=True)
    meta.rename(dest / meta.name)
    mp4.rename(dest / mp4.name)
    rel = _release()
    if rel:
        for n, a in _assets(rel).items():
            if n.startswith(name + "."):
                _delete(a)
    print(f"reserve: using {name} for {lang} {style} ({sum(count(q, lang, x) for x in ('anime', 'cartoon', 'blocky'))} left)")
    return 0


def take(q, lang, style):
    rel = _release()
    online = _assets(rel)
    for st in [style] + [x for x in ("anime", "cartoon", "blocky") if x != style]:
        names = sorted(n[:-4] for n in online if n.startswith(f"{lang}_{st}_") and n.endswith(".mp4")
                       and f"{n[:-4]}.json" in online)
        if not names:
            continue
        name = names[0]
        dest = Path(q) / f"{lang}_{style}"
        dest.mkdir(parents=True, exist_ok=True)
        stem = name.split("_", 2)[2]
        for ext in ("json", "mp4"):
            a = online[f"{name}.{ext}"]
            r = requests.get(a["url"], headers={**_h(), "Accept": "application/octet-stream"}, timeout=900, stream=True)
            r.raise_for_status()
            with open(dest / f"{stem}.{ext}", "wb") as f:
                for chunk in r.iter_content(1 << 20):
                    f.write(chunk)
        for ext in ("json", "mp4"):
            _delete(online[f"{name}.{ext}"])
        left = sum(1 for n in online if n.startswith(f"{lang}_") and n.endswith(".mp4")) - 1
        print(f"reserve: took {name} for {lang} {style} ({left} left online)")
        return 0
    return 2


if __name__ == "__main__":
    cmd, args = sys.argv[1], sys.argv[2:]
    if cmd == "count":
        print(count(*args))
    elif cmd == "sync":
        sync(*args)
    elif cmd == "use":
        sys.exit(use(*args))
    elif cmd == "take":
        sys.exit(take(*args))
