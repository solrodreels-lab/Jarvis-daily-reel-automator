"""Builds animated word-by-word captions as an ASS subtitle file."""
import random
import re


def _ts(t):
    t = max(t, 0)
    h, rem = divmod(t, 3600)
    m, s = divmod(rem, 60)
    return f"{int(h)}:{int(m):02d}:{s:05.2f}"


def _clean(word):
    return re.sub(r"[{}\\]", "", word).strip()


def build_captions(cfg, story, path):
    v = cfg["video"]
    style = random.choice(v["caption_styles"])
    n = max(1, int(v.get("words_per_caption", 3)))
    W, H = v["width"], v["height"]

    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,{v.get('caption_font', 'DejaVu Sans')},{style['size']},{style['primary']},&H000000FF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,7,3,5,80,80,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = []
    offset = 0.0
    y = int(H * 0.62)
    for scene in story["scenes"]:
        words = [dict(w, word=_clean(w["word"])) for w in scene["words"] if _clean(w["word"])]
        for g in range(0, len(words), n):
            group = words[g:g + n]
            g_end = words[g + n]["start"] if g + n < len(words) else group[-1]["end"] + 0.25
            for k, w in enumerate(group):
                start = offset + w["start"]
                end = offset + (group[k + 1]["start"] if k + 1 < len(group) else g_end)
                if end - start < 0.05:
                    continue
                parts = []
                for j, other in enumerate(group):
                    txt = other["word"].upper()
                    if j == k:
                        parts.append(r"{\c" + style["highlight"].replace("&H00", "&H") + r"&\fscx108\fscy108}"
                                     + txt + r"{\r}")
                    else:
                        parts.append(txt)
                pop = r"{\pos(" + f"{W // 2},{y}" + r")\fad(0,0)}" if k else \
                      r"{\pos(" + f"{W // 2},{y}" + r")\t(0,80,\fscx105\fscy105)\t(80,160,\fscx100\fscy100)}"
                lines.append(f"Dialogue: 0,{_ts(start)},{_ts(end)},Cap,,0,0,0,,{pop}{' '.join(parts)}")
        offset += scene["duration"]

    with open(path, "w", encoding="utf-8") as f:
        f.write(header + "\n".join(lines) + "\n")
    return path
