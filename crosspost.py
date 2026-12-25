"""Cross-post a finished video to Instagram Reels and TikTok through Buffer (free plan).

Buffer's free plan: 3 channels, API included. Buffer needs the video at a public URL,
so the video is first attached to a release in a small PUBLIC GitHub repo (free hosting).
Old releases there are deleted automatically after a few days.

Jarvis calls, after the YouTube upload:
    from crosspost import crosspost
    crosspost(video_path, title, description, hashtags=[...])

It never raises: a problem here is printed and Jarvis carries on, so Instagram/TikTok
can't break YouTube uploads.

Environment variables (GitHub secrets):
    BUFFER_API_KEY       - publish.buffer.com/settings/api
    BUFFER_INSTAGRAM_ID  - channel id (run: python crosspost.py --list-channels)
    BUFFER_TIKTOK_ID     - channel id
    BUFFER_YOUTUBE_ID    - channel id; when set, YouTube Shorts go through Buffer instead of the YouTube API
    MEDIA_REPO           - public repo used for hosting, e.g. yourname/jarvis-media
    MEDIA_TOKEN          - fine-grained GitHub token with Contents: read & write on MEDIA_REPO
Leave a channel id empty to skip that platform.
"""
import json
import os
import random
import sys
import time
from datetime import datetime, timedelta, timezone

import requests

BUFFER_API = "https://api.buffer.com"
GH_API = "https://api.github.com"
KEEP_DAYS = 3
AHEAD_KEEP_DAYS = 21   # releases of posts scheduled ahead in Buffer

# Call-to-action added to every Instagram caption (one picked at random so posts don't look templated).
# Override with a single line via the IG_CTA environment variable; set IG_CTA=off to disable.
IG_CTAS_BY_LANG = {
    "en": [
        "🔗 Want to go deeper? Link in bio.",
        "📚 The full story is in the link in bio.",
        "🔗 More mysteries like this — link in bio.",
        "👉 Dig deeper: link in bio.",
    ],
    "es": [
        "🔗 ¿Quieres saber más? Link en la bio.",
        "📚 La historia completa está en el link de la bio.",
        "🔗 Más misterios como este en el link de la bio.",
        "👉 Descubre más: link en la bio.",
    ],
}
IG_CTAS = IG_CTAS_BY_LANG.get(os.getenv("LANGUAGE", "en").strip().lower() or "en", IG_CTAS_BY_LANG["en"])


def _ig_cta():
    custom = os.environ.get("IG_CTA", "").strip()
    if custom.lower() == "off":
        return ""
    return custom or random.choice(IG_CTAS)


def _log(msg):
    print(f"[crosspost] {msg}", flush=True)


def _retry(fn, what, tries=3, wait=10):
    for i in range(1, tries + 1):
        try:
            return fn()
        except Exception as e:  # noqa: BLE001
            _log(f"{what} failed (attempt {i}/{tries}): {e}")
            if i == tries:
                raise
            time.sleep(wait * i)


