"""Fill the script bank ahead of time (runs on GitHub's free runners, see script-bank.yml).

For one language and style (LANGUAGE, VIDEO_STYLE env), writes, scores and fact-checks scripts
until script_bank/<lang>_<style>/ holds BANK_TARGET of them, or the AI services run out.
The 1 AM render takes from the bank first (main.take_from_bank), so a night with every free
quota gone still has scripts. Usage: LANGUAGE=es VIDEO_STYLE=blocky DUO=1 [EPISODE_FORMAT=story | RESERVE=1] python tools/bank_scripts.py
"""
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import limits  # noqa: E402
import local  # noqa: E402
import main  # noqa: E402
import trending  # noqa: E402

MIN_BANK_SCORE = int(os.getenv("MIN_BANK_SCORE", "80"))  # banked scripts get posted: owner's bar is 80+
if main.RESERVE:   # RESERVE=1: spare-video scripts (timeless topics), kept to the reserve bar
    MIN_BANK_SCORE = min(MIN_BANK_SCORE, main.RESERVE_MIN)
TARGET = int(os.getenv("BANK_TARGET", "4"))   # 2 days of this language/style at 2 videos a day
MAX_NEW = int(os.getenv("BANK_MAX_NEW", "3"))  # cap per run, to spread the AI load over the day

d = main.bank_dir()
d.mkdir(parents=True, exist_ok=True)
have = len(list(d.glob("*.json")))
if main.planned_topics():   # week plan not written yet: only its own banked scripts count towards the target
    plan = {t for t, _ in main.week_plan()}
    have = sum(json.loads(f.read_text(encoding="utf-8")).get("topic") in plan for f in d.glob("*.json"))
print(f"bank {d}: {have}/{TARGET}")
made, tried = 0, set()
while have < TARGET and made < MAX_NEW:
    if not local.available() and not limits.wait_for_any(["gemini", "groq", "openrouter", "openai"]):
        print("every AI service is out of quota for now - the next run will continue")
        break
    try:
        if main.FORMAT == "story":
            raise RuntimeError("story episodes use stories.txt")
        trending.ensure_fresh(main.load_topics(), main.load_history(), main.gemini_models(), main.DEFAULT_GROQ_MODELS)
    except Exception as e:  # noqa: BLE001
        print(f"topic refresh skipped: {e}")
    planned = main.planned_topics(tried)
    if planned:
        topics = planned[:1]
    elif main.FORMAT == "story":
        topics = main.pick_story_topics(1, tried)
    elif main.RESERVE:
        topics = [t for t in main.pick_topics(1) if t not in main.bank_topics()][:1]
    else:
        topics = trending.pick(1, main.load_topics(), main.load_history())
    if not topics:
        print("no unused topic left")
        break
    tried.add(topics[0])
    res = main.write_and_score(topics[0])
    made += 1  # count attempts too, so a bad run stops
    if not res or not res.get("verified"):
        print(f"no usable script for: {topics[0]}")
        continue
    score = (res.get("virality") or {}).get("score")
    if score is None or score < MIN_BANK_SCORE:
        print(f"not banked - score {score} is under {MIN_BANK_SCORE}: {res.get('title')}")
        continue
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    slug = re.sub(r"[^a-z0-9]+", "-", topics[0].lower())[:40].strip("-")
    item = {"topic": topics[0], "written": stamp, "data": {k: v for k, v in res.items() if not k.startswith("_")}}
    (d / f"{stamp}_{slug}.json").write_text(json.dumps(item, ensure_ascii=False, indent=1), encoding="utf-8")
    have += 1
    v = res.get("virality") or {}
    print(f"banked ({have}/{TARGET}): {res.get('title')} | {v.get('score')}/100 | facts {res.get('fact_status')}")
