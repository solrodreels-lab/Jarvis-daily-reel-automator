"""Monthly trending topics for Jarvis.

Once a month (or when unused trending topics run low) this asks Gemini, with live
Google Search, what is trending on short-form video right now and writes a fresh
list to trending.txt:

    niche|<topic>   trending inside the channel niche (mysteries, science, history, psychology)
    hot|<topic>     a wildcard from this month's hottest short-video niche

pick() then chooses ~75% niche / ~25% hot, preferring fresh trending topics over the
evergreen list in topics.txt. Everything passes a safety filter so the channel stays
monetizable and doesn't spread myths.
"""
import json
import os
import random
import re
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

import openrouter

LANG = os.getenv("LANGUAGE", "en").strip().lower() or "en"
TRENDING = Path("trending.txt" if LANG == "en" else f"trending_{LANG}.txt")
HOT_SHARE = 0.25          # 1 in 4 videos is a wildcard from the hottest niche
REFRESH_WHEN_BELOW = 8    # refresh early if fewer unused trending topics remain
NICHE = "unexplained mysteries, mind-blowing science and space, hidden history, and the psychology of human behavior"

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"

# Topics matching these are dropped: not monetizable, or high risk of misinformation.
# Each is matched at a word start (so "politic" also catches "politics", but "rich" won't catch "Richard").
BLOCKED = [
    r"invest", r"stocks?\b", r"crypto", r"bitcoin", r"money", r"get rich", r"side hustle", r"passive income",
    r"income\b", r"salary", r"budget", r"debt", r"loans?\b", r"trading\b", r"forex", r"millionaire", r"billionaire",
    r"diet\b", r"weight loss", r"cures?\b", r"supplement", r"medical", r"treatment", r"detox", r"vaccin",
    r"politic", r"election", r"president", r"senator", r"congress", r"trump", r"biden", r"war in\b",
    r"murder", r"killer", r"kidnap", r"abuse", r"suicide", r"shooting", r"terror", r"assault",
    r"celebrit", r"scandal", r"lawsuit", r"arrested", r"leaked", r"conspiracy", r"they don.t want you",
    r"government is hiding", r"cover.?up", r"nsfw", r"sex\b", r"sexual",
    # Spanish equivalents
    r"dinero", r"inversi", r"invertir", r"cripto", r"bolsa de valores", r"hacerte rico", r"ingresos",
    r"deuda", r"pr.stamo", r"millonari", r"dieta", r"bajar de peso", r"curar", r"cura\b", r"suplemento",
    r"tratamiento", r"vacuna", r"pol.tic", r"elecci", r"presidente", r"asesin", r"secuestr", r"abuso",
    r"suicid", r"tiroteo", r"terroris", r"famos", r"esc.ndalo", r"demanda judicial", r"conspiraci",
    r"encubrimiento", r"te ocultan", r"sexo", r"sexual",
]
_BLOCKED_RE = re.compile(r"\b(?:" + "|".join(BLOCKED) + ")", re.I)

AUDIENCE = {
    "en": "The audience is English-speaking (mainly the United States). Write every topic in English.",
    "es": ("The audience is Spanish-speaking viewers in Latin America (Mexico, Colombia, Argentina, Peru, Chile "
           "and the US Hispanic audience). Research trends in those countries and in Spanish-language "
           "YouTube/TikTok. Write every topic in natural Latin American Spanish with correct accents. "
           "Include some topics connected to Latin American history, places and nature."),
}

PROMPT = """Today is {today}. You plan topics for a faceless YouTube Shorts / TikTok / Instagram Reels
channel that posts 60-70 second explainer videos told with flat 2D cartoon visuals.
The channel niche is: {niche}.
{audience}

{research}

Return ONLY valid JSON, no markdown:
{{
  "hot_niche": "name of this month's hottest short-form niche (outside the channel niche if possible)",
  "niche_topics": ["30 specific video topics trending NOW inside the channel niche"],
  "hot_topics": ["10 specific video topics from the hot niche, adapted to a 60-second cartoon explainer"]
}}

Rules for every topic:
- One specific, curiosity-driven idea per line, 6-16 words, written like a video idea
  (e.g. "why the 3I/ATLAS comet is moving faster than expected"), not a broad category.
- Tie topics to what people are searching and watching this month (new discoveries, anniversaries,
  launches, viral questions, seasonal events), but every topic must be explainable with well-established facts.
- NEVER: financial or investing advice, money-making schemes, medical or diet advice, politics or elections,
  real crimes or victims, real living people's private lives or scandals, conspiracy theories, or claims
  presented as true that are actually myths or creepypasta.
- No duplicates of these existing topics: {existing}
"""

RESEARCH_SEARCH = """First use Google Search to research what is trending this month: rising YouTube Shorts and
TikTok topics, Google Trends breakouts, new science and space news, history anniversaries this month, and viral
curiosity questions. Base the topics on what you find."""

RESEARCH_NO_SEARCH = """Use your knowledge of seasonal interest for this time of year, recurring anniversaries and
evergreen viral curiosity questions."""


def _log(msg):
    print(f"  [topics] {msg}", flush=True)


def _month():
    return datetime.now(timezone.utc).strftime("%Y-%m")


def _norm(t):
    return re.sub(r"[^a-z0-9 ]", "", t.lower()).strip()


def safe(topic):
    return 15 <= len(topic) <= 140 and not _BLOCKED_RE.search(topic)


def read():
    """Returns (month, [(kind, topic), ...]) from trending.txt."""
    if not TRENDING.exists():
        return None, []
    month, items = None, []
    for line in TRENDING.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line.startswith("# month:"):
            month = line.split(":", 1)[1].strip()
        elif "|" in line and not line.startswith("#"):
            kind, topic = line.split("|", 1)
            if kind in ("niche", "hot") and topic.strip():
                items.append((kind, topic.strip()))
    return month, items


