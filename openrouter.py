"""OpenRouter backup text AI. Uses only free (":free") models, so it never costs money.

Needs the OPENROUTER_API_KEY secret. Override the model list with OPENROUTER_MODELS (comma-separated).
"""
import os

import requests

CHAT_URL = "https://openrouter.ai/api/v1/chat/completions"
MODELS_URL = "https://openrouter.ai/api/v1/models"
PREFERRED = ["deepseek/deepseek-chat-v3-0324:free", "meta-llama/llama-3.3-70b-instruct:free",
             "google/gemma-3-27b-it:free"]
_cache = None


def models():
    global _cache
    env = os.getenv("OPENROUTER_MODELS", "").strip()
    if env:
        return [m.strip() for m in env.split(",") if m.strip()]
    if _cache is None:
        _cache = PREFERRED
        try:  # free model names change often, so check what exists today
            data = requests.get(MODELS_URL, timeout=30).json()["data"]
            # free chat models only: skip tool-calling-only / tiny models that can't write JSON text
            live = [m["id"] for m in data if m["id"].endswith(":free") and "tool" not in m["id"].lower()
                    and "temperature" in (m.get("supported_parameters") or ["temperature"])
                    and (m.get("context_length") or 0) >= 32000]
            known = ("deepseek", "llama", "qwen", "gemma", "mistral", "gpt-oss", "glm", "kimi")
            live.sort(key=lambda i: (not any(k in i for k in known), -next(
                (m.get("context_length") or 0) for m in data if m["id"] == i)))
            _cache = [m for m in PREFERRED if m in live] or live[:3] or PREFERRED
        except Exception as e:  # noqa: BLE001
            print(f"  OpenRouter model list error: {e}")
    return _cache


def chat(messages, temperature=0.85, max_tokens=8000):
    """Yield the reply text from each free model that answers. Yields nothing without a key."""
    import limits
    key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    if not key or limits.out("openrouter"):
        return
    for model in models():
        if limits.out("openrouter"):
            return
        try:
            r = requests.post(CHAT_URL, timeout=150,
                              headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json",
                                       "X-Title": "Jarvis daily reel"},
                              json={"model": model, "temperature": temperature, "max_tokens": max_tokens,
                                    "messages": messages})
            print(f"  OpenRouter {model} -> HTTP {r.status_code}")
            if r.status_code == 200:
                text = (r.json()["choices"][0]["message"].get("content") or "").strip()
                if text:
                    yield text
            else:
                print(f"    detail: {r.text[:140]}")
                if "free-models-per-day" in r.text:  # account-wide daily cap: every free model is out
                    limits.hit("openrouter", 429, "free-models-per-day")
        except Exception as e:  # noqa: BLE001
            print(f"  OpenRouter {model} error: {e}")