# ---------------------------------------------------------------- public hosting
def _gh_headers():
    return {"Authorization": f"Bearer {os.environ['MEDIA_TOKEN']}",
            "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}


def _cleanup_old_releases(repo, keep_tag=None):
    """Delete hosting releases older than KEEP_DAYS (keeps the free repo small).
    Uses published_at: a release's created_at is the date of the repo's last COMMIT, so in a media repo
    that never gets commits every brand-new release looks days old (that deleted each video before
    Buffer could download it - Dec 5)."""
    try:
        r = requests.get(f"{GH_API}/repos/{repo}/releases", headers=_gh_headers(),
                         params={"per_page": 100}, timeout=30)
        r.raise_for_status()
        cutoff = datetime.now(timezone.utc) - timedelta(days=KEEP_DAYS)
        for rel in r.json():
            when = rel.get("published_at") or rel.get("created_at")
            created = datetime.fromisoformat(when.replace("Z", "+00:00"))
            if rel["tag_name"] == keep_tag:
                continue
            old = created < cutoff if rel["tag_name"].startswith("reel-") else \
                created < datetime.now(timezone.utc) - timedelta(days=AHEAD_KEEP_DAYS)
            if rel["tag_name"].startswith(("reel-", "ahead-")) and old:
                requests.delete(f"{GH_API}/repos/{repo}/releases/{rel['id']}", headers=_gh_headers(), timeout=30)
                requests.delete(f"{GH_API}/repos/{repo}/git/refs/tags/{rel['tag_name']}",
                                headers=_gh_headers(), timeout=30)
                _log(f"removed old hosted video {rel['tag_name']}")
    except Exception as e:  # noqa: BLE001
        _log(f"cleanup skipped: {e}")


def due_at():
    """BUFFER_DUE_AT (ISO time, UTC) = schedule the post in Buffer for then instead of sharing now."""
    return os.environ.get("BUFFER_DUE_AT", "").strip()


def host_publicly(path, suffix=""):
    """Upload the video to a release in the public MEDIA_REPO and return its public URL."""
    repo = os.environ["MEDIA_REPO"].strip()
    # Posts scheduled ahead get "ahead-" releases, which the 3-day cleanup leaves alone (Buffer may fetch late).
    tag = ("ahead-" if due_at() else "reel-") + datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S") + suffix

    def go():
        r = requests.post(f"{GH_API}/repos/{repo}/releases", headers=_gh_headers(), timeout=30,
                          json={"tag_name": tag, "name": tag, "body": "hosted for cross-posting"})
        if r.status_code >= 400:
            raise RuntimeError(f"create release {r.status_code}: {r.text[:300]}")
        rel = r.json()
        name = os.path.basename(path)
        with open(path, "rb") as f:
            up = requests.post(
                f"https://uploads.github.com/repos/{repo}/releases/{rel['id']}/assets",
                headers={**_gh_headers(), "Content-Type": "video/mp4"},
                params={"name": name}, data=f, timeout=600)
        if up.status_code >= 400:
            raise RuntimeError(f"asset upload {up.status_code}: {up.text[:300]}")
        return up.json()["browser_download_url"]

    url = _retry(go, "public hosting")
    _log(f"hosted at {url}")
    _cleanup_old_releases(repo, keep_tag=tag)
    return url


# ---------------------------------------------------------------- Buffer
def _gql(query, variables=None):
    r = requests.post(BUFFER_API, timeout=60,
                      headers={"Authorization": f"Bearer {os.environ['BUFFER_API_KEY']}",
                               "Content-Type": "application/json"},
                      json={"query": query, "variables": variables or {}})
    if r.status_code >= 400:
        raise RuntimeError(f"Buffer HTTP {r.status_code}: {r.text[:400]}")
    data = r.json()
    if data.get("errors"):
        raise RuntimeError(f"Buffer error: {json.dumps(data['errors'])[:400]}")
    return data["data"]


CREATE_POST = """
mutation CreatePost($input: CreatePostInput!) {
  createPost(input: $input) {
    __typename
    ... on PostActionSuccess { post { id } }
    ... on MutationError { message }
  }
}"""


def _post(channel_id, text, video_url, metadata):
    data = _gql(CREATE_POST, {"input": {
        "channelId": channel_id,
        "text": text,
        **({"mode": "customScheduled", "dueAt": due_at()} if due_at() else {"mode": "shareNow"}),
        "schedulingType": "automatic",
        "needsApproval": False,
        "assets": [{"video": {"url": video_url, "metadata": {"thumbnailOffset": 1500}}}],
        "metadata": metadata,
    }})
    res = data["createPost"]
    if res.get("__typename") != "PostActionSuccess":
        raise RuntimeError(f"{res.get('__typename')}: {res.get('message')}")
    return res["post"]["id"]


def _account_channels():
    """[(id, service)] of every channel on this Buffer key's account."""
    out = []
    orgs = _gql("query { account { organizations { id } } }")["account"]["organizations"]
    for org in orgs:
        chans = _gql("query($o: OrganizationId!) { channels(input: {organizationId: $o}) { id service } }",
                     {"o": org["id"]})["channels"]
        out += [(c["id"], c["service"]) for c in chans]
    return out


def resolve_channel(service, cid, chans=None):
    """Buffer gives a channel a NEW id when it is disconnected and connected again (English Instagram,
    Dec 19), so the id in the secret stops working. If cid isn't on the account any more, use the
    account's only channel for that service and say so. Any lookup problem keeps cid as it is."""
    if not cid:
        return cid
    try:
        chans = chans if chans is not None else _account_channels()
        if any(c == cid for c, _ in chans):
            return cid
        same = [c for c, s in chans if s == service]
        if len(same) == 1:
            _log(f"{service}: channel id in the secret is gone from Buffer (reconnected?) - using {same[0]}; "
                 f"update the BUFFER_{service.upper()}_ID secret to it")
            return same[0]
        _log(f"{service}: channel id not on the Buffer account and {len(same)} {service} channels there - keeping it")
    except Exception as e:  # noqa: BLE001
        _log(f"{service}: channel check skipped ({e})")
    return cid


def _long_enough(path):
    try:
        import fftools
        return fftools.long_enough(path)
    except Exception:  # noqa: BLE001 - ffprobe missing: don't block the post
        return True


# Pause one platform for one language without touching Buffer (e.g. while an account is under appeal).
# paused_platforms.txt in the repo root: one "<lang> <platform>" per line ("en instagram"); # starts a comment.
# The PAUSED_PLATFORMS env var ("en:instagram,es:tiktok") replaces the file when set; "none" clears it.
PAUSE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "paused_platforms.txt")


