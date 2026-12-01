# Jarvis Daily Reel Automator

Generates 4 vertical YouTube Shorts per day (30-60s) and uploads them, run by GitHub Actions.

## How it works
1. Picks a topic from `topics.txt` (never repeating until the list is exhausted; history in `used_topics.txt`).
2. Writes a script with an LLM (Perplexity, then Groq, then Pollinations). Output is validated (9 scenes, 80-160 words) and retried.
3. Voiceover with Piper (espeak-ng fallback), stock footage from Pixabay, captions, rendered with ffmpeg.
4. Uploads to YouTube.

## Modes
- `REEL_MODE=story` (default): one topic split into 4 parts.
- `REEL_MODE=4_topics`: four different topics.

## Secrets (Settings > Secrets and variables > Actions)
`PERPLEXITY_API_KEY`, `GROQ_API_KEY`, `SHOCKED` (Pollinations key), `PIXABAY_API_KEY`, `YT_CLIENT_ID`, `YT_CLIENT_SECRET`, `YT_REFRESH_TOKEN`.

## Behaviour notes
- If the LLM fails, a generic fallback script is rendered but NOT uploaded unless `ALLOW_FALLBACK_UPLOAD=1`. The run is marked failed so you notice.
- Upload or render failures make the run fail.
- Videos are always saved as workflow artifacts (`daily-reels`).
- `YT_PRIVACY` defaults to `public` in the workflow; set `private` or `unlisted` to test.

## Run manually
Actions tab > Daily Reel > Run workflow.
