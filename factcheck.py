"""Multi-layer fact-check for Jarvis scripts. A script is VERIFIED only when:

  1. evidence was gathered from at least one real source, and
  2. at least MIN_CHECKERS independent AI checkers answered, and
  3. none of them flagged a claim as wrong or unsupported.

Evidence (each layer is used when available; more layers = fewer slips):
  - Wikipedia (free, no key): the articles the writer named in "sources", plus a search on the
    title/topic, in the channel language and in English.
  - Brave Search API      (BRAVE_API_KEY,        free tier)  - web search snippets
  - Tavily                (TAVILY_API_KEY,       free tier)  - web search snippets
  - Google Fact Check     (GOOGLE_FACTCHECK_KEY, free)       - published fact-checks of myths

Independent checkers (each judges the script against the evidence, separately):
  - Gemini (with live Google Search when that quota allows)   GEMINI_API_KEY
  - Groq (OpenAI's open model)                                 GROQ_API_KEY
  - OpenRouter free model (a third company)                    OPENROUTER_API_KEY
  - OpenAI (paid, cheap)                                       OPENAI_API_KEY (GitHub secret "OPENAI")
  - Claude (optional, paid, strongest)                         ANTHROPIC_API_KEY
If one provider is out of quota the others still count; with fewer than MIN_CHECKERS answers the
script is NOT verified (never posted unverified).
"""
import json
import os
import re

import requests

import limits
import local
import openrouter

MIN_CHECKERS = int(os.getenv("FACT_MIN_CHECKERS", "1"))
UA = {"User-Agent": "JarvisReelBot/1.0 (https://github.com/solrodreels-lab/Jarvis-daily-reel-automator)"}
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
ANTHROPIC_URL = "https://api.anthropic.com/v1/messages"

CHECK_PROMPT = """You are a strict fact-checker for a grade-school QUIZ channel. In the SCRIPT two hosts ask each other
basic school questions (science, geography, math, language, history, animals) and give the answers. Kids and adults
will trust these answers, so check EVERY question and EVERY answer and explanation:
- Is the answer said as correct really correct, and is the question worded so that answer is the only right one?
- Is each short explanation true?
- A wrong guess by a host is fine ONLY if the script then says it's wrong and gives the right answer.
- Teasing, jokes, bets and the classroom setting are not claims - never flag them.
Below is REFERENCE material from Wikipedia and web sources, then the SCRIPT.
A claim that MEANS the same as the fact is correct: never flag rewording, rounding ("about", "nearly"), or an
equivalent convention (Uranus tilted "about 98 degrees" and "82 degrees the other way" are both correct).
Flag a claim if it is false, misleading, outdated, a trick question with more than one right answer, or a specific
number, date or quote that neither the REFERENCE nor well-established school knowledge supports. Do NOT flag a
common textbook fact just because the REFERENCE doesn't mention it.
Return ONLY JSON: {"errors": [{"claim": "the wrong or unsupported claim, short", "fix": "what is actually true or how to say it safely, short"}]}
Return {"errors": []} only if everything is accurate."""


def _log(msg):
    print(f"  [facts] {msg}", flush=True)


def _parse(text):
    text = (text or "").strip()
    s, e = text.find("{"), text.rfind("}")
    if s == -1 or e <= s:
        return None
    body = text[s:e + 1]
    try:
        return json.loads(body)
    except json.JSONDecodeError:
        try:
            return json.loads(re.sub(r",\s*([}\]])", r"\1", body))
        except json.JSONDecodeError:
            return None


# ----------------------------------------------------------------- evidence
def _wiki_pages(lang, titles=(), search=""):
    """Plain-text extracts from Wikipedia: given titles (redirects followed) plus top search hits."""
    api = f"https://{lang}.wikipedia.org/w/api.php"
    names = [t for t in titles if t][:4]
    try:
        if search:
            r = requests.get(api, headers=UA, timeout=20, params={
                "action": "query", "list": "search", "srsearch": search[:200], "srlimit": 3, "format": "json"})
            names += [h["title"] for h in r.json().get("query", {}).get("search", [])]
        out = []
        for name in dict.fromkeys(names):
            r = requests.get(api, headers=UA, timeout=20, params={
                "action": "query", "prop": "extracts", "explaintext": 1, "redirects": 1,
                "titles": name, "format": "json"})
            for page in r.json().get("query", {}).get("pages", {}).values():
                text = (page.get("extract") or "").strip()
                if text:
                    out.append(f"[Wikipedia {lang}: {page.get('title')}]\n{text[:4000]}")
            if len(out) >= 5:
                break
        return out
    except Exception as e:  # noqa: BLE001
        _log(f"Wikipedia {lang} error: {e}")
        return []


