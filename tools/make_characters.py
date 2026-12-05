"""Re-render the two hosts from the owner's ORIGINAL character pictures (PC, ComfyUI Qwen Image Edit).

Originals (the owner's own designs):  G:\\Jarvis Wan2.2\\characters\\originals\\host.png and cohost.png
Output for review:                    G:\\Jarvis Wan2.2\\characters\\review\\
    host_<style>_<outfit>.png, cohost_<style>_<outfit>.png  (style = cartoon | blocky, 5 outfits)
    style_<style>.png                                       (character-free scene plate per style)
    sheet_<style>.jpg                                       (contact sheet sent to the phone)
After approval the review files are copied to characters\\approved\\, which main.py uses first.

    python tools/make_characters.py render      # make the review set (~15-20 min of GPU)
    python tools/make_characters.py approve     # review -> approved
    python tools/make_characters.py check       # nightly (pc_day.sh): render once if new originals, apply phone approval
"""
import os
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import comfy_wan  # noqa: E402
from main import WARDROBE  # noqa: E402

BASE = Path(os.getenv("CHAR_BASE", "/mnt/g/Jarvis Wan2.2/characters"))
ORIG, REVIEW, APPROVED = BASE / "originals", BASE / "review", BASE / "approved"

WHO = {
    "host": "the man",
    "cohost": "the woman",
}
LOOK = {
    "cartoon": ("Redraw this exact character as a clean flat 2D cartoon: bold clean outlines, flat vibrant colors, "
                "simple soft shading, like a modern animated TV show."),
    "blocky": ("Turn this exact character into a fully 3D-rendered blocky toy video-game avatar: a glossy plastic toy "
               "figure built from cubes and simple shapes, a square head with a simple printed face, block hands, "
               "rendered in 3D with real depth, soft studio lighting and soft shadows (not a flat drawing)."),
}
KEEP = ("Keep the identity exactly the same as the reference: the same face, skin tone, hair style, length and color, "
        "facial hair, jewelry and body type. Add nothing the reference doesn't have. ")
WHO_KEEP = {
    "host": ("He has NO glasses. JET-BLACK hair in exactly the same haircut in every picture: short on top, faded on "
             "the sides (never long, never brown). A thick full jet-black beard and a thick silver chain. "),
    "cohost": "She has long straight black hair, clear glasses and gold hoop earrings. ",
}
POSE = ("Full body, standing, facing the camera, friendly confident expression, plain light gray studio background, "
        "vertical 9:16, no text, no letters, no logos.")
PLATE = {
    "cartoon": "an empty bright cartoon science lab with a blank chalkboard, desks and glowing beakers",
    "blocky": "an empty bright blocky 3D toy-game science lab with a blank chalkboard, cube desks and glowing beakers",
}


def render():
    REVIEW.mkdir(parents=True, exist_ok=True)
    made = []
    for who in WHO:
        src = next((p for p in (ORIG / f"{who}.png", ORIG / f"{who}.jpg", ORIG / f"{who}.jpeg") if p.exists()), None)
        if not src:
            print(f"missing original: {ORIG / (who + '.png')}")
            continue
        for style in LOOK:
            for i, (outfit, clothes) in enumerate(WARDROBE.items()):
                out = REVIEW / f"{who}_{style}_{outfit}.png"
                tattoos = (" Keep his forearm tattoo sleeves: roll the sleeves up to the elbows wherever the outfit "
                           "allows so the tattoos show." if who == "host" else "")
                prompt = (f"{LOOK[style]} {KEEP}{WHO_KEEP[who]}Dress the character in {clothes}.{tattoos} "
                          f"Plain clothing: no logos, no flags, no agency patches, no brand marks. {POSE}")
                ok = comfy_wan.place_host(src, "", "", out, seed=1234 + i, prompt=prompt)
                print(f"{'ok ' if ok else 'FAILED'} {out.name}")
                if ok:
                    made.append(out)
    for style in LOOK:  # character-free scene plate in the new look, drawn from the new host picture
        ref = REVIEW / f"host_{style}_lab.png"
        if ref.exists():
            out = REVIEW / f"style_{style}.png"
            ok = comfy_wan.style_frame(ref, PLATE[style], "", out, seed=99)
            print(f"{'ok ' if ok else 'FAILED'} {out.name}")
    comfy_wan.free()
    sheets()
    return made


