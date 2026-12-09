"""The owner's 3D anime host sheets (2026-12-08) -> clean reference pictures for the "anime" style.

Owner's call: every video uses these new 3D anime hosts (both old looks, cartoon and blocky, are replaced once the
pictures are approved). Source crops (front view of each turntable sheet) are in
    G:\\Jarvis Wan2.2\\characters\\new_anime\\him_<look>.png / her_<look>.png
Qwen Image Edit cleans each one (no platform, no label, plain background; the two suit pictures lose their pistols)
into characters\\review_anime\\host_anime_<outfit>.png / cohost_anime_<outfit>.png plus an empty scene plate, and the
contact sheet goes to the owner's phone with an Approve button. After approval the pictures are copied to
characters\\approved\\, and from then on pc_day.sh / catch_up.sh pick the "anime" style for every new video.

    python tools/make_anime_hosts.py render    # make the review set (~10 min of GPU) and send it to the phone
    python tools/make_anime_hosts.py approve   # review -> approved (also done from the phone button)
    python tools/make_anime_hosts.py check     # nightly (pc_day.sh): render once, apply a phone approval
"""
import json
import os
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import comfy_wan  # noqa: E402

BASE = Path(os.getenv("CHAR_BASE", "/mnt/g/Jarvis Wan2.2/characters"))
SRC, REVIEW, APPROVED = BASE / "new_anime", BASE / "review_anime", BASE / "approved"
SHEET = REVIEW / "sheet_anime.jpg"
AUTO_APPROVE = os.getenv("ANIME_AUTO_APPROVE", "0") == "1"   # owner 2026-12-09: new host pictures wait for his phone Approve button

# One outfit per video, matched to the setting (main.outfit_for_setting keeps its keys): his look + her look.
PAIRS = {
    "lab": ("hoodie", "athletic"),        # everyday classroom / lab topics
    "detective": ("suit", "suit"),        # history, mysteries
    "explorer": ("vest", "specops"),      # nature, animals, adventure
    "space": ("armor", "mercenary"),      # space, sci-fi
    "winter": ("techwear", "redjacket"),  # cold places, cities, tech
}
# v1 (2026-12-08) listed "beard, glasses" for both and Qwen gave him glasses and her a beard: each host gets her/his
# own identity line, and VERSION makes the PC remake and re-approve the set.
VERSION = "2"
WHO_KEEP = {
    "host": "He has NO glasses (never add glasses), a jet-black short fade haircut and a thick full black beard. ",
    "cohost": ("She is a woman with a smooth face: NO beard, NO mustache, no facial hair at all. She keeps her clear "
               "glasses, gold hoop earrings and long straight black hair. "),
}
CLEAN = ("Keep this exact character exactly as it is in the picture: the same face, hair, jewelry, tattoos, skin tone, "
         "body shape, outfit and the same stylized 3D anime render style. Add nothing that isn't in the picture. "
         "Remove the round display "
         "platform under the feet, any label or text, and the background: a plain light gray studio background. "
         "Full body, standing, facing the camera, relaxed arms, vertical 9:16, no text, no letters.")
NO_GUN = " Both hands are empty and relaxed: remove the pistol completely, no weapon anywhere."
PLATE = "an empty bright modern science classroom with a blank chalkboard, desks, shelves and glowing beakers"
# The v2 plate (2026-12-09) still had the host standing in it, and scene-only shots copy the plate: a second Qwen pass
# removes every person. PLATE_VERSION lets the PC redo only the plate, not the 10 host pictures.
PLATE_VERSION = "2"
EMPTY = ("Remove every person and character from this picture completely, and fill the space with the room behind them. "
         "Keep everything else exactly the same: the room, the furniture, the lighting, the colors and the stylized "
         "3D anime render style. Nobody is in the picture. Vertical 9:16, no text, no letters.")


def render():
    REVIEW.mkdir(parents=True, exist_ok=True)
    made = []
    for i, (outfit, (his, hers)) in enumerate(PAIRS.items()):
        for who, look in (("host", f"him_{his}"), ("cohost", f"her_{hers}")):
            src = SRC / f"{look}.png"
            if not src.exists():
                print(f"missing {src}")
                continue
            out = REVIEW / f"{who}_anime_{outfit}.png"
            prompt = WHO_KEEP[who] + CLEAN + (NO_GUN if "suit" in look else "")
            ok = comfy_wan.place_host(src, "", "", out, seed=2026 + i, prompt=prompt)
            print(f"{'ok ' if ok else 'FAILED'} {out.name}  (from {src.name})")
            made += [out] if ok else []
    ref = REVIEW / "host_anime_lab.png"
    if ref.exists():
        ok = comfy_wan.style_frame(ref, PLATE, "", REVIEW / "style_anime.png", seed=99)
        print(f"{'ok ' if ok else 'FAILED'} style_anime.png")
        if ok:
            empty_plate()
    comfy_wan.free()
    sheet()
    return made