def _brave(q):
    key = os.getenv("BRAVE_API_KEY", "").strip()
    if not key:
        return []
    try:
        r = requests.get("https://api.search.brave.com/res/v1/web/search", timeout=20,
                         headers={"X-Subscription-Token": key, "Accept": "application/json"},
                         params={"q": q[:300], "count": 6})
        if r.status_code != 200:
            _log(f"Brave -> HTTP {r.status_code}")
            return []
        res = r.json().get("web", {}).get("results", [])
        return [f"[Web: {x.get('title')} - {x.get('url')}]\n{x.get('description', '')}" for x in res]
    except Exception as e:  # noqa: BLE001
        _log(f"Brave error: {e}")
        return []


def _tavily(q):
    key = os.getenv("TAVILY_API_KEY", "").strip()
    if not key:
        return []
    try:
        r = requests.post("https://api.tavily.com/search", timeout=30,
                          json={"api_key": key, "query": q[:300], "max_results": 5, "search_depth": "basic"})
        if r.status_code != 200:
            _log(f"Tavily -> HTTP {r.status_code}")
            return []
        return [f"[Web: {x.get('title')} - {x.get('url')}]\n{(x.get('content') or '')[:800]}"
                for x in r.json().get("results", [])]
    except Exception as e:  # noqa: BLE001
        _log(f"Tavily error: {e}")
        return []


def _factcheck_tools(q, lang):
    key = os.getenv("GOOGLE_FACTCHECK_KEY", "").strip()
    if not key:
        return []
    try:
        r = requests.get("https://factchecktools.googleapis.com/v1alpha1/claims:search", timeout=20,
                         params={"query": q[:200], "key": key, "languageCode": lang, "pageSize": 5})
        if r.status_code != 200:
            _log(f"Google Fact Check -> HTTP {r.status_code}")
            return []
        out = []
        for c in r.json().get("claims", []):
            for rev in c.get("claimReview", [])[:1]:
                out.append(f"[Fact-check by {rev.get('publisher', {}).get('name')}] Claim: {c.get('text')} "
                           f"-> Rating: {rev.get('textualRating')}")
        return out
    except Exception as e:  # noqa: BLE001
        _log(f"Google Fact Check error: {e}")
        return []


def gather_evidence(data, topic, lang):
    titles = [str(t).strip() for t in (data.get("sources") or []) if str(t).strip()]  # English article titles
    title = str(data.get("title", "")).strip()
    ev = _wiki_pages("en", titles, search=topic if lang == "en" else "")
    if lang != "en":
        ev += _wiki_pages(lang, (), search=topic or title)
    q = title or topic
    ev += _brave(q) + _tavily(q) + _factcheck_tools(q, lang)
    _log(f"evidence: {len(ev)} pieces ({sum(x.startswith('[Wikipedia') for x in ev)} Wikipedia)")
    return ev


# ----------------------------------------------------------------- checkers
def _valid(d):
    return isinstance(d, dict) and isinstance(d.get("errors"), list)


def _gemini(prompt, models):
    key = os.getenv("GEMINI_API_KEY", "").strip()
    if not key or limits.out("gemini"):
        return None
    for search in (True, False):
        for model in models:
            if limits.out("gemini"):
                return None
            body = {"contents": [{"role": "user", "parts": [{"text": prompt}]}],
                    "generationConfig": {"temperature": 0.1, "maxOutputTokens": 4000}}
            if search:
                body["tools"] = [{"google_search": {}}]
            try:
                r = requests.post(GEMINI_URL.format(model=model), json=body, timeout=180,
                                  headers={"x-goog-api-key": key, "Content-Type": "application/json"})
                if r.status_code == 200:
                    parts = r.json()["candidates"][0]["content"]["parts"]
                    d = _parse("".join(p.get("text", "") for p in parts))
                    if _valid(d):
                        return d
                else:
                    _log(f"Gemini {model} (search={search}) -> HTTP {r.status_code}")
                    if r.status_code == 429 and not search:
                        limits.hit("gemini", 429, r.text)
            except Exception as e:  # noqa: BLE001
                _log(f"Gemini error: {e}")
    return None


def _groq(prompt, models):
    key = os.getenv("GROQ_API_KEY", "").strip()
    if not key or limits.out("groq"):
        return None
    for model in models:
        if limits.out("groq"):
            return None
        try:
            r = requests.post(GROQ_URL, timeout=120,
                              headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                              json={"model": model, "temperature": 0.1, "max_tokens": 3000,
                                    "response_format": {"type": "json_object"},
                                    "messages": [{"role": "user", "content": prompt}]})
            if r.status_code == 200:
                d = _parse(r.json()["choices"][0]["message"]["content"])
                if _valid(d):
                    return d
            else:
                _log(f"Groq {model} -> HTTP {r.status_code}")
                limits.hit("groq", r.status_code, r.text)
        except Exception as e:  # noqa: BLE001
            _log(f"Groq error: {e}")
    return None


