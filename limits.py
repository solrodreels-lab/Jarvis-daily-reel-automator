"""Run-wide "out of quota" switch for the AI providers.

HTTP 429 (limit reached) puts a provider on a short cooldown instead of asking it again
right away (asking dozens of times is what burned every free quota on 2026-12-04).
A per-day cap, or 3 limit hits in one run, takes it out for the rest of the run.
"""
import time

OUT = set()          # out for the rest of this run
_UNTIL = {}          # provider -> time its cooldown ends
_HITS = {}
COOLDOWN = 70        # seconds: per-minute limits (Groq, Gemini) reset within a minute
MAX_HITS = 3


def out(provider):
    return provider in OUT or _UNTIL.get(provider, 0) > time.time()


def hit(provider, status, detail=""):
    """Record a limit response. Returns True if the provider can't be used right now."""
    if status != 429:
        return out(provider)
    d = str(detail).lower()
    _HITS[provider] = _HITS.get(provider, 0) + 1
    daily = any(k in d for k in ("per-day", "per day", "perday", "daily", "no credits", "quota exceeded",
                                 "exceeded your current quota", "requests per day", "rpd"))
    if daily or _HITS[provider] >= MAX_HITS:
        if provider not in OUT:
            OUT.add(provider)
            print(f"  [limits] {provider} is out for this run ({d[:70]})")
    else:
        _UNTIL[provider] = time.time() + COOLDOWN
        print(f"  [limits] {provider} hit a short limit - pausing it {COOLDOWN}s")
    return True


def wait_for_any(providers, max_wait=COOLDOWN + 5):
    """If every provider is only cooling down (not out for the run), wait for the first one."""
    if any(not out(p) for p in providers):
        return True
    waits = [(_UNTIL.get(p, 0) - time.time()) for p in providers if p not in OUT]
    if not waits:
        return False
    w = max(0, min(waits))
    if w > max_wait:
        return False
    print(f"  [limits] all AI services are cooling down - waiting {int(w) + 1}s")
    time.sleep(w + 1)
    return True
