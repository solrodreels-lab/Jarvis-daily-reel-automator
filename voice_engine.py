"""The hosts' dialogue: pick the voice engine, check every line with Whisper, say bad lines again.

Order (all free and local):
  1. Chatterbox (chatterbox_voice.py) for the languages in CHATTERBOX_LANGS (default Spanish)
  2. VoiceStudio (voicestudio.py): CosyVoice 3 clones, or the KittenTTS English presets
A whole video always uses ONE engine, so the hosts never change voice halfway through.

Audio check (needs the extras venv with faster-whisper): Whisper listens to each line; a line
whose words don't match the script well enough (LINE_MATCH_MIN, garbled or cut off) is said
again once with another seed, and the better take is kept. Lines still weak after that are
reported in the morning summary but don't hold the video.
"""
import subprocess
from pathlib import Path

import chatterbox_voice
import speechcheck
import voicestudio

GAP = voicestudio.GAP
LAST = {"engine": "", "weak": [], "checked": False}


def _say(engine, lines, indices, work, language, seed):
    if engine == "chatterbox":
        return chatterbox_voice.say(lines, indices, work, language, seed=seed)
    ok = set()
    for i in indices:
        spk, text = lines[i]
        print(f"  line {i + 1}/{len(lines)} [{spk}] {text[:60]}")
        if voicestudio.speak(text, spk, work / f"line_{i:02d}_raw.wav", language, seed=seed + i):
            ok.add(i)
        else:
            break  # VoiceStudio is down or refusing: no point trying the rest
    return ok


def _check(lines, indices, work, language):
    """{i: match 0-1} for the given lines (empty if Whisper isn't available)."""
    files = {i: work / f"line_{i:02d}_raw.wav" for i in indices}
    heard = speechcheck.transcribe(list(files.values()), language)
    if not heard:
        return {}
    return {i: speechcheck.match(lines[i][1], heard.get(str(f), [])) for i, f in files.items()}


def assemble(raws, out_wav: Path):
    """Trim each line's silence, add the same short gap after each, join. Returns each line's length."""
    parts, lengths = [], []
    for raw in raws:
        clean = raw.with_name(raw.name.replace("_raw", ""))
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(raw), "-af",
                        "aresample=48000,silenceremove=start_periods=1:start_threshold=-45dB,"
                        "areverse,silenceremove=start_periods=1:start_threshold=-45dB,areverse,"
                        f"apad=pad_dur={GAP}", "-ac", "1", "-ar", "48000", str(clean)], check=True)
        parts.append(clean)
        lengths.append(voicestudio._dur(clean))
    lst = out_wav.parent / "duo" / "list.txt"
    lst.write_text("".join(f"file '{p.resolve()}'\n" for p in parts), encoding="utf-8")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(lst),
                    "-c", "pcm_s16le", str(out_wav)], check=True)
    return lengths


def engines(language):
    out = []
    if chatterbox_voice.available(language):
        out.append("chatterbox")
    if voicestudio.available(language):
        out.append("voicestudio")
    return out


def dialogue(lines, out_wav: Path, language="en", seed=7):
    """lines: [(speaker, text)]. Writes one WAV; returns per-line lengths, or None if no engine could say it."""
    work = out_wav.parent / "duo"
    work.mkdir(parents=True, exist_ok=True)
    LAST.update(engine="", weak=[], checked=False)
    for engine in engines(language):
        for f in work.glob("line_*"):
            f.unlink()
        idx = list(range(len(lines)))
        ok = _say(engine, lines, idx, work, language, seed)
        if len(ok) < len(lines):
            print(f"  {engine}: {len(lines) - len(ok)} line(s) failed - trying the next voice engine")
            continue
        scores = _check(lines, idx, work, language)
        if scores:
            LAST["checked"] = True
            bad = [i for i, s in scores.items() if s < speechcheck.LINE_MATCH_MIN]
            if bad:
                print(f"  audio check: line(s) {[i + 1 for i in bad]} don't match the script - saying them again")
                keep = {i: (work / f"line_{i:02d}_raw.wav").read_bytes() for i in bad}
                again = _say(engine, lines, bad, work, language, seed + 100)
                rescored = _check(lines, [i for i in bad if i in again], work, language)
                for i in bad:
                    if rescored.get(i, -1) < scores[i]:      # the first take was better (or the retry failed)
                        (work / f"line_{i:02d}_raw.wav").write_bytes(keep[i])
                    else:
                        scores[i] = rescored[i]
                LAST["weak"] = [i + 1 for i in bad if scores[i] < speechcheck.LINE_MATCH_MIN]
                if LAST["weak"]:
                    print(f"  audio check: line(s) {LAST['weak']} still unclear after a second take")
            print(f"  audio check: lowest line match {min(scores.values()):.2f}")
        LAST["engine"] = chatterbox_voice.label() if engine == "chatterbox" else f"VoiceStudio {voicestudio.label(language)}"
        return assemble([work / f"line_{i:02d}_raw.wav" for i in idx], out_wav)
    return None
