"""FFmpeg toolkit: final quality check of every rendered video before it is queued or posted.

qc(path) measures the finished file and returns a list of problems:
  hard problems (the render is treated as failed, so the second try / reserve covers the slot):
    no video or audio stream, wrong size (must be 1080x1920), length outside 60-70 s,
    a silent or broken audio track
  soft problems (noted in the morning summary only):
    loudness more than 2 LU away from the target, frame rate not 30, long silent gaps
"""
import json
import re
import subprocess

TARGET_W, TARGET_H = 1080, 1920
MIN_SEC, MAX_SEC = 60.0, 70.0
# TikTok only pays for videos OVER 60 s: anything this short never goes to TikTok (a 43 s and a 60.0 s
# video slipped through in Dec 2026). Checked again right before posting, whatever made the file.
TIKTOK_MIN_SEC = 60.5


def probe(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
                         capture_output=True, text=True).stdout
    try:
        return json.loads(out)
    except json.JSONDecodeError:
        return {}


def duration(path):
    """Length of the file in seconds (0 if it can't be read)."""
    try:
        return float(probe(path).get("format", {}).get("duration", 0) or 0)
    except (TypeError, ValueError):
        return 0.0


def long_enough(path, min_sec=TIKTOK_MIN_SEC):
    return duration(path) >= min_sec


def loudness(path):
    """Integrated loudness (LUFS) and true peak of the audio, or (None, None)."""
    r = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-map", "0:a:0",
                        "-af", "loudnorm=print_format=json", "-f", "null", "-"], capture_output=True, text=True)
    m = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", r.stderr, re.S)
    if not m:
        return None, None
    d = json.loads(m.group(0))
    try:
        return float(d["input_i"]), float(d["input_tp"])
    except (KeyError, ValueError):
        return None, None


def silences(path, noise_db=-45, min_len=1.2):
    """[(start, end)] of silent stretches longer than min_len seconds."""
    r = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-map", "0:a:0",
                        "-af", f"silencedetect=n={noise_db}dB:d={min_len}", "-f", "null", "-"],
                       capture_output=True, text=True)
    starts = [float(x) for x in re.findall(r"silence_start: ([\d.]+)", r.stderr)]
    ends = [float(x) for x in re.findall(r"silence_end: ([\d.]+)", r.stderr)]
    return list(zip(starts, ends))


def qc(path, target_lufs=-26.0, min_sec=None, max_sec=None):
    """(hard_problems, soft_problems, facts) for a finished video."""
    lo, hi = (MIN_SEC if min_sec is None else min_sec), (MAX_SEC if max_sec is None else max_sec)
    info = probe(path)
    streams = info.get("streams", [])
    v = next((s for s in streams if s.get("codec_type") == "video"), None)
    a = next((s for s in streams if s.get("codec_type") == "audio"), None)
    hard, soft = [], []
    dur = float(info.get("format", {}).get("duration", 0) or 0)
    facts = {"seconds": round(dur, 1)}
    if not v:
        hard.append("no video stream")
    else:
        w, h = int(v.get("width", 0)), int(v.get("height", 0))
        facts["size"] = f"{w}x{h}"
        if (w, h) != (TARGET_W, TARGET_H):
            hard.append(f"size {w}x{h} (needs {TARGET_W}x{TARGET_H})")
        num, _, den = str(v.get("avg_frame_rate", "0/1")).partition("/")
        fps = float(num) / float(den or 1) if float(den or 1) else 0
        if abs(fps - 30) > 0.5:
            soft.append(f"{fps:.1f} fps (expected 30)")
    if not lo <= dur <= hi:
        hard.append(f"length {dur:.1f}s (needs {lo:.0f}-{hi:.0f}s)")
    if not a:
        hard.append("no audio stream")
    else:
        lufs, tp = loudness(path)
        facts["lufs"] = lufs
        if lufs is None or lufs < -50:
            hard.append("audio is silent or unreadable")
        elif abs(lufs - target_lufs) > 2:
            soft.append(f"loudness {lufs:.1f} LUFS (target {target_lufs:.0f})")
        gaps = [(s, e) for s, e in silences(path) if s > 1.0 and e < dur - 1.0]
        if gaps:
            soft.append(f"{len(gaps)} silent gap(s), longest {max(e - s for s, e in gaps):.1f}s")
    return hard, soft, facts
