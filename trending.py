"""Monthly topic list for Jarvis - one grade-school quiz topic per video, approved by the owner.

The channel premise: two Caribbean scientists argue about one weird science, nature, space or
history question, and the evidence settles who's right. Every topic is a question the two hosts
can take opposite sides on, with a clear, well-established answer.

Files (per language, "_es" suffix for Spanish):
    trending.txt        the ACTIVE list for this month (what pick() uses)
    trending_next.txt   a DRAFT for the coming month, made from the 24th, waiting for approval

Header lines in both:
    # month: 2027-01
    # status: draft | approved
    # generated: 2026-12-24

Approval: change "# status: draft" to "# status: approved" (on GitHub, or ask Claude). Lines can
be edited or deleted freely. A draft that nobody reviews is used anyway once it is GRACE_DAYS
old, so the channel never stalls - the owner gets a phone message either way.

Every list is checked before it is saved or used: blocked subjects (money, health advice,
politics, crime...), clickbait filler words, and too many questions opening the same way.
"""
import json
import os
import random
import re
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import requests

import notify
import openrouter

LANG = os.getenv("LANGUAGE", "en").strip().lower() or "en"
SUF = "" if LANG == "en" else f"_{LANG}"
TRENDING = Path(f"trending{SUF}.txt")
NEXT = Path(f"trending_next{SUF}.txt")
REPO_URL = "https://github.com/solrodreels-lab/Jarvis-daily-reel-automator/blob/main/"

VIDEOS_PER_DAY = int(os.getenv("VIDEOS_PER_DAY", "2"))
TOPICS_WANTED = 31 * VIDEOS_PER_DAY + 10   # a full month plus spares for edits and filter drops
TOPICS_MIN = 31 * VIDEOS_PER_DAY           # never save a list shorter than a month
DRAFT_FROM_DAY = 24                        # start next month's draft on this day
GRACE_DAYS = 3                             # an unreviewed draft is used after this many days

PREMISE = {
    "en": ("Two Caribbean scientists - a hyped Puerto Rican guy and a witty Dominican woman - quiz each other on basic "
           "grade-school knowledge ('could you pass 5th grade?') while the viewer plays along."),
    "es": ("Dos científicos caribeños - un boricua bien hyped y una dominicana bien ocurrente - se ponen a prueba con "
           "preguntas de primaria ('¿pasarías 5.º grado?') mientras el público juega con ellos."),
}
NICHE = ("elementary-school subjects: science (planets, weather, plants, animals, the human skeleton, matter), geography "
         "(continents, oceans, capitals, rivers, mountains), math (shapes, fractions, place value, measuring), language "
         "(grammar, spelling, word meanings), history (ancient civilizations, explorers, inventions) and art and music basics")

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"

# Subjects that are not monetizable, or that would be "AI personas giving expert advice" on
# health, money, law or politics (YouTube's inauthentic-content rules). Matched at a word start.
BLOCKED = [
    # money / finance
    r"invest", r"stocks?\b", r"crypto", r"bitcoin", r"money", r"get rich", r"side hustle", r"passive income",
    r"income\b", r"salary", r"budget", r"debt", r"loans?\b", r"trading\b", r"forex", r"millionaire", r"billionaire",
    # health advice and medical topics
    r"diet\b", r"weight loss", r"lose weight", r"cures?\b", r"supplement", r"medical", r"medicine", r"treatment",
    r"detox", r"vaccin", r"sick\b", r"illness", r"disease", r"symptom", r"immun", r"infection", r"virus",
    r"fatigue", r"depress", r"anxiety", r"pills?\b", r"doctor", r"healthier", r"heal\b", r"therapy",
    r"calorie", r"burn fat", r"metabolism", r"poison", r"toxic", r"your body", r"bones? repair",
    r"breast ?milk", r"babies", r"infant", r"mood\b", r"stomach acid",
    r"how to (?:fix|reset|cure|treat|beat|stop|prevent|heal|boost|improve|sleep)",
    # politics / law / crime / scandal / conspiracy
    r"politic", r"election", r"president", r"senator", r"congress", r"trump", r"biden", r"war in\b", r"lawyer",
    r"murder", r"killer", r"kidnap", r"abuse", r"suicide", r"shooting", r"terror", r"assault", r"crime",
    r"celebrit", r"scandal", r"lawsuit", r"arrested", r"leaked", r"conspiracy", r"they don.t want you",
    r"government is hiding", r"cover.?up", r"nsfw", r"sex\b", r"sexual",
    # Spanish equivalents
    r"dinero", r"inversi", r"invertir", r"cripto", r"bolsa de valores", r"hacerte rico", r"ingresos",
    r"deuda", r"pr.stamo", r"millonari", r"dieta", r"bajar de peso", r"adelgaz", r"curar", r"cura\b", r"suplemento",
    r"tratamiento", r"vacuna", r"enferm", r"s.ntoma", r"inmun", r"infecci", r"fatiga", r"depresi", r"ansiedad",
    r"medicin", r"medicament", r"pastilla", r"m.dico", r"doctor", r"terapia",
    r"calor.as", r"metabolismo", r"veneno", r"venenos", r"t.xic", r"tu cuerpo",
    r"leche materna", r"beb.s?\b", r"estado de .nimo", r"huesos .*sanan", r"sanan",
    r"antioxid", r"nutrient", r"vitamin",
    r"c.mo (?:curar|quitar|evitar|prevenir|mejorar|dormir)",
    r"pol.tic", r"elecci", r"presidente", r"abogad", r"asesin", r"secuestr", r"abuso", r"crimen",
    r"suicid", r"tiroteo", r"terroris", r"famos", r"esc.ndalo", r"demanda judicial", r"conspiraci",
    r"encubrimiento", r"te ocultan", r"sexo", r"sexual",
]
_BLOCKED_RE = re.compile(r"\b(?:" + "|".join(BLOCKED) + ")", re.I)