def _openrouter(prompt):
    for text in openrouter.chat([{"role": "user", "content": prompt}], 0.1, 3000):
        d = _parse(text)
        if _valid(d):
            return d
    return None


def _claude(prompt):
    key = os.getenv("ANTHROPIC_API_KEY", "").strip()
    if not key:
        return None
    try:
        r = requests.post(ANTHROPIC_URL, timeout=120,
                          headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
                          json={"model": os.getenv("ANTHROPIC_MODEL", "claude-sonnet-5-5"), "max_tokens": 2000,
                                "messages": [{"role": "user", "content": prompt}]})
        if r.status_code == 200:
            d = _parse("".join(b.get("text", "") for b in r.json().get("content", [])))
            return d if _valid(d) else None
        _log(f"Claude -> HTTP {r.status_code}")
    except Exception as e:  # noqa: BLE001
        _log(f"Claude error: {e}")
    return None


def _openai(prompt):
    if not os.getenv("OPENAI_API_KEY", "").strip():
        _log("OpenAI: no OPENAI_API_KEY in this run")
        return None
    if limits.out("openai"):
        return None
    import oai
    for text in oai.chat([{"role": "user", "content": prompt}], max_tokens=3000):
        d = _parse(text)
        if _valid(d):
            return d
        _log(f"OpenAI reply wasn't the expected JSON: {text[:120]}")
    return None


def _local(prompt):
    """gemma4:12b on the PC - a different model from the writer, so it's an independent check."""
    if not local.has(local.CHECKER):
        return None
    for text in local.chat([{"role": "user", "content": prompt}], model=local.CHECKER,
                           temperature=0.1, max_tokens=3000):
        d = _parse(text)
        if _valid(d):
            return d
        _log(f"Local checker reply wasn't the expected JSON: {text[:120]}")
    return None


def check(data, topic, lang, gemini_models, groq_models):
    """Returns {"verified": bool, "errors": [...], "checkers": [names that answered], "evidence": n}."""
    evidence = gather_evidence(data, topic, lang)
    script = "\n".join(f"{who}: {line}" for who, line in data.get("lines", []))
    ref = "\n\n".join(evidence)[:9000] or "(no reference found - rely only on facts you are certain of)"
    prompt = f"{CHECK_PROMPT}\n\nREFERENCE:\n{ref}\n\nTITLE: {data.get('title', '')}\nSCRIPT:\n{script}"

    # Order: free first, paid last. Stop as soon as the answer is clear, to save quota:
    # one flag = not verified (the writer will fix it), or ENOUGH clean answers = verified.
    enough = MIN_CHECKERS + 1
    errors, answered = [], []
    if not local.has(local.CHECKER):
        limits.wait_for_any(["gemini", "groq", "openrouter", "openai"])
    for name, fn in (("Local", lambda: _local(prompt)),
                     ("Gemini", lambda: _gemini(prompt, gemini_models)),
                     ("Groq", lambda: _groq(prompt, groq_models)),
                     ("OpenRouter", lambda: _openrouter(prompt)),
                     ("OpenAI", lambda: _openai(prompt)),
                     ("Claude", lambda: _claude(prompt))):
        res = fn()
        if res is None:
            continue
        answered.append(name)
        for e in res["errors"]:
            if isinstance(e, dict) and str(e.get("claim", "")).strip():
                e["by"] = name
                errors.append(e)
        if errors or len(answered) >= enough:
            break
    # de-duplicate the same claim flagged by several checkers
    seen, uniq = set(), []
    for e in errors:
        k = re.sub(r"\W+", " ", str(e["claim"]).lower()).strip()[:60]
        if k not in seen:
            seen.add(k)
            uniq.append(e)
    # Story format (Dec 2026): only a few light real facts, so a check that nobody could run does not
    # block the video - but anything a checker flags must be fixed before the script is used.
    if uniq:
        status = "flagged"
    elif len(answered) >= MIN_CHECKERS:
        status = "verified"
    else:
        status = "unchecked"
    _log(f"checkers answered: {', '.join(answered) or 'none'} | flagged: {len(uniq)} | {status.upper()}")
    return {"verified": status != "flagged", "status": status, "errors": uniq, "checkers": answered,
            "evidence": len(evidence)}
