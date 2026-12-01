# Jarvis Daily Reel Automator

Generates 4 vertical YouTube Shorts per day (60-70s, flat 2D cartoon look) and uploads them, run by GitHub Actions.

## How it works
1. Picks a topic from `topics.txt` (never repeating until the list is exhausted; history in `used_topics.txt`).
2. Writes a script with an LLM (Gemini, then Groq, then Pollinations). The script is 12 segments; each has a narration line and a cartoon image description. Output is validated (10-14 segments, 140-210 words) and retried.
3. Voiceover with Piper (espeak-ng fallback). Each segment gets screen time in proportion to its words, so the image matches what is being said.
4. One cartoon image per segment from Pollinations (Pixabay stock footage/photos as fallback), captions, rendered with ffmpeg.
5. Uploads to YouTube.

## Modes
- `REEL_MODE=story` (default): one topic split into 4 parts.
- `REEL_MODE=4_topics`: four different topics.

## Secrets (Settings > Secrets and variables > Actions)
`GEMINI_API_KEY`, `GROQ_API_KEY`, `SHOCKED` (Pollinations key), `PIXABAY_API_KEY`, `YT_CLIENT_ID`, `YT_CLIENT_SECRET`, `YT_REFRESH_TOKEN`.

## Optional environment variables
- `GEMINI_MODELS`, `GROQ_MODELS`: comma separated model names.
- `POLLINATIONS_IMAGE_MODEL`: image model (default `flux`).
- `YT_PRIVACY`: `public` (default in the workflow), `unlisted` or `private`.
- `ALLOW_FALLBACK_UPLOAD=1`: upload the generic fallback script if the LLM fails.

## Behaviour notes
- If the LLM fails, a generic fallback script is rendered but NOT uploaded unless `ALLOW_FALLBACK_UPLOAD=1`. The run is marked failed so you notice.
- If Pollinations images fail 3 times in a row, the rest of the run uses Pixabay.
- Upload or render failures make the run fail.
- Videos are always saved as workflow artifacts (`daily-reels`).
- YouTube limits uploads per channel per day. If uploads fail with `uploadLimitExceeded`, wait 24 hours or verify the channel.

## Run manually
Actions tab > Daily Reel > Run workflow.
