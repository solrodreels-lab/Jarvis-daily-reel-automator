# Jarvis Daily Reel Automator

Generates 4 vertical Shorts per day (60-70s, flat 2D cartoon look) at 8 AM, 12 PM, 4 PM and 8 PM Mountain time, uploads them to YouTube, and cross-posts them to Instagram Reels and TikTok through Buffer (free plan). Run by GitHub Actions.

## How it works
1. Picks a topic. Once a month (or when they run low), `trending.py` asks Gemini with live Google Search what is trending on short-form video and writes ~40 fresh topics to `trending.txt`: about 3 in 4 videos use topics trending inside the channel niche (mysteries, science, history, psychology) and 1 in 4 is a wildcard from that month's hottest niche. A safety filter drops finance/medical advice, politics, real crimes and conspiracy topics. The evergreen `topics.txt` is the backup. Topics never repeat (history in `used_topics.txt`).
2. Writes a script with an LLM (Gemini, then Groq, then Pollinations). The script is 12 segments; each has a narration line and a cartoon image description. Output is validated (10-14 segments, 140-210 words) and retried.
3. Voiceover with Piper (espeak-ng fallback). Each segment gets screen time in proportion to its words, so the image matches what is being said.
4. One cartoon image per segment from Pollinations (Pixabay stock footage/photos as fallback), captions, rendered with ffmpeg.
5. Uploads to YouTube.
6. Cross-posts the same video to Instagram Reels and TikTok (`crosspost.py`, via Buffer's free plan; the video is hosted briefly in a public GitHub repo because Buffer needs a public link). A cross-post problem shows as a yellow warning on the run but never fails it or affects YouTube.

The voice speed is nudged automatically so every video lands between 60 and 70 seconds.

## Languages
The same code runs two sets of channels:
- **English** — `.github/workflows/daily-video.yml`, 8 AM / 12 PM / 4 PM / 8 PM Mountain. Files: `topics.txt`, `used_topics.txt`, `trending.txt`.
- **Spanish (Latin America)** — `.github/workflows/daily-video-es.yml` with `LANGUAGE=es`, 8 AM / 12 PM / 4 PM / 8 PM Eastern Time. Mexican Piper voices, Latin American trends, Spanish captions. Files: `topics_es.txt`, `used_topics_es.txt`, `trending_es.txt`. Skips itself until its accounts are set up.

Spanish secrets: `YT_REFRESH_TOKEN_ES`, `BUFFER_KEY_ES`, `BUFFER_INSTAGRAM_ID_ES`, `BUFFER_TIKTOK_ID_ES`, `POLLINATIONS_KEY_ES`. Everything else is shared.

## Modes
- `REEL_MODE=topics` (default): `VIDEOS_PER_RUN` standalone videos per run (default 1; the schedule runs twice a day).
- `REEL_MODE=story`: one topic split into 4 parts.

## Secrets (Settings > Secrets and variables > Actions)
`GEMINI_API_KEY`, `GROQ_API_KEY`, `SHOCKED` (Pollinations key), `PIXABAY_API_KEY`, `YT_CLIENT_ID`, `YT_CLIENT_SECRET`, `YT_REFRESH_TOKEN`,
`BUFFER_KEY` (Buffer API key), `BUFFER_INSTAGRAM_ID`, `BUFFER_TIKTOK_ID` (get the IDs with Actions > List Buffer channels),
`MEDIA_REPO` (public hosting repo, e.g. `solrodreels-lab/jarvis-media`), `MEDIA_TOKEN` (fine-grained token, Contents read/write on that repo).
Leave a Buffer channel ID unset to skip that platform.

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
