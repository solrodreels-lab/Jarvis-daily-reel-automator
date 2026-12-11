"""Quiz-show graphics on top of the Wan video: question cards, a 3-2-1 countdown, answer reveals,
"wrong!" stamps and the score - drawn locally with Pillow and laid over with FFmpeg (free).

The script writer marks segments with an optional "card":
    "Q: Which planet spins on its side?"   question card (stays up while the viewer thinks)
    "X: Mars"                               a host's wrong guess (red stamp)
    "A: Uranus"                             the answer reveal (green card with a check mark)
    "S: 2-1"                                the running score chip
The last 3 s before an answer get a 3-2-1 countdown (when there are 1.5 s or more of thinking time).
Scripts without cards (older bank scripts) simply get no graphics.

Real on-screen motion graphics are a "produced by people" signal: they help against YouTube's
templated/mass-produced (inauthentic content) judgement as well as with retention.
"""
import math
import os
import re
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

W = 1080
FONT = Path(__file__).resolve().parent / "assets" / "fonts" / "ArchivoBlack-Regular.ttf"
LABELS = {
    "en": {"Q": "QUESTION", "A": "ANSWER", "X": "NOPE!", "S": "SCORE", "H": "CHALLENGE", "B": "BONUS"},
    "es": {"Q": "PREGUNTA", "A": "RESPUESTA", "X": "¡NO!", "S": "MARCADOR", "H": "RETO", "B": "BONO"},
}
# Hook card: the episode's question (its title) is on screen from the very first frame, because most
# viewers decide to swipe in second 1 (ES YouTube lost 78% there). It stays until the first quiz card
# appears, at least HOOK_MIN and at most HOOK_MAX seconds.
HOOK_MIN, HOOK_MAX = 2.5, 6.0
COLORS = {"Q": (255, 196, 0), "A": (46, 204, 113), "X": (231, 76, 60), "S": (64, 224, 240)}
TOP = 230          # below every app's top bar
CARD_W = 900
MAX_Q_SECONDS = 24.0
COUNTDOWN_SECONDS = 3.0   # the 3-2-1 fills the last seconds before the answer


def _font(size):
    try:
        return ImageFont.truetype(str(FONT), size)
    except OSError:
        return ImageFont.truetype("DejaVuSans-Bold.ttf", size)


def _wrap(draw, text, font, width):
    words, lines, cur = text.split(), [], ""
    for w in words:
        t = f"{cur} {w}".strip()
        if draw.textlength(t, font=font) <= width or not cur:
            cur = t
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def parse(card):
    """'Q: text' -> ('Q', 'text'), or None."""
    m = re.match(r"\s*(Q|A|X|S|SCORE)\s*[:\-]\s*(.+)", str(card or ""), re.I)
    if not m:
        return None
    kind = m.group(1).upper()[0]
    text = re.sub(r"\s+", " ", m.group(2)).strip()[:90]
    return (kind, text) if text else None


