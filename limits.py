"""Run-wide "out of quota" switch for the AI providers.

When a provider answers HTTP 429 (limit reached), it is skipped for the rest of this run
instead of being asked again dozens of times (which is what burned every free quota on
2026-12-04). Each script/topic/fact-check call checks here first.
"""
OUT = set()


def out(provider):
    return provider in OUT


def hit(provider, status, detail=""):
    """Record a response; returns True if the provider is now out for this run."""
    if status == 429 and provider not in OUT:
        OUT.add(provider)
        print(f"  [limits] {provider} is out of quota ({str(detail)[:80]}) - skipping it for the rest of this run")
    return provider in OUT
