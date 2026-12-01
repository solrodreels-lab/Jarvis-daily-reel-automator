def strip_citations(obj):
    """Remove Perplexity citation brackets like [1] or [2][4] from text."""
    if isinstance(obj, str):
        return re.sub(r"\s*\[\d+\]", "", obj).strip()
    if isinstance(obj, list):
        return [strip_citations(x) for x in obj]
    if isinstance(obj, dict):
        return {k: strip_citations(v) for k, v in obj.items()}
    return obj


def call_llm(system_prompt: str, user_prompt: str):
    # 1. Try Perplexity (live web search for richer, factual scripts)
    pplx_key = os.environ.get("PERPLEXITY_API_KEY", "").strip()
    if pplx_key:
        try:
            r = requests.post(
                "https://api.perplexity.ai/chat/completions",
                headers={
                    "Authorization": f"Bearer {pplx_key}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": "sonar",
                    "temperature": 0.7,
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                },
                timeout=90,
            )
            print(f"  Perplexity sonar → HTTP {r.status_code}")
            if r.status_code == 200:
                raw = r.json()["choices"][0]["message"]["content"]
                return strip_citations(parse_json_response(raw))
            print(f"    detail: {r.text[:140]}")
        except Exception as e:
            print(f"  Perplexity error: {e}")

    # 2. Fallback: Groq
    groq_key = os.environ.get("GROQ_API_KEY", "").strip()
    if groq_key:
        for model in ("llama-3.3-70b-versatile", "llama-3.1-8b-instant"):
            try:
                r = requests.post(
                    "https://api.groq.com/openai/v1/chat/completions",
                    headers={"Authorization": f"Bearer {groq_key}", "Content-Type": "application/json"},
                    json={
                        "model": model,
                        "temperature": 0.85,
                        "response_format": {"type": "json_object"},
                        "messages": [
                            {"role": "system", "content": system_prompt},
                            {"role": "user", "content": user_prompt},
                        ],
                    },
                    timeout=90,
                )
                print(f"  Groq {model} → HTTP {r.status_code}")
                if r.status_code == 200:
                    return parse_json_response(r.json()["choices"][0]["message"]["content"])
                print(f"    detail: {r.text[:140]}")
            except Exception as e:
                print(f"  Groq {model} error: {e}")

    # 3. Free backup: Pollinations Text API
    try:
        pol_key = os.environ.get("POLLINATIONS_API_KEY", "").strip()
        headers = {"Content-Type": "application/json"}
        if pol_key:
            headers["Authorization"] = f"Bearer {pol_key}"
        r = requests.post(
            "https://text.pollinations.ai/openai",
            headers=headers,
            json={
                "model": "openai",
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
            },
            timeout=90,
        )
        print(f"  Pollinations Text → HTTP {r.status_code}")
        if r.status_code == 200:
            return parse_json_response(r.json()["choices"][0]["message"]["content"])
    except Exception as e:
        print(f"  Pollinations Text error: {e}")

    return None