def _write(month, hot_niche, items):
    lines = [f"# month: {month}", f"# hot niche: {hot_niche}",
             "# Auto-generated by trending.py. Edit or delete lines freely.", ""]
    lines += [f"{k}|{t}" for k, t in items]
    TRENDING.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _parse(text):
    text = text.strip()
    s, e = text.find("{"), text.rfind("}")
    if s == -1 or e <= s:
        raise ValueError("no JSON in reply")
    body = text[s:e + 1]
    try:
        return json.loads(body)
    except json.JSONDecodeError:
        return json.loads(re.sub(r",\s*([}\]])", r"\1", body))


def _gemini(prompt, search, models):
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        return None
    for model in models:
        body = {"contents": [{"role": "user", "parts": [{"text": prompt}]}],
                "generationConfig": {"temperature": 1.0, "maxOutputTokens": 8000}}
        if search:
            body["tools"] = [{"google_search": {}}]
        try:
            r = requests.post(GEMINI_URL.format(model=model), json=body, timeout=180,
                              headers={"x-goog-api-key": key, "Content-Type": "application/json"})
            _log(f"Gemini {model} (search={search}) -> HTTP {r.status_code}")
            if r.status_code == 200:
                parts = r.json()["candidates"][0]["content"]["parts"]
                return _parse("".join(p.get("text", "") for p in parts))
            _log(f"  detail: {r.text[:160]}")
        except Exception as e:  # noqa: BLE001
            _log(f"Gemini {model} error: {e}")
    return None


def _groq(prompt, models):
    key = os.environ.get("GROQ_API_KEY", "").strip()
    if not key:
        return None
    for model in models:
        try:
            r = requests.post(GROQ_URL, timeout=120,
                              headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                              json={"model": model, "temperature": 0.9, "max_tokens": 6000,
                                    "response_format": {"type": "json_object"},
                                    "messages": [{"role": "user", "content": prompt}]})
            _log(f"Groq {model} -> HTTP {r.status_code}")
            if r.status_code == 200:
                return _parse(r.json()["choices"][0]["message"]["content"])
        except Exception as e:  # noqa: BLE001
            _log(f"Groq {model} error: {e}")
    return None


def refresh(existing, gemini_models, groq_models):
    """Generate this month's trending topics. Returns True if trending.txt was rewritten."""
    month = _month()
    today = datetime.now(timezone.utc).strftime("%B %d, %Y")
    seen = {_norm(t) for t in existing}
    sample = "; ".join(random.sample(list(existing), min(len(existing), 60))) or "none"

    res = None
    for search in (True, False):
        prompt = PROMPT.format(today=today, niche=NICHE, existing=sample, audience=AUDIENCE.get(LANG, AUDIENCE["en"]),
                               research=RESEARCH_SEARCH if search else RESEARCH_NO_SEARCH)
        res = _gemini(prompt, search, gemini_models)
        if res is None and not search:
            res = _groq(prompt, groq_models)
        if res is None and not search:
            for text in openrouter.chat([{"role": "user", "content": prompt}], 0.9, 6000):
                try:
                    res = _parse(text)
                except Exception as e:  # noqa: BLE001
                    _log(f"OpenRouter reply not usable: {e}")
                if res:
                    break
        if res:
            _log("researched with live Google Search" if search else "generated without live search")
            break
        time.sleep(2)
    if not res:
        _log("could not generate trending topics - using the evergreen list")
        return False

    items = []
    for kind, key in (("niche", "niche_topics"), ("hot", "hot_topics")):
        for t in res.get(key, []) or []:
            t = re.sub(r"\s+", " ", str(t)).strip().strip('"').rstrip(".")
            n = _norm(t)
            if t and n not in seen and safe(t):
                seen.add(n)
                items.append((kind, t))
    if len([i for i in items if i[0] == "niche"]) < 5:
        _log(f"only {len(items)} usable topics came back - keeping the old list")
        return False
    hot_niche = re.sub(r"\s+", " ", str(res.get("hot_niche", "unknown"))).strip()[:80]
    _write(month, hot_niche, items)
    _log(f"{month}: {sum(k == 'niche' for k, _ in items)} niche + "
         f"{sum(k == 'hot' for k, _ in items)} hot topics (hot niche: {hot_niche})")
    return True


def ensure_fresh(evergreen, used, gemini_models, groq_models):
    month, items = read()
    unused = [t for _, t in items if t not in used]
    if month == _month() and len(unused) >= REFRESH_WHEN_BELOW:
        return
    why = "new month" if month != _month() else f"only {len(unused)} unused left"
    _log(f"refreshing trending topics ({why})")
    refresh(set(evergreen) | used | {t for _, t in items}, gemini_models, groq_models)


def pick(n, evergreen, used):
    """Pick n topics: trending first (about 1 in 4 from the hot niche), evergreen as backup."""
    _, items = read()
    niche = [t for k, t in items if k == "niche" and t not in used]
    hot = [t for k, t in items if k == "hot" and t not in used]
    ever = [t for t in evergreen if t not in used]
    chosen = []
    for _ in range(n):
        want_hot = random.random() < HOT_SHARE
        for pool, label in ((hot, "hot") if want_hot else (niche, "niche"),
                            (niche, "niche") if want_hot else (hot, "hot"),
                            (ever, "evergreen")):
            pool = [t for t in pool if t not in chosen]
            if pool:
                t = random.choice(pool)
                chosen.append(t)
                _log(f"picked {label} topic: {t}")
                break
    return chosen
