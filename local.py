"""Local AI on the PC (Ollama, F:\\AI models\\Ollama) - free, no daily limits.

Writer/judge: gpt-oss:20b. Fact checker: gemma4:12b (a different model, so the check is independent).
Only used where Ollama answers on 127.0.0.1:11434 (the PC runner); GitHub's runners skip it.
Models must be unloaded (unload_all) before ComfyUI/Wan needs the GPU.
"""
import os

import requests

URL = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434")
# English: gpt-oss writes, Gemma checks. Spanish: Gemma writes (gpt-oss's Spanish is weak), gpt-oss checks.
# The checker is always the OTHER model, so a script is never graded by the model that wrote it.
_ES = os.getenv("LANGUAGE", "en").lower().startswith("es")
WRITER = os.getenv("LOCAL_WRITER_ES" if _ES else "LOCAL_WRITER", "gemma4:12b" if _ES else "gpt-oss:20b")
CHECKER = os.getenv("LOCAL_CHECKER_ES" if _ES else "LOCAL_CHECKER", "gpt-oss:20b" if _ES else "gemma4:12b")
NUM_CTX = int(os.getenv("LOCAL_NUM_CTX", "16384"))
# Writer A/B test (2026-12-06): script drafts take turns between these writers (only the ones installed), and the
# best-scoring draft wins. Mistral Small 3.2 24B is the challenger for both languages.
WRITERS = [m.strip() for m in os.getenv("LOCAL_WRITERS_ES" if _ES else "LOCAL_WRITERS",
                                        f"{WRITER},mistral-small3.2:24b").split(",") if m.strip()]
ACTIVE = {"writer": None}   # set by main.write_and_score for each draft
_state = {}


def writers():
    """The A/B writers that are installed (the default writer always first)."""
    return [m for m in WRITERS if has(m)] or [WRITER]


def available():
    """True if Ollama is running and has the writer model (checked once per run)."""
    if os.getenv("LOCAL_LLM", "1") == "0":
        return False
    if "ok" not in _state:
        try:
            r = requests.get(f"{URL}/api/tags", timeout=4)
            names = {m.get("name", "") for m in r.json().get("models", [])}
            _state["models"] = names
            _state["ok"] = r.status_code == 200 and WRITER in names and CHECKER in names
            print(f"  [local] Ollama {'ready' if _state['ok'] else 'running but missing ' + WRITER}: {', '.join(sorted(names)) or 'no models'}")
        except Exception:  # noqa: BLE001
            _state["ok"] = False
    return _state["ok"]


def has(model):
    return available() and model in _state.get("models", set())


def chat(messages, model=None, temperature=0.8, max_tokens=8000, json_mode=True, schema=None):
    """Yield the reply text once (or nothing on failure)."""
    model = model or ACTIVE["writer"] or WRITER
    if not has(model):
        return
    body = {"model": model, "messages": messages, "stream": False, "keep_alive": "10m",
            "options": {"temperature": temperature, "num_predict": max_tokens, "num_ctx": NUM_CTX}}
    if schema:
        body["format"] = schema       # structured output: Ollama enforces the JSON shape
    elif json_mode:
        body["format"] = "json"
    if model.startswith("gpt-oss"):
        body["think"] = os.getenv("LOCAL_THINK", "low")   # gpt-oss always thinks; keep it short
    elif os.getenv("LOCAL_CHECKER_THINK", "0") != "1":
        body["think"] = False                             # gemma4 thinks by default - skip it, JSON only
    try:
        r = requests.post(f"{URL}/api/chat", json=body, timeout=600)
        print(f"  Local {model} -> HTTP {r.status_code}")
        if r.status_code == 200:
            text = (r.json().get("message", {}).get("content") or "").strip()
            if text:
                yield text
            else:
                print("    local model returned an empty reply")
        else:
            print(f"    detail: {r.text[:160]}")
    except Exception as e:  # noqa: BLE001
        print(f"  Local {model} error: {e}")


def unload_all():
    """Free the GPU for ComfyUI/Wan: unload every model Ollama has loaded."""
    try:
        r = requests.get(f"{URL}/api/ps", timeout=4)
        for m in r.json().get("models", []):
            requests.post(f"{URL}/api/generate", json={"model": m["name"], "keep_alive": 0}, timeout=60)
            print(f"  [local] unloaded {m['name']} to free the GPU")
    except Exception:  # noqa: BLE001
        pass


if __name__ == "__main__":
    import sys
    if sys.argv[1:] == ["unload"]:
        unload_all()
    else:
        print("ready" if available() else "not available")
