"""Voiceover: one audio file per scene, with word timings for captions.

Primary: edge-tts (free Microsoft neural voices).
Fallback: OpenAI TTS (only if OPENAI_API_KEY is set) with estimated word timings.
"""
import asyncio
import os
import random

import requests

from .util import log, probe_duration, retry, run


async def _edge_tts(text, voice, rate, out_path):
    import edge_tts

    try:
        comm = edge_tts.Communicate(text, voice, rate=rate, boundary="WordBoundary")
    except TypeError:  # older edge-tts versions have no 'boundary' argument
        comm = edge_tts.Communicate(text, voice, rate=rate)
    words = []
    with open(out_path, "wb") as f:
        async for chunk in comm.stream():
            if chunk["type"] == "audio":
                f.write(chunk["data"])
            elif chunk["type"] == "WordBoundary":
                start = chunk["offset"] / 1e7
                words.append({"word": chunk["text"], "start": start,
                              "end": start + chunk["duration"] / 1e7})
    return words


def _estimate_words(text, duration):
    """Spread words across the clip proportionally to their length."""
    tokens = text.split()
    weights = [len(t) + 2 for t in tokens]
    total = sum(weights)
    usable = max(duration - 0.2, 0.5)
    t, words = 0.05, []
    for tok, wgt in zip(tokens, weights):
        d = usable * wgt / total
        words.append({"word": tok, "start": t, "end": t + d})
        t += d
    return words


def _openai_tts(text, out_path):
    r = requests.post(
        "https://api.openai.com/v1/audio/speech",
        headers={"Authorization": f"Bearer {os.environ['OPENAI_API_KEY']}"},
        json={"model": "gpt-4o-mini-tts", "voice": random.choice(["onyx", "nova", "echo", "sage"]),
              "input": text, "response_format": "mp3"},
        timeout=120,
    )
    if r.status_code >= 400:
        raise RuntimeError(f"OpenAI TTS error {r.status_code}: {r.text[:300]}")
    with open(out_path, "wb") as f:
        f.write(r.content)


def make_voiceover(cfg, story, workdir):
    vcfg = cfg["voice"]
    voice = random.choice(vcfg["voices"])
    story["voice"] = voice
    log(f"Voice: {voice}")

    scene_audio = []
    for i, scene in enumerate(story["scenes"]):
        path = os.path.join(workdir, f"voice_{i:02d}.mp3")
        text = scene["narration"].strip()

        def edge():
            words = asyncio.run(_edge_tts(text, voice, vcfg.get("rate", "+0%"), path))
            if os.path.getsize(path) < 1000:
                raise RuntimeError("edge-tts returned empty audio")
            return words

        try:
            words = retry(edge, tries=3, wait=4, what=f"edge-tts scene {i + 1}")
            duration = probe_duration(path)
            if not words:
                words = _estimate_words(text, duration)
        except Exception:
            if not os.environ.get("OPENAI_API_KEY"):
                raise
            log("Falling back to OpenAI TTS")
            retry(lambda: _openai_tts(text, path), tries=3, wait=4, what="OpenAI TTS")
            duration = probe_duration(path)
            words = _estimate_words(text, duration)

        scene["audio"] = path
        scene["duration"] = duration + 0.12  # tiny breath between scenes
        scene["words"] = words
        scene_audio.append(path)

    # Join scene audio (with the small gap) into one track.
    full = os.path.join(workdir, "voice_full.m4a")
    inputs, filters = [], []
    for i, s in enumerate(story["scenes"]):
        inputs += ["-i", s["audio"]]
        filters.append(f"[{i}:a]aresample=44100,apad=pad_dur=0.12,atrim=0:{s['duration']:.3f}[a{i}]")
    concat = "".join(f"[a{i}]" for i in range(len(story["scenes"])))
    filters.append(f"{concat}concat=n={len(story['scenes'])}:v=0:a=1[out]")
    run(["ffmpeg", "-y", *inputs, "-filter_complex", ";".join(filters), "-map", "[out]",
         "-c:a", "aac", "-b:a", "192k", full])
    story["voice_track"] = full
    story["duration"] = sum(s["duration"] for s in story["scenes"])
    log(f"Voiceover: {story['duration']:.1f}s")
    return story
