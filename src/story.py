"""Writes an original short story script with an AI model (Anthropic or OpenAI)."""
import json
import os
import random
import re

import requests

from .util import log, retry

SYSTEM = """You are the head writer of a faceless short-form story channel (YouTube Shorts, Instagram Reels, TikTok).
You write ORIGINAL, vivid, emotionally gripping micro-stories meant to be narrated over stock footage.
Rules:
- Hook in the very first sentence (a strange statement, a question, or a moment of tension). No "Once upon a time", no greetings, no "Hey guys".
- Plain spoken English that sounds natural read aloud. Short sentences. No emojis, no stage directions, no sound effects in the narration.
- A clear ending: a twist, a reveal, or an emotional punch. Never "to be continued".
- Every story must feel distinct: fresh premise, specific concrete details, invented names and places.
- Advertiser friendly. Never include: {avoid}.
Return ONLY valid JSON, nothing else."""

USER = """Channel identity: {identity}
Language: {language}

Write ONE new story.
Genre: {genre}
Narration point of view: {narrator}
Length: {wmin}-{wmax} words of narration in total.

Do NOT reuse or closely resemble any of these previous stories:
{previous}

Split the narration into 5-8 scenes. For each scene give 2-3 SHORT, CONCRETE stock-footage search queries
(things a camera can film, e.g. "foggy forest road night", "old pocket watch close up", "woman looking out window rain").
Never use names, abstract ideas or text in the queries.

JSON format:
{{
  "title": "catchy title, max 70 characters, no hashtags, no clickbait in ALL CAPS",
  "premise": "one sentence summary of the story (for de-duplication)",
  "scenes": [
    {{"narration": "the sentences narrated during this scene", "queries": ["query 1", "query 2"]}}
  ],
  "description": "1-2 sentence teaser for the post description, no spoilers",
  "hashtags": ["story", "shorts", "..."]
}}"""


def _extract_json(text):
    text = text.strip()
    text = re.sub(r"^```(?:json)?", "", text).strip()
    text = re.sub(r"```$", "", text).strip()
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end == -1:
        raise ValueError("No JSON object in model reply")
    return json.loads(text[start:end + 1])


def _call_anthropic(model, system, user):
    r = requests.post(
        "https://api.anthropic.com/v1/messages",
        headers={
            "x-api-key": os.environ["ANTHROPIC_API_KEY"],
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        },
        json={
            "model": model,
            "max_tokens": 2000,
            "system": system,
            "messages": [{"role": "user", "content": user}],
        },
        timeout=120,
    )
    if r.status_code >= 400:
        raise RuntimeError(f"Anthropic API error {r.status_code}: {r.text[:500]}")
    data = r.json()
    return "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")


def _call_openai(model, system, user):
    r = requests.post(
        "https://api.openai.com/v1/chat/completions",
        headers={"Authorization": f"Bearer {os.environ['OPENAI_API_KEY']}"},
        json={
            "model": model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "response_format": {"type": "json_object"},
        },
        timeout=180,
    )
    if r.status_code >= 400:
        raise RuntimeError(f"OpenAI API error {r.status_code}: {r.text[:500]}")
    return r.json()["choices"][0]["message"]["content"]


def _validate(story, wmin, wmax):
    for key in ("title", "premise", "scenes", "description", "hashtags"):
        if key not in story:
            raise ValueError(f"Story JSON missing '{key}'")
    scenes = [s for s in story["scenes"] if s.get("narration", "").strip()]
    if not 3 <= len(scenes) <= 10:
        raise ValueError(f"Expected 5-8 scenes, got {len(scenes)}")
    for s in scenes:
        s["queries"] = [q for q in s.get("queries", []) if isinstance(q, str) and q.strip()][:3]
        if not s["queries"]:
            s["queries"] = ["cinematic landscape"]
    story["scenes"] = scenes
    words = sum(len(s["narration"].split()) for s in scenes)
    if words < wmin * 0.75 or words > wmax * 1.35:
        raise ValueError(f"Story length {words} words is outside {wmin}-{wmax}")
    story["title"] = story["title"].strip().strip('"')[:95]
    story["hashtags"] = [re.sub(r"[^\w]", "", h.lstrip("#")) for h in story["hashtags"] if h]
    return story


def write_story(cfg, history):
    w = cfg["writer"]
    recent_genres = [h.get("genre") for h in history.get("videos", [])[-3:]]
    genres = [g for g in w["genres"] if g not in recent_genres] or w["genres"]
    genre = random.choice(genres)
    narrator = random.choice(w["narrators"])
    previous = "\n".join(
        f"- {h['title']}: {h.get('premise', '')}" for h in history.get("videos", [])[-60:]
    ) or "(none yet)"

    system = SYSTEM.format(avoid="; ".join(w["avoid_topics"]))
    user = USER.format(
        identity=cfg["channel"]["identity"].strip(),
        language=cfg["channel"].get("language", "English"),
        genre=genre,
        narrator=narrator,
        wmin=w["words_min"],
        wmax=w["words_max"],
        previous=previous,
    )

    if os.environ.get("ANTHROPIC_API_KEY"):
        provider, call, model = "anthropic", _call_anthropic, w["anthropic_model"]
    elif os.environ.get("OPENAI_API_KEY"):
        provider, call, model = "openai", _call_openai, w["openai_model"]
    else:
        raise RuntimeError("Set ANTHROPIC_API_KEY or OPENAI_API_KEY")

    log(f"Writing story with {provider}/{model} | genre: {genre} | narrator: {narrator}")

    def attempt():
        story = _validate(_extract_json(call(model, system, user)), w["words_min"], w["words_max"])
        titles = {h["title"].lower() for h in history.get("videos", [])}
        if story["title"].lower() in titles:
            raise ValueError("Duplicate title, retrying")
        return story

    story = retry(attempt, tries=4, wait=5, what="story writing")
    story["genre"] = genre
    log(f"Story: {story['title']} ({sum(len(s['narration'].split()) for s in story['scenes'])} words)")
    return story