# Clickbait filler that makes every title sound the same (the "swap test" YouTube reviewers use).
FILLER = [
    r"terrifying", r"bizarre", r"secret", r"weird", r"strange", r"surprising", r"hidden", r"mysterious",
    r"incredible", r"fascinating", r"shocking", r"mind.?blowing", r"insane", r"creepy", r"eerie", r"unbelievable",
    r"aterrador", r"extra.o", r"secret[oa]", r"misterios", r"sorprendente", r"ocult[oa]", r"incre.ble",
    r"fascinante", r"impactante", r"rar[oa]s?\b", r"escalofriante", r"inquietante",
]
_FILLER_RE = re.compile(r"\b(?:" + "|".join(FILLER) + ")", re.I)
MAX_SAME_OPENER = 0.15   # at most 15% of the list may start with the same two words

AUDIENCE = {
    "en": "The audience is English-speaking (mainly the United States). Write every question in plain English, no slang.",
    "es": ("The audience is Spanish-speaking viewers in Latin America and the US Hispanic audience, with a Caribbean "
           "flavor. Write every question in natural Spanish with correct accents and ¿ ?. Include some questions "
           "connected to Latin American and Caribbean nature, places and history."),
}

PROMPT = """Today is {today}. You plan {count} videos for {month_name} for a YouTube Shorts / TikTok / Instagram Reels
channel. The whole channel is one premise:
  {premise}
Subjects: {niche}.
{audience}

{research}

Write {count} QUIZ TOPICS, one per video. Each is a narrow school subject the hosts can ask 2-3 questions about,
with the grade level in brackets, e.g. "Planets of the solar system [3rd-5th grade science]",
"Fractions with pizza slices [4th grade math]", "Rivers of South America [5th grade geography]". Each must be:
- Something every kid learns in elementary school, with clear textbook answers that never change.
- Interesting to grown-ups who forgot it: everyday things, animals, the sky, maps, famous inventions.
- 4-12 words before the brackets. Vary how they open: no first two words used for more than 1 in 8 topics.
- Plain and honest: NO filler words like terrifying, bizarre, secret, weird, strange, surprising, hidden,
  mysterious, shocking, mind-blowing (or their Spanish versions).
- About {month_name} where it fits naturally (winter, holidays, seasons), but most should be evergreen.

NEVER: money or investing, health/diet/medical advice or anything about fixing a body problem, politics, law,
real crimes or victims, real living people, conspiracy theories, or anything still debated by experts.
Do not repeat or closely rephrase any of these past topics: {existing}
{lessons}

Return ONLY valid JSON, no markdown:
{{"questions": ["topic [grade subject]", "..."]}}
"""

RESEARCH_SEARCH = """First use Google Search to see what people are curious about this month: science and space news,
nature events, anniversaries and seasonal questions. Use it for ideas, then write original questions."""
RESEARCH_NO_SEARCH = "Use seasonal interest for that month, anniversaries and evergreen curiosity questions."


