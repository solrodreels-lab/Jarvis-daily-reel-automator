"""OpenAI (paid, cheap): the dependable backup writer and fact-checker. Logs every outcome."""
import os

import requests

import limits


def chat(messages, max_tokens=8000):
    """Yield reply text from OpenAI (OPENAI_API_KEY). Logs every outcome so a bad key is visible."""
    key = os.environ.get("OPENAI_API_KEY", "").strip()
    if not key:
        if not limits.out("openai"):
            print("  OpenAI: no OPENAI_API_KEY in this run - skipped")
            limits.OUT.add("openai")
        return
    if limits.out("openai"):
        return
    models = [m.strip() for m in os.getenv("OPENAI_MODELS", "gpt-5-mini,gpt-4.1-mini,gpt-4o-mini").split(",") if m.strip()]
    for model in models:
        try:
            body = {"model": model, "messages": messages, "response_format": {"type": "json_object"}}
            if not model.startswith("gpt-5"):
                body["max_tokens"] = max_tokens
            r = requests.post("https://api.openai.com/v1/chat/completions", timeout=180,
                     headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"}, json=body)
            print(f"  OpenAI {model} -> HTTP {r.status_code}")
            if r.status_code == 200:
                text = (r.json()["choices"][0]["message"].get("content") or "").strip()
                if text:
                    yield text
                    return
                print("    OpenAI returned an empty reply")
            else:
                print(f"    detail: {r.text[:160]}")
                if r.status_code in (401, 403) or "credit" in r.text or "quota" in r.text:  # bad key / no credit
                    limits.OUT.add("openai")
                    print(f"  [limits] openai unavailable (HTTP {r.status_code}) - skipping it for the rest of this run")
                    return
                if r.status_code == 429:
                    limits.hit("openai", 429, r.text)
                    return
        except Exception as e:  # noqa: BLE001
            print(f"  OpenAI {model} error: {e}")
