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

## Episode formats (since 2026-12-08)
Half the days are **true-story episodes** of a numbered series ("Beat the System #N" / "Ganándole al sistema #N"):
one real, well-documented story of someone who beat a casino, a game show, a lottery or a company's system, told by
the two hosts (A tells it, B asks what the viewer is thinking). Modeled on a viral casino-cheat explainer Short:
a paradox hook in line 1, setup, the trick step by step, the twist, how it ended. Visuals show the story (the table
from above, close-ups of the key object, the story's people as original cartoon characters); the hosts appear only in
the first and last shots plus 1-2 reactions. Captions are bigger: 3 bold words at a time in the lower middle.
The other days stay question-hook quizzes. `tools/pc_day.sh` picks the format by date (`fmt_for`), so a 4-day cycle
is cartoon quiz, blocky quiz, cartoon story, blocky story. Stories come from `stories.txt` / `stories_es.txt`, in
order; when a list runs out, story days fall back to quizzes and a phone alert asks for more. Story scripts are
banked in `script_bank/<lang>_<style>_story/`. Run one by hand with `EPISODE_FORMAT=story`. Reserve videos are
always quizzes. Stories never give gambling tips or encourage betting.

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

## Animated scenes with Wan2.2 (optional, PC runner)
With `VIDEO_ENGINE=wan`, each scene's still image is animated into a short clip by Wan2.2 5B running in ComfyUI on the PC (RTX 5080), through a self-hosted GitHub Actions runner in WSL Ubuntu (label `wan`). Any failure, or ComfyUI being off, falls back to the still image for that scene, so a video is always produced.
- Code: `comfy_wan.py`. Settings: `COMFYUI_URL`, `WAN_MAX_SECONDS` (default 3), `WAN_STEPS` (20), `WAN_CLIP_TIMEOUT` (600).
- Cost on the RTX 5080: about 45 s of GPU per second of clip, so roughly 18 minutes per 12-scene Short at 3 s per scene.
- `DRY_RUN=1` renders without uploading or cross-posting.
- Test: Actions > "Wan2.2 test video (PC runner)" > Run workflow. The video is attached to the run.
- Runner setup: `tools/setup_wan_runner.sh <token>` inside WSL Ubuntu.

## Nightly PC schedule (pc-day.yml)
- One job a day on the PC runner (`tools/pc_day.sh`). It starts in the evening (9:30 PM and 11:30 PM Mountain crons, because GitHub can start scheduled runs hours late) and waits until exactly **1:00 AM Mountain**.
- It renders all of the day's 8 animated duo videos in posting order (Spanish 8 AM Eastern = 6 AM Mountain first), however long it takes (about 65 min each, so done around 9:40 AM). A single video that hangs for 2.5 hours is stopped so the rest still get made.
- As soon as the last video is finished it closes ComfyUI and VoiceStudio on Windows. Ubuntu and the runner stay on.
- A background poster posts every slot at its exact time from a separate copy of the repo. Once a video is posted (YouTube took it or Buffer accepted it) it is deleted from the PC; a video that went out nowhere stays in the queue for the next slot. Only animated videos are posted: if a slot's video isn't finished, the poster waits and posts it late. A slot is never skipped: if a render failed, that slot gets the quick still-image version.
- Every post (PC or backup) is written to `pc_slots.txt` first, so a slot never posts twice. `pc-post.yml` and the GitHub-hosted Daily Reel runs remain backups for days the PC job doesn't run.
- On the PC, `G:\Jarvis Wan2.2\autostart\Jarvis Night Mode.bat` gets everything ready for the night.
