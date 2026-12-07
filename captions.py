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
HILITE = {"A": "&H0033CCFF&", "B": "&H00F0E040&"}       # A gold, B aqua
WHITE = "&H00FFFFFF&"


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


def _esc(w):
    return w.replace("{", "").replace("}", "").replace("\\", "").upper()


def build(lines, heard, total, out_ass: Path):
    """Write the animated captions. Returns True if Whisper timings were used."""
    timed = align(lines, heard or [], total)
    if not timed:
        return False
    ev = [header()]
    gs = groups(timed)
    for gi, g in enumerate(gs):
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
                if m == k:
                    parts.append(r"{\c" + HILITE.get(spk, HILITE["A"]) +
                                 r"\fscx100\fscy100\t(0,90,\fscx116\fscy116)\t(90,180,\fscx108\fscy108)}" +
                                 _esc(w2) + r"{\c" + WHITE + r"\fscx100\fscy100}")
                else:
                    parts.append(_esc(w2))
            pop = r"{\fad(60,0)}" if k == 0 else ""
            ev.append(f"Dialogue: 0,{_t(start)},{_t(end)},Word,,0,0,0,,{pop}{' '.join(parts)}\n")
    out_ass.write_text("".join(ev), encoding="utf-8")
    return bool(heard)