def sheets():
    from PIL import Image
    for style in LOOK:
        files = [REVIEW / f"{w}_{style}_{o}.png" for w in WHO for o in WARDROBE]
        files = [f for f in files if f.exists()] + [f for f in [REVIEW / f"style_{style}.png"] if f.exists()]
        if not files:
            continue
        h = 480
        ims = [Image.open(f).convert("RGB") for f in files]
        ims = [im.resize((max(1, int(im.width * h / im.height)), h)) for im in ims]
        cols = 6
        rows = (len(ims) + cols - 1) // cols
        w = max(im.width for im in ims)
        sheet = Image.new("RGB", (w * cols, h * rows), (30, 30, 30))
        for k, im in enumerate(ims):
            sheet.paste(im, ((k % cols) * w, (k // cols) * h))
        sheet.save(REVIEW / f"sheet_{style}.jpg", quality=85)
        print(f"sheet {REVIEW / f'sheet_{style}.jpg'}")


def send_sheets():
    """Contact sheets to the owner's phone (ntfy attachment) with an Approve button."""
    import requests
    topic = os.getenv("NTFY_TOPIC", "").strip()
    if not topic:
        return
    for style in LOOK:
        f = REVIEW / f"sheet_{style}.jpg"
        if not f.exists():
            continue
        try:
            requests.put(f"https://ntfy.sh/{topic}", data=f.read_bytes(), timeout=60, headers={
                "Filename": f.name, "Priority": "2", "Tags": "art",
                "Title": f"New {style} characters - approve?",
                "Message": f"Both hosts in all 5 outfits plus the empty scene, {style} style. Approve = used from the next night.",
                "Actions": f"http, Approve all characters, https://ntfy.sh/{topic}-approve, method=POST, body=approve characters, clear=true",
            })
            print(f"sent {f.name} to the phone")
        except Exception as e:  # noqa: BLE001
            print(f"couldn't send {f.name}: {e}")


def phone_approved():
    """True if 'approve characters' was posted to <NTFY_TOPIC>-approve after the review set was made."""
    import json
    import requests
    topic, sheet = os.getenv("NTFY_TOPIC", "").strip(), REVIEW / "sheet_cartoon.jpg"
    if not topic or not sheet.exists():
        return False
    try:
        r = requests.get(f"https://ntfy.sh/{topic}-approve/json", params={"poll": "1", "since": "all"}, timeout=15)
        for line in r.text.splitlines():
            m = json.loads(line)
            if "approve characters" in str(m.get("message", "")).lower() and m.get("time", 0) >= sheet.stat().st_mtime - 60:
                return True
    except Exception:  # noqa: BLE001
        pass
    return False


COHOST_DESIGN = ("Using this picture as the exact art-style and proportion reference, draw his CO-HOST, a new character: "
                 "a Dominican woman scientist in her early 30s with warm brown skin, long straight black hair past her "
                 "shoulders, clear rectangular glasses, gold hoop earrings and layered thin gold necklaces, a confident warm "
                 "smile. Same drawing style, same line weight, same head-to-body proportions and the same height scale as "
                 "the man, so they look like they belong in the same show. She wears the same white lab coat with the "
                 "atom-and-beaker pattern and black dripping-paint hem, a black top, black pants and black-and-white "
                 "high-top sneakers. The man is NOT in the picture. " + POSE)


def design_cohost():
    """No co-host original from the owner: design her from the host picture so both share one style."""
    host = ORIG / "host.png"
    out = ORIG / "cohost.png"
    ok = comfy_wan.place_host(host, "", "", out, seed=777, prompt=COHOST_DESIGN)
    print(f"{'designed' if ok else 'FAILED to design'} {out}")
    return ok


HOST_FROM_PHOTOS = ("Picture 1 and picture 2 are photos of a real man; picture 3 is a cartoon character drawing. Draw "
                    "the man from the photos as a cartoon character in EXACTLY the art style of picture 3 (same outlines, "
                    "colors, shading and proportions). Capture his likeness: his face shape, his short dark hair faded on "
                    "the sides in jet-black, his thick full jet-black beard, his light tan skin, his heavyset build, a thick silver chain "
                    "necklace and his tattoo sleeves on both forearms, drawn clearly. Eyes open, looking at the camera with a friendly "
                    "confident smile; both hands empty, holding nothing. Dress him in the outfit from picture 3 (the "
                    "white lab coat with the atom-and-beaker pattern and black dripping-paint hem, sleeves rolled up to the "
                    "elbows so his forearm tattoos show, black shirt, black pants, black-and-white high-top sneakers). " + POSE)


def host_from_photos():
    """The owner gave real photos for the host: turn them into the cartoon host original (old one kept)."""
    photos = sorted(ORIG.glob("host_photo*.png"))
    host = ORIG / "host.png"
    if not photos or (ORIG / ".host_from_photos").exists() or not host.exists():
        return False
    old = ORIG / "host_old.png"
    if not old.exists():
        shutil.copy2(host, old)
    out = ORIG / "host_new.png"
    second = photos[2] if len(photos) > 2 else photos[-1]   # photo 2 is a selfie with closed eyes
    if comfy_wan.edit([photos[0], second, old], HOST_FROM_PHOTOS, out, seed=4243):
        shutil.copy2(out, host)
        (ORIG / ".host_from_photos").write_text("host.png made from host_photo*.png\n")
        for f in (REVIEW / "sheet_cartoon.jpg", REVIEW / "sheet_blocky.jpg"):
            f.unlink(missing_ok=True)   # the review set must be rendered again from the new host
        print("new host original made from the photos")
        return True
    print("FAILED to make the host from the photos")
    return False


def check():
    """Run by the PC each night: render once when the originals arrive, apply a phone approval."""
    host_from_photos()
    if (ORIG / "host.png").exists() and not any((ORIG / f"cohost{e}").exists() for e in (".png", ".jpg", ".jpeg")):
        design_cohost()
    have_orig = any((ORIG / f"cohost{e}").exists() for e in (".png", ".jpg", ".jpeg"))
    if have_orig and not (REVIEW / "sheet_cartoon.jpg").exists():
        print("new character originals found - rendering the review set")
        render()
        send_sheets()
    elif phone_approved() and not (APPROVED / ".from_review").exists():
        approve()
        (APPROVED / ".from_review").write_text("approved from the phone\n")


def approve():
    APPROVED.mkdir(parents=True, exist_ok=True)
    n = 0
    for f in REVIEW.glob("*.png"):
        if f.name.startswith("style_"):
            continue   # the scene plates still show the host; the empty plates in assets/ stay in use
        shutil.copy2(f, APPROVED / f.name)
        n += 1
    print(f"approved {n} pictures -> {APPROVED}")


if __name__ == "__main__":
    {"render": render, "approve": approve, "sheets": sheets, "send": send_sheets,
     "check": check}[sys.argv[1] if len(sys.argv) > 1 else "check"]()