def _log(msg):
    print(f"  [topics] {msg}", flush=True)


def _today():
    return datetime.now(timezone.utc).date()


def _month(d=None):
    return (d or _today()).strftime("%Y-%m")


def _next_month(d=None):
    d = d or _today()
    return (d.replace(day=1) + timedelta(days=32)).strftime("%Y-%m")


def _norm(t):
    return re.sub(r"[^a-z0-9áéíóúñü ]", "", t.lower()).strip()


def safe(topic):
    return 15 <= len(topic) <= 140 and not _BLOCKED_RE.search(topic) and not _FILLER_RE.search(topic)


def _opener(t):
    return " ".join(_norm(t).replace("¿", "").split()[:2])


def clean_list(topics, seen=()):
    """Drop unsafe, filler, duplicate and over-repeated-opener questions."""
    seen = {_norm(t) for t in seen}
    out, openers = [], {}
    cap = max(3, int(TOPICS_WANTED * MAX_SAME_OPENER))
    for t in topics:
        t = re.sub(r"\s+", " ", str(t)).strip().strip('"').strip()
        n = _norm(t)
        if not t or n in seen or not safe(t):
            continue
        o = _opener(t)
        if openers.get(o, 0) >= cap:
            continue
        openers[o] = openers.get(o, 0) + 1
        seen.add(n)
        out.append(t)
    return out


# ----------------------------------------------------------------- file format
def read(path=TRENDING):
    """Returns (header dict, [topics])."""
    head, items = {}, []
    if not path.exists():
        return head, items
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        m = re.match(r"#\s*(\w+):\s*(.*)", line)
        if m:
            head[m.group(1).lower()] = m.group(2).strip()
        elif line and not line.startswith("#"):
            items.append(line.split("|", 1)[1].strip() if re.match(r"^(niche|hot|q)\|", line) else line)
    return head, items


def write(path, month, status, items, generated=None):
    lines = [f"# month: {month}", f"# status: {status}", f"# generated: {generated or _today().isoformat()}",
             f"# {len(items)} quiz topics, one per video. Edit or delete lines freely.",
             "# To approve: tap Approve on the phone message, or change 'status: draft' to 'status: approved'.", ""]
    path.write_text("\n".join(lines + items) + "\n", encoding="utf-8")