def _panel(kind, text, label, extra=""):
    """A rounded card: coloured label tab, big text, optional check mark."""
    col = COLORS[kind]
    size = 62 if len(text) < 40 else 54
    font, lab = _font(size), _font(36)
    probe = ImageDraw.Draw(Image.new("RGBA", (10, 10)))
    pad = 44
    lines = _wrap(probe, text.upper() if kind != "Q" else text, font, CARD_W - 2 * pad - (90 if kind == "A" else 0))[:4]
    line_h = int(size * 1.22)
    h = 70 + pad + line_h * len(lines) + pad
    img = Image.new("RGBA", (CARD_W, h + 12), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([6, 40, CARD_W - 6, h + 6], radius=38, fill=(0, 0, 0, 90))               # shadow
    d.rounded_rectangle([0, 30, CARD_W - 12, h], radius=38, fill=(18, 18, 32, 235), outline=col + (255,), width=8)
    tab = f"{label}{(' ' + extra) if extra else ''}"
    tw = int(d.textlength(tab, font=lab)) + 60
    d.rounded_rectangle([40, 0, 40 + tw, 62], radius=26, fill=col + (255,))
    d.text((70, 8), tab, font=lab, fill=(18, 18, 32, 255))
    y = 30 + 44 + 10
    for ln in lines:
        d.text((pad, y), ln, font=font, fill=(255, 255, 255, 255))
        y += line_h
    if kind == "A":  # drawn check mark (fonts often lack the glyph)
        cx, cy = CARD_W - 12 - 80, 30 + (h - 30) // 2
        d.ellipse([cx - 46, cy - 46, cx + 46, cy + 46], fill=col + (255,))
        d.line([(cx - 22, cy + 2), (cx - 6, cy + 20), (cx + 24, cy - 18)], fill=(255, 255, 255, 255), width=12, joint="curve")
    return img


def _stamp(text):
    font = _font(84)
    probe = ImageDraw.Draw(Image.new("RGBA", (10, 10)))
    label = text.upper()
    tw = int(probe.textlength(label, font=font))
    img = Image.new("RGBA", (tw + 120, 170), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([6, 6, tw + 114, 164], radius=30, fill=COLORS["X"] + (240,), outline=(255, 255, 255, 255), width=8)
    d.text((60, 28), label, font=font, fill=(255, 255, 255, 255))
    return img.rotate(-6, expand=True, resample=Image.BICUBIC)


def _chip(text, label):
    font, lab = _font(52), _font(30)
    probe = ImageDraw.Draw(Image.new("RGBA", (10, 10)))
    tw = max(int(probe.textlength(text, font=font)), int(probe.textlength(label, font=lab))) + 70
    img = Image.new("RGBA", (tw, 150), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([0, 0, tw - 1, 149], radius=30, fill=(18, 18, 32, 230), outline=COLORS["S"] + (255,), width=6)
    d.text((35, 14), label, font=lab, fill=COLORS["S"] + (255,))
    d.text((35, 56), text, font=font, fill=(255, 255, 255, 255))
    return img


def _count(n):
    img = Image.new("RGBA", (190, 190), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse([5, 5, 185, 185], fill=(18, 18, 32, 235), outline=COLORS["Q"] + (255,), width=10)
    f = _font(110)
    tw = d.textlength(str(n), font=f)
    d.text(((190 - tw) / 2, 10), str(n), font=f, fill=(255, 255, 255, 255))
    return img


# Reveals (answer, wrong-guess stamp, score, 3-2-1) pop in: they grow from POP_FROM to a small overshoot and settle,
# like a game-show graphic; question cards slide down. POP_FROM=0 turns the pop off (plain fade + slide).
POP_FROM = float(os.getenv("CARD_POP_FROM", "0.6"))
POP_PEAK, POP_UP, POP_SETTLE = 1.08, 0.14, 0.14   # overshoot size, seconds to grow, seconds to settle
POP_ROOM = 1.10   # transparent room around a popping card so the overshoot never gets clipped


def _pop(img):
    if POP_FROM > 0:
        img.info["anim"] = "pop"
    return img


def plan(cards, starts, lengths, language="en", total=None, hook=None, bonus=None):
    """Turn per-segment cards into timed overlays: [(Image, x, y, start, end)].
    With hook (the title), a card shows it from frame 1 unless a quiz card already starts there.
    bonus = [first, last] segment of the bonus question that the YouTube/Instagram cut leaves out: its cards
    are labelled BONUS, aren't counted in "1/3", and never stay on screen past its last segment."""
    lab = LABELS.get(language, LABELS["en"])
    segs = [(parse(c), s, s + d) for c, s, d in zip(cards, starts, lengths)]
    total = total or (starts[-1] + lengths[-1] if starts else 0)
    in_bonus = (lambda i: bonus[0] <= i <= bonus[1]) if bonus else (lambda i: False)
    bonus_end = segs[bonus[1]][2] if bonus and bonus[1] < len(segs) else None
    n_q = sum(1 for i, (p, *_) in enumerate(segs) if p and p[0] == "Q" and not in_bonus(i))
    out, q_no = [], 0
    for i, (p, s, e) in enumerate(segs):
        if not p:
            continue
        kind, text = p
        if in_bonus(i):
            if kind in "QA":
                img = _panel(kind, text, lab["A"] if kind == "A" else lab["B"])
                out.append((img, (W - img.width) // 2, TOP, s, e if kind == "Q" else bonus_end))
            continue
        if kind == "Q":
            q_no += 1
            # stays up until this question's answer (or the next question), at most MAX_Q_SECONDS
            nxt = next((s2 for j, (p2, s2, _) in enumerate(segs[i + 1:], i + 1) if p2 and p2[0] in "AQ"
                        or in_bonus(j)), total)
            end = min(nxt, s + MAX_Q_SECONDS)
            img = _panel("Q", text, lab["Q"], f"{q_no}/{n_q}" if n_q > 1 else "")
            out.append((img, (W - img.width) // 2, TOP, s, end))
            # 3-2-1 while the viewer thinks: from the end of the question line to the answer
            ans = next((s2 for p2, s2, _ in segs[i + 1:] if p2 and p2[0] == "A"), None)
            if ans and ans - e >= 1.5 and ans <= end + 0.01:
                c0 = max(e, ans - COUNTDOWN_SECONDS)
                step = (ans - c0) / 3
                for k, num in enumerate((3, 2, 1)):
                    c = _pop(_count(num))
                    out.append((c, (W - c.width) // 2, TOP + img.height + 30, c0 + k * step, c0 + (k + 1) * step))
        elif kind == "A":
            img = _pop(_panel("A", text, lab["A"]))
            end = max(e, s + 2.5)
            if bonus and i < bonus[0]:
                end = min(end, segs[bonus[0]][1])  # never runs into the bonus (it would be cut mid-card)
            out.append((img, (W - img.width) // 2, TOP, s, end))
        elif kind == "X":
            img = _pop(_stamp(lab["X"] + " " + text if len(text) <= 14 else lab["X"]))
            out.append((img, (W - img.width) // 2, TOP + 330, s, min(e, s + 2.2)))
        elif kind == "S":
            img = _pop(_chip(text, lab["S"]))
            end = max(e, s + 2.5)
            if bonus and i < bonus[0]:
                end = min(end, segs[bonus[0]][1])
            out.append((img, W - img.width - 40, TOP + 10, s, end))
    hook = re.sub(r"\s+", " ", str(hook or "")).strip()[:90]
    if hook and not any(o[3] < 0.3 for o in out):
        first = min((o[3] for o in out), default=total or HOOK_MAX)
        end = min(max(first, HOOK_MIN), HOOK_MAX)
        img = _panel("Q", hook, lab["H"])
        # cards that would start under the hook wait until it is gone
        out = [(o[0], o[1], o[2], max(o[3], end), o[4]) if o[3] < end and o[1:3] == ((W - o[0].width) // 2, TOP) else o
               for o in out]
        out.insert(0, (img, (W - img.width) // 2, TOP, 0.0, end))
    return [o for o in out if o[4] - o[3] > 0.2]


def overlay_filter(overlays, workdir: Path, first_input=1):
    """Write the overlay PNGs; return (ffmpeg input args, filter_complex chain from [vin] to [vgfx])."""
    workdir.mkdir(parents=True, exist_ok=True)
    args, chain, prev = [], [], "vin"
    for k, (img, x, y, s, e) in enumerate(overlays):
        p = workdir / f"card_{k:02d}.png"
        pop = img.info.get("anim") == "pop" and s >= 0.05
        if pop:   # centre the card on a slightly bigger transparent canvas, so it can grow past its size
            cw, ch = math.ceil(img.width * POP_ROOM / 2) * 2, math.ceil(img.height * POP_ROOM / 2) * 2
            canvas = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
            canvas.paste(img, ((cw - img.width) // 2, (ch - img.height) // 2))
            x, y, img = x - (cw - img.width) // 2, y - (ch - img.height) // 2, canvas
        img.save(p)
        d = e - s
        args += ["-loop", "1", "-t", f"{d:.3f}", "-i", str(p)]
        n = first_input + k
        fade = min(0.22, d / 3)
        fade_in = "" if s < 0.05 else f"fade=t=in:st=0:d={fade:.2f}:alpha=1,"   # frame 1: fully visible at once
        grow = ""
        if pop:   # size (of the canvas) over the card's own time t: POP_FROM -> POP_PEAK -> 1, then steady
            f = (f"if(lt(t\\,{POP_UP})\\,{POP_FROM}+{POP_PEAK - POP_FROM:.3f}*t/{POP_UP}\\,"
                 f"if(lt(t\\,{POP_UP + POP_SETTLE:.2f})\\,{POP_PEAK}-{POP_PEAK - 1:.3f}*(t-{POP_UP})/{POP_SETTLE}\\,1))/{POP_ROOM}")
            grow = (f"scale=w='max(2\\,trunc(iw*{f}/2)*2)':h='max(2\\,trunc(ih*{f}/2)*2)':eval=frame,"
                    f"pad={img.width}:{img.height}:(ow-iw)/2:(oh-ih)/2:color=0x00000000:eval=frame,")
        chain.append(f"[{n}:v]format=rgba,{grow}{fade_in}"
                     f"fade=t=out:st={d - fade:.3f}:d={fade:.2f}:alpha=1,setpts=PTS-STARTPTS+{s:.3f}/TB[c{k}]")
        # question cards slide down 40 px into place while fading in; reveals pop in where they are
        slide = "" if s < 0.05 or pop else f"-40*max(0\\,1-(t-{s:.3f})/0.25)"
        chain.append(f"[{prev}][c{k}]overlay=x={x}:y='{y}{slide}':"
                     f"eof_action=pass:enable='between(t,{s:.3f},{e:.3f})'[o{k}]")
        prev = f"o{k}"
    chain.append(f"[{prev}]null[vgfx]")
    return args, chain