def empty_plate():
    """Second pass on the scene plate: take every person out of it (scene-only shots must have no host in them)."""
    plate = REVIEW / "style_anime.png"
    if not plate.exists():
        return False
    tmp = REVIEW / "style_anime_empty.png"
    ok = comfy_wan.place_host(plate, "", "", tmp, seed=7, prompt=EMPTY)
    if ok and tmp.exists():
        tmp.replace(plate)
        (REVIEW / ".plate_version").write_text(PLATE_VERSION)
    print(f"{'ok ' if ok else 'FAILED'} empty scene plate")
    return ok


def fix_plate():
    """Approved set with an old plate: redo only the plate and copy it into approved/."""
    if (REVIEW / ".plate_version").exists() and (REVIEW / ".plate_version").read_text().strip() == PLATE_VERSION:
        return
    if empty_plate():
        comfy_wan.free()
        shutil.copy2(REVIEW / "style_anime.png", APPROVED / "style_anime.png")
        sheet()
        print("approved scene plate replaced")


def sheet():
    from PIL import Image
    files = [REVIEW / f"{w}_anime_{o}.png" for o in PAIRS for w in ("host", "cohost")] + [REVIEW / "style_anime.png"]
    ims = [Image.open(f).convert("RGB") for f in files if f.exists()]
    if not ims:
        return
    h = 520
    ims = [im.resize((max(1, int(im.width * h / im.height)), h)) for im in ims]
    cols, w = 6, max(im.width for im in ims)
    out = Image.new("RGB", (w * cols, h * ((len(ims) + cols - 1) // cols)), (30, 30, 30))
    for k, im in enumerate(ims):
        out.paste(im, ((k % cols) * w, (k // cols) * h))
    out.save(SHEET, quality=85)
    print(f"sheet {SHEET}")


def send():
    import requests
    topic = os.getenv("NTFY_TOPIC", "").strip()
    if not topic or not SHEET.exists():
        return
    try:
        requests.put(f"https://ntfy.sh/{topic}", data=SHEET.read_bytes(), timeout=60, headers={
            "Filename": SHEET.name, "Priority": "3", "Tags": "art",
            "Title": "New 3D anime hosts" + (" are live" if AUTO_APPROVE else " - approve?"),
            "Message": "Both hosts in 5 outfit pairs (pistols removed) plus the empty scene. " + (
                "Every new video uses them now. Reply here if one looks wrong." if AUTO_APPROVE else
                "Approve = every new video uses them from the next render."),
            "Actions": f"http, Approve anime hosts, https://ntfy.sh/{topic}-approve, method=POST, body=approve anime, clear=true",
        })
        print("sent the anime sheet to the phone")
    except Exception as e:  # noqa: BLE001
        print(f"couldn't send the sheet: {e}")


def phone_approved():
    import requests
    topic = os.getenv("NTFY_TOPIC", "").strip()
    if not topic or not SHEET.exists():
        return False
    try:
        r = requests.get(f"https://ntfy.sh/{topic}-approve/json", params={"poll": "1", "since": "all"}, timeout=15)
        for line in r.text.splitlines():
            m = json.loads(line)
            if "approve anime" in str(m.get("message", "")).lower() and m.get("time", 0) >= SHEET.stat().st_mtime - 60:
                return True
    except Exception:  # noqa: BLE001
        pass
    return False


def approve():
    APPROVED.mkdir(parents=True, exist_ok=True)
    n = 0
    for f in REVIEW.glob("*.png"):
        shutil.copy2(f, APPROVED / f.name)
        n += 1
    (APPROVED / ".anime_approved").write_text(f"approved v{VERSION}\n")
    print(f"approved {n} anime pictures -> {APPROVED}")


def check():
    mark = APPROVED / ".anime_approved"
    if mark.exists() and f"v{VERSION}" in mark.read_text():
        fix_plate()
        return
    made = REVIEW / ".version"
    if not (SHEET.exists() and made.exists() and made.read_text().strip() == VERSION):
        if any(SRC.glob("him_*.png")):
            print("new anime host sheets found - making the reference set")
            render()
            made.write_text(VERSION)
            if AUTO_APPROVE:
                approve()   # owner 2026-12-08: "get them all working right away" - the sheet is sent as a heads-up
            send()
    elif phone_approved():
        approve()


if __name__ == "__main__":
    {"render": render, "approve": approve, "sheet": sheet, "send": send, "check": check, "plate": fix_plate}[
        sys.argv[1] if len(sys.argv) > 1 else "check"]()