# ----------------------------------------------------------------- generation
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
                "generationConfig": {"temperature": 1.0, "maxOutputTokens": 12000}}
        if search:
            body["tools"] = [{"google_search": {}}]
        try:
            r = requests.post(GEMINI_URL.format(model=model), json=body, timeout=240,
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
            r = requests.post(GROQ_URL, timeout=180,
                              headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                              json={"model": model, "temperature": 0.9, "max_tokens": 8000,
                                    "response_format": {"type": "json_object"},
                                    "messages": [{"role": "user", "content": prompt}]})
            _log(f"Groq {model} -> HTTP {r.status_code}")
            if r.status_code == 200:
                return _parse(r.json()["choices"][0]["message"]["content"])
        except Exception as e:  # noqa: BLE001
            _log(f"Groq {model} error: {e}")
    return None


def _ask(prompt_kw, gemini_models, groq_models):
    for search in (True, False):
        prompt = PROMPT.format(research=RESEARCH_SEARCH if search else RESEARCH_NO_SEARCH, **prompt_kw)
        res = _gemini(prompt, search, gemini_models)
        if res is None and not search:
            res = _groq(prompt, groq_models)
        if res is None and not search:
            for text in openrouter.chat([{"role": "user", "content": prompt}], 0.9, 8000):
                try:
                    res = _parse(text)
                except Exception as e:  # noqa: BLE001
                    _log(f"OpenRouter reply not usable: {e}")
                if res:
                    break
        if res:
            return [str(q) for q in (res.get("questions") or [])]
        time.sleep(2)
    return []


def _lessons():
    f = Path("insights/latest.md")
    if not f.exists():
        return ""
    m = re.search(r"^## Lessons\s*\n(.*?)(?=^## |\Z)", f.read_text(encoding="utf-8"), re.M | re.S)
    body = (m.group(1) if m else "").strip()
    return "" if not body or "No data yet" in body else body[:1200]


def generate(month, existing, gemini_models, groq_models):
    """A cleaned list of debate questions for `month`, or [] if it couldn't reach TOPICS_MIN."""
    month_name = datetime.strptime(month + "-01", "%Y-%m-%d").strftime("%B %Y")
    sample = "; ".join(random.sample(list(existing), min(len(existing), 80))) or "none"
    items = []
    for attempt in range(3):  # ask again for the shortfall if filters dropped too many
        need = TOPICS_WANTED - len(items)
        if need <= 0:
            break
        lessons = _lessons()
        got = _ask(dict(lessons=("What the channel's real analytics show so far (guidance only):\n" + lessons) if lessons else "",
                        today=_today().strftime("%B %d, %Y"), month_name=month_name, count=need + 8,
                        premise=PREMISE.get(LANG, PREMISE["en"]), niche=NICHE,
                        audience=AUDIENCE.get(LANG, AUDIENCE["en"]),
                        existing=sample + ("; " + "; ".join(items) if items else "")),
                   gemini_models, groq_models)
        items = clean_list(items + got, seen=existing)[:TOPICS_WANTED]
        _log(f"attempt {attempt + 1}: {len(items)} usable questions")
    return items if len(items) >= TOPICS_MIN else []


# ----------------------------------------------------------------- monthly cycle
def _usable(head):
    """A list can be used if approved, or if it's a draft older than GRACE_DAYS."""
    if head.get("status", "approved") == "approved":
        return True
    try:
        gen = date.fromisoformat(head.get("generated", ""))
    except ValueError:
        return True
    return (_today() - gen).days >= GRACE_DAYS


def remote_approval():
    """Approve the draft from the phone: the review message's Approve button posts "approve en" (or es / all)
    to the ntfy topic <NTFY_TOPIC>-approve. Checked on every run; never raises."""
    topic = os.getenv("NTFY_TOPIC", "").strip()
    nhead, nitems = read(NEXT)
    if not topic or not nitems or nhead.get("status") == "approved":
        return False
    try:
        r = requests.get(f"https://ntfy.sh/{topic}-approve/json", params={"poll": "1", "since": "all"}, timeout=15)
        gen = nhead.get("generated", "")
        for line in r.text.splitlines():
            try:
                m = json.loads(line)
            except ValueError:
                continue
            words = str(m.get("message", "")).lower().split()
            when = datetime.fromtimestamp(m.get("time", 0), timezone.utc).date().isoformat()
            if "approve" in words and (LANG in words or "all" in words) and when >= gen:
                write(NEXT, nhead.get("month", _month()), "approved", nitems, gen)
                _log(f"{nhead.get('month')} list approved from the phone")
                return True
    except Exception as e:  # noqa: BLE001
        _log(f"couldn't check phone approvals: {e}")
    return False


# Since 2026-12-06 the list is WEEKLY: every Sunday night a research task rewrites trending*.txt (top 50 niche
# topics of the week) and insights/playbook.md, and the list starts on its own. Monthly drafting is off.
WEEKLY = os.getenv("TOPICS_WEEKLY", "1") == "1"


def write_week(path, week, items):
    lines = [f"# week: {week}", f"# month: {_month()}", "# status: approved", f"# generated: {_today().isoformat()}",
             f"# {len(items)} topics for the week, researched from what's trending in the niche. Edit freely.", ""]
    path.write_text("\n".join(lines + items) + "\n", encoding="utf-8")


def ensure_fresh(evergreen, used, gemini_models, groq_models):
    """Keep this month's list active and next month's draft ready. Never raises."""
    if WEEKLY:
        return   # the Sunday-night research keeps the list fresh
    remote_approval()
    today, month, nxt = _today(), _month(), _next_month()
    head, items = read(TRENDING)
    nhead, nitems = read(NEXT)
    lang = LANG.upper()

    # 1. A draft for this month (made last month, or this month as a first run) -> promote when usable.
    if nhead.get("month") == month and nitems:
        if _usable(nhead):
            auto = nhead.get("status") != "approved"
            write(TRENDING, month, "approved", nitems, nhead.get("generated"))
            NEXT.unlink(missing_ok=True)
            _log(f"{month} list is now active ({len(nitems)} questions{', auto-approved' if auto else ''})")
            if auto:
                notify.send(f"{lang} topics auto-approved",
                            f"Nobody reviewed the {month} list within {GRACE_DAYS} days, so Jarvis started using it.",
                            tags="calendar")
            head, items = read(TRENDING)
        else:
            _log(f"{month} draft is waiting for approval - still using the old list for now")

    # 2. No list at all for this month and no draft -> make one now as a draft.
    if head.get("month") != month and nhead.get("month") != month:
        _make_draft(month, evergreen, used, items, gemini_models, groq_models)

    # 3. From the 24th, prepare next month's draft.
    if today.day >= DRAFT_FROM_DAY and nhead.get("month") != nxt and read(NEXT)[0].get("month") != nxt:
        _make_draft(nxt, evergreen, used, items, gemini_models, groq_models)


def _make_draft(month, evergreen, used, current, gemini_models, groq_models):
    _log(f"making the {month} topic draft")
    new = generate(month, set(evergreen) | set(used) | set(current), gemini_models, groq_models)
    if not new:
        _log("could not make a full month of questions - will try again on the next run")
        return
    write(NEXT, month, "draft", new)
    notify.send(f"{LANG.upper()} topics for {month} ready to review",
                f"{len(new)} questions. Approve within {GRACE_DAYS} days or they start automatically.",
                tags="memo", click=REPO_URL + NEXT.name)


# JC's curated topic bank (2026-12-11): topic_bank*.txt, picked at random (JC: "alternate/randomize"). Quiz topics
# come from it and from the weekly trending list at random: CURATED_SHARE is the chance a quiz topic is curated
# (0 = trending only, 1 = curated first until the bank runs out). The weekly research never touches the bank file.
CURATED = Path(f"topic_bank{SUF}.txt")
CURATED_SHARE = float(os.getenv("CURATED_SHARE", "0.5"))


def read_curated(path=CURATED):
    if not path.exists():
        return []
    return [l.strip() for l in path.read_text(encoding="utf-8").splitlines() if l.strip() and not l.startswith("#")]


def _curated_turn():
    """True when the next quiz topic should come from the curated bank: a coin flip weighted by CURATED_SHARE
    (JC asked for old and new topics mixed at random)."""
    return random.random() < CURATED_SHARE


def pick(n, evergreen, used):
    """n unused topics: JC's curated bank and this week's list in turns, then the evergreen list."""
    remote_approval()
    if read(NEXT)[0].get("status") == "approved" and read(NEXT)[0].get("month") == _month():
        nhead, nitems = read(NEXT)   # approved from the phone since the last run: start it now
        write(TRENDING, _month(), "approved", nitems, nhead.get("generated"))
        NEXT.unlink(missing_ok=True)
        _log(f"{_month()} list is now active ({len(nitems)} topics)")
    head, items = read(TRENDING)
    active = items if _usable(head) else []
    nhead, _ = read(NEXT)
    if nhead.get("month") == _month() and not _usable(nhead):
        active = []   # this month's new list is waiting for approval: the old list may be an old format

    fresh = [t for t in active if t not in used and safe(t)]
    ever = [t for t in evergreen if t not in used and safe(t)]
    curated = [t for t in read_curated() if t not in used and safe(t)]
    chosen = []
    for _ in range(n):
        order = [(fresh, "monthly"), (ever, "evergreen")]
        if curated:
            order.insert(0 if _curated_turn() else 1, (curated, "curated"))
        for pool, label in order:
            pool = [t for t in pool if t not in chosen]
            if pool:
                t = pool[0] if label == "monthly" else random.choice(pool)  # the weekly list runs in order
                chosen.append(t)
                _log(f"picked {label} topic: {t}")
                break
    return chosen


if __name__ == "__main__":
    # python trending.py draft [YYYY-MM]  - make a topic draft now (for review), no matter the date
    import sys
    if len(sys.argv) >= 2 and sys.argv[1] == "draft":
        import main as _m  # model lists and the evergreen file
        month = sys.argv[2] if len(sys.argv) > 2 else _month()
        gk = os.environ.get("GROQ_API_KEY", "").strip()
        _, cur = read(TRENDING)
        hist = Path(f"used_topics{SUF}.txt")
        used = set(hist.read_text(encoding="utf-8").splitlines()) if hist.exists() else set()
        _make_draft(month, _m.load_topics(), used, cur, _m.gemini_models(),
                    _m.groq_models(gk) if gk else _m.DEFAULT_GROQ_MODELS)
        print(NEXT.read_text(encoding="utf-8") if NEXT.exists() else "no draft made")
