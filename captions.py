"""Word-by-word animated captions, timed by Whisper to the real voice track.

The words on screen are always the SCRIPT's words (correct spelling, accents and slang like
"keloke"); Whisper only supplies WHEN each one is said. Script words Whisper missed get times
filled in between their neighbours. With no Whisper timings, the old even-spread captions are used.

Look: 1-3 words at a time, the word being said pops in the speaking host's colour (A gold,
B aqua), placed above the TikTok/Reels/Shorts buttons and caption area.
"""
import os
import re
from difflib import SequenceMatcher
from pathlib import Path

from speechcheck import tokens

WIDTH, HEIGHT = 1080, 1920
FONT = os.getenv("CAPTION_FONT", "Archivo Black")
SIZE = int(os.getenv("CAPTION_SIZE", "78"))
MARGIN_V = int(os.getenv("CAPTION_MARGIN_V", "560"))   # px from the bottom: clear of every app's UI
MAX_WORDS = int(os.getenv("CAPTION_WORDS", "3"))
# ASS colours are &HBBGGRR
HILITE = {"A": "&H002896FF&", "B": "&H00F0E040&"}       # A orange, B aqua
WHITE = "&H00FFFFFF&"
# Key words (the answers) stay bright yellow and bigger the whole time their group is on screen,
# so the word that matters pops even with the sound off. KEYWORD_POP=0 turns it off.
KEY = "&H0000FFFF&"                                       # yellow
KEY_SCALE = int(os.getenv("KEYWORD_SCALE", "125"))
KEYWORD_POP = os.getenv("KEYWORD_POP", "1") == "1"
STOP = set("""a an the of in on at to for and or but is are was were be it its this that these those with by from
as how what which who why when where your you our my his her their than then so do does did not no yes
el la los las un una unos unas de del en y o pero es son fue era ser al lo le les que cual cuál quien quién
por para con sin su sus mi tu muy más mas como cómo qué donde dónde cuando cuándo se ya""".split())


def _t(sec):
    sec = max(sec, 0.0)
    h, m = int(sec // 3600), int((sec % 3600) // 60)
    return f"{h}:{m:02d}:{sec % 60:05.2f}"


def script_words(lines):
    """[(speaker, word, is_line_end)] for every word in the dialogue."""
    out = []
    for spk, text in lines:
        ws = str(text).split()
        for j, w in enumerate(ws):
            out.append((spk, w, j == len(ws) - 1))
    return out


def align(lines, heard, total):
    """Give every script word a (start, end) using Whisper's words. Returns [(spk, word, s, e, line_end)]."""
    sw = script_words(lines)
    if not sw:
        return []
    a = ["".join(tokens(w)) for _, w, _ in sw]
    b = ["".join(tokens(h["w"])) for h in heard]
    times = [None] * len(sw)
    for blk in SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks():
        for k in range(blk.size):
            h = heard[blk.b + k]
            times[blk.a + k] = (float(h["s"]), float(h["e"]))
    # fill the gaps: spread unmatched words between the known times around them, by length
    i = 0
    while i < len(sw):
        if times[i] is not None:
            i += 1
            continue
        j = i
        while j < len(sw) and times[j] is None:
            j += 1
        start = times[i - 1][1] if i > 0 else 0.0
        end = times[j][0] if j < len(sw) else total
        if end <= start:
            end = start + 0.25 * (j - i)
        weights = [max(len(sw[k][1]), 2) for k in range(i, j)]
        t, tot = start, float(sum(weights))
        for k, wgt in zip(range(i, j), weights):
            d = (end - start) * wgt / tot
            times[k] = (t, t + d)
            t += d
        i = j
    return [(spk, w, s, e, end_) for (spk, w, end_), (s, e) in zip(sw, times)]


def groups(timed):
    """Split into on-screen groups of up to MAX_WORDS, never across a line or sentence end."""
    out, cur = [], []
    for item in timed:
        cur.append(item)
        spk, w, s, e, line_end = item
        if len(cur) >= MAX_WORDS or line_end or re.search(r"[.!?…]$", w):
            out.append(cur)
            cur = []
    if cur:
        out.append(cur)
    return out


def header():
    return (
        "[Script Info]\nScriptType: v4.00+\n"
        f"PlayResX: {WIDTH}\nPlayResY: {HEIGHT}\nWrapStyle: 2\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"Style: Word,{FONT},{SIZE},&H00FFFFFF,&H00FFFFFF,&H00101010,&H90000000,"
        f"0,0,0,0,100,100,1,0,1,7,3,2,70,70,{MARGIN_V},1\n\n"
        "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )


def keywords(cards):
    """Per script line, the key words to pop: the answer words ("A: Uranus") on the line that reveals the
    answer. Only there, so a common word like "city" isn't lit up all through the video."""
    out = []
    for c in cards or []:
        m = re.match(r"\s*A\s*[:\-]\s*(.+)", str(c or ""), re.I)
        out.append({t for t in tokens(m.group(1)) if (len(t) >= 3 or t.isdigit()) and t not in STOP} if m else set())
    return out


def _key_flags(lines, keys):
    """One True/False per script word (same order as script_words)."""
    flags = []
    for i, (_, text) in enumerate(lines):
        ks = keys[i] if i < len(keys) else set()
        flags += [bool(ks) and any(t in ks for t in tokens(w)) for w in str(text).split()]
    return flags


def _esc(w):
    return w.replace("{", "").replace("}", "").replace("\\", "").upper()


def build(lines, heard, total, out_ass: Path, keys=None):
    """Write the animated captions. Returns True if Whisper timings were used.
    keys: per-line word sets (from keywords()) shown big and yellow."""
    flags = _key_flags(lines, keys or []) if KEYWORD_POP else []
    timed = align(lines, heard or [], total)
    if not timed:
        return False
    ev = [header()]
    gs = groups(timed)
    pos = 0
    for gi, g in enumerate(gs):
        gk = [pos + m < len(flags) and flags[pos + m] for m in range(len(g))]
        pos += len(g)
        g_end = g[-1][3]
        nxt = gs[gi + 1][0][2] if gi + 1 < len(gs) else total
        hold = min(max(nxt, g_end), g_end + 0.35)           # stay up until the next group (short pauses only)
        for k, (spk, w, s, e, _) in enumerate(g):
            start = s if k else s - 0.04
            end = g[k + 1][2] if k + 1 < len(g) else hold
            if end <= start:
                end = start + 0.08
            parts = []
            for m, (_, w2, *_r) in enumerate(g):
                key = gk[m]
                base = KEY_SCALE if key else 100
                col = KEY if key else (HILITE.get(spk, HILITE["A"]) if m == k else WHITE)
                if m == k:
                    up, mid = round(base * 1.16), round(base * 1.08)
                    parts.append(r"{\c" + col + rf"\fscx{base}\fscy{base}\t(0,90,\fscx{up}\fscy{up})"
                                 rf"\t(90,180,\fscx{mid}\fscy{mid})}}" + _esc(w2) + r"{\c" + WHITE + r"\fscx100\fscy100}")
                elif key:
                    parts.append(r"{\c" + KEY + rf"\fscx{base}\fscy{base}}}" + _esc(w2) + r"{\c" + WHITE + r"\fscx100\fscy100}")
                else:
                    parts.append(_esc(w2))
            pop = r"{\fad(60,0)}" if k == 0 else ""
            ev.append(f"Dialogue: 0,{_t(start)},{_t(end)},Word,,0,0,0,,{pop}{' '.join(parts)}\n")
    out_ass.write_text("".join(ev), encoding="utf-8")
    return bool(heard)