def paused_platforms(lang=None):
    """Platforms paused for this language (default: LANGUAGE env)."""
    lang = (lang or os.getenv("LANGUAGE", "en")).strip().lower() or "en"
    env = os.environ.get("PAUSED_PLATFORMS")
    pairs = []
    if env is not None and env.strip():
        if env.strip().lower() != "none":
            pairs = [p.replace(":", " ").split() for p in env.split(",")]
    else:
        try:
            with open(PAUSE_FILE, encoding="utf-8") as f:
                pairs = [ln.split("#", 1)[0].split() for ln in f]
        except OSError:
            pairs = []
    return {p[1].lower() for p in pairs if len(p) >= 2 and p[0].lower() in (lang, "all")}


def crosspost(video_path, title, description="", hashtags=None, ai_generated=True, short_path=None):
    """Post one video to Instagram + TikTok (+ YouTube when BUFFER_YOUTUBE_ID is set). Returns {platform: 'submitted' | 'failed: ...'}. Never raises."""
    results = {}
    try:
        missing = [k for k in ("BUFFER_API_KEY", "MEDIA_REPO", "MEDIA_TOKEN") if not os.environ.get(k, "").strip()]
        ig = os.environ.get("BUFFER_INSTAGRAM_ID", "").strip()
        tt = os.environ.get("BUFFER_TIKTOK_ID", "").strip()
        yt = os.environ.get("BUFFER_YOUTUBE_ID", "").strip()
        paused = paused_platforms()
        for name in sorted(paused & {"instagram", "tiktok", "youtube"}):
            _log(f"{name} is paused for this language (paused_platforms.txt) - not posting there")
        if "instagram" in paused:
            ig = ""
        if "tiktok" in paused:
            tt = ""
        if "youtube" in paused:
            yt = ""
        if missing or not (ig or tt or yt):
            _log(f"not set up yet (missing: {', '.join(missing) or 'channel ids'}) - skipping Instagram/TikTok")
            return results

        try:
            chans = _account_channels()
        except Exception as e:  # noqa: BLE001
            _log(f"channel check skipped ({e})")
            chans = None
        if chans is not None:
            ig, tt, yt = (resolve_channel("instagram", ig, chans), resolve_channel("tiktok", tt, chans),
                          resolve_channel("youtube", yt, chans))

        tags = " ".join("#" + str(h).lstrip("#").replace(" ", "") for h in (hashtags or [])[:5])
        url = host_publicly(video_path)
        # Length by platform: Instagram (and YouTube through Buffer) get the short cut, TikTok the full video.
        short_url = url
        if short_path and (ig or yt):
            try:
                short_url = host_publicly(short_path, suffix="-short")
            except Exception as e:  # noqa: BLE001 - fall back to the full video everywhere
                _log(f"short cut not hosted ({e}) - Instagram gets the full video")

        jobs = []
        if ig:
            ig_text = "\n\n".join(p for p in (title, description, _ig_cta(), tags) if p)
            jobs.append(("instagram", ig, ig_text[:2200],
                         {"instagram": {"type": "reel", "shouldShareToFeed": True,
                                        "isAiGenerated": bool(ai_generated)}}))
        if tt and not _long_enough(video_path):
            _log("TikTok skipped: the video is 60 s or shorter (TikTok only pays over 60 s)")
            results["tiktok"] = "failed: video too short for TikTok (needs over 60 s)"
            tt = ""
        if tt:
            jobs.append(("tiktok", tt, f"{title} {tags}".strip()[:2000],
                         {"tiktok": {"isAiGenerated": bool(ai_generated)}}))
        if yt:
            yt_text = "\n\n".join(p for p in (description, tags, "#shorts") if p)
            jobs.append(("youtube", yt, yt_text[:4900],
                         {"youtube": {"title": title[:100], "categoryId": "24", "type": "short",
                                      "madeForKids": False, "isAiGenerated": bool(ai_generated)}}))

        for name, cid, text, meta in jobs:
            try:
                u = url if name == "tiktok" else short_url
                pid = _retry(lambda c=cid, t=text, m=meta, u=u: _post(c, t, u, m), f"post to {name}")
                results[name] = "submitted"
                _log(f"{name}: sent to Buffer (post {pid}){' scheduled for ' + due_at() if due_at() else ''}")
            except Exception as e:  # noqa: BLE001
                results[name] = f"failed: {e}"
    except Exception as e:  # noqa: BLE001
        _log(f"cross-post error (YouTube unaffected): {e}")
        results["error"] = f"failed: {e}"
    return results


