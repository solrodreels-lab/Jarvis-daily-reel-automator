"""Read-only: what Buffer really did with recent/queued posts (status, time, error, link).

A post being accepted by Buffer doesn't mean the platform published it (Dec 27-29, 2026: Buffer took the
YouTube Shorts, then refused them at posting time), so check here before saying something posted.
Usage: BUFFER_API_KEY=... python tools/buffer_status.py [days back, default 7]
       ... --alert <hours>   phone alert (ntfy) listing the posts that failed in the last <hours>
"""
import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from crosspost import _gql  # noqa: E402
import notify  # noqa: E402

QUERY = """query($i: PostsInput!, $a: String) { posts(input: $i, first: 50, after: $a) {
  edges { node { id status dueAt createdAt text externalLink error { message rawError }
    assets { source mimeType } metadata { ... on YoutubePostMetadata { title } } } }
  pageInfo { hasNextPage endCursor } } }"""


def channels():
    for org in _gql("query { account { organizations { id } } }")["account"]["organizations"]:
        for c in _gql("query($o: OrganizationId!) { channels(input: {organizationId: $o}) { id service name } }",
                      {"o": org["id"]})["channels"]:
            yield org["id"], c


def when(p):
    return datetime.fromisoformat((p.get("dueAt") or p["createdAt"]).replace("Z", "+00:00"))


def posts(org, channel_id, since):
    """Every post of one channel due since then, oldest first."""
    after, rows = None, []
    while True:
        page = _gql(QUERY, {"i": {"organizationId": org, "filter": {"channelIds": [channel_id]}}, "a": after})["posts"]
        rows += [e["node"] for e in page["edges"]]
        if not page["pageInfo"]["hasNextPage"]:
            break
        after = page["pageInfo"]["endCursor"]
    return sorted((p for p in rows if when(p) >= since), key=when)


def main():
    alert = "--alert" in sys.argv
    n = float(sys.argv[-1]) if len(sys.argv) > 1 else 7
    now = datetime.now(timezone.utc)
    since = now - (timedelta(hours=n) if alert else timedelta(days=n))
    failed = []
    for org, c in channels():
        print(f"\n== {c['service']} {c['name']}")
        for p in posts(org, c["id"], since):
            title = (p.get("metadata") or {}).get("title") or (p.get("text") or "").split("\n")[0]
            err = p.get("error") or {}
            print(f"{p['dueAt'] or p['createdAt']}  {p['status']:<9} {p['id']}  {title[:70]}  "
                  f"{p.get('externalLink') or ''} {err.get('rawError') or err.get('message') or ''}")
            if p["status"] == "error":
                failed.append(f"{c['service']} {c['name']}: {title[:60]} ({err.get('rawError') or err.get('message')})")
    if alert and failed:
        notify.send(f"{len(failed)} post(s) did NOT go live", "\n".join(failed), priority="high", tags="rotating_light")
    elif alert:
        print("no failed posts")


if __name__ == "__main__":
    main()