def list_channels():
    orgs = _gql("query { account { organizations { id name } } }")["account"]["organizations"]
    for org in orgs:
        print(f"\nOrganization {org['name']} ({org['id']}):")
        chans = _gql("query($o: OrganizationId!) { channels(input: {organizationId: $o}) { id service } }",
                     {"o": org["id"]})["channels"]
        for c in chans:
            print(f"  {c['service']:<12} id={c['id']}")


if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1] == "--list-channels":
        list_channels()
    elif len(sys.argv) >= 5 and sys.argv[1] == "--post-url":
        # --post-url <instagram|tiktok> <public video url> <caption>: one post to one channel (manual repost/test)
        svc, vurl, text = sys.argv[2], sys.argv[3], sys.argv[4]
        cid = resolve_channel(svc, os.environ.get(f"BUFFER_{svc.upper()}_ID", "").strip() or "missing")
        meta = ({"instagram": {"type": "reel", "shouldShareToFeed": True, "isAiGenerated": True}} if svc == "instagram"
                else {"tiktok": {"isAiGenerated": True}})
        print(f"{svc}: sent to Buffer (post {_post(cid, text[:2200], vurl, meta)})")
    elif len(sys.argv) >= 3:
        print(crosspost(sys.argv[1], sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else ""))
    else:
        print(__doc__)
