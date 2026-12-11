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

**Curated topics and the history series (JC, 2026-12-11).** `topic_bank.txt` / `topic_bank_es.txt` hold JC's own quiz
topics (mind tricks, what-if science, everyday design, myth vs reality, word origins). A quiz topic comes from this
bank or from the weekly trending list by a weighted coin flip (`CURATED_SHARE`, default 0.5), picked at random from the
bank and never repeated. The `[tag]` at the end of a line sets the episode shape and angle (`main.CATEGORY_ANGLES`); the
writer never sees the tag. Story lines ending in `[history]` / `[historia]` are a second series, "Forgotten History" /
"Historia olvidada" (own episode numbers), told in the same explainer style; the rest stay "Beat the System". With the
fact-checker off, both the curated topics and the stories carry an accuracy rule: Wikipedia's version only, no unsure
numbers, legends said out loud as legends.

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

## Free upgrades (2026-12-07)
All local and free; each one switches itself off (old behaviour) when its tools aren't installed.
Install once inside Ubuntu on the PC: `bash tools/setup_extras.sh` (own venv at `~/jarvis-extras`).
- **Chatterbox voices** (`chatterbox_voice.py`, MIT): Spanish lines cloned from `voice/pr.wav` and `dr.wav`,
  with the Latin-American Spanish finetune when present. `CHATTERBOX_LANGS` (default `es`; English keeps the
  KittenTTS presets). VoiceStudio stays as the fallback; one engine per video.
- **Audio check** (`voice_engine.py` + `speechcheck.py`, Whisper): every line is transcribed; a line that doesn't
  match the script (`LINE_MATCH_MIN` 0.6) is said again once and the better take kept. Still-unclear lines are
  listed in the morning summary.
- **Word-timed captions** (`captions.py`): the script's words, timed by Whisper on the final voice track; the word
  being said pops in the speaker's colour (A gold, B aqua). Font: Archivo Black (OFL, `assets/fonts`).
- **Quiz graphics** (`quiz_cards.py`): the writer tags lines with `card` ("Q: ...", "A: ...", "X: ...", "S: ...");
  question cards, a 3-2-1 before each answer, green answer reveal, red wrong-guess stamp, score chip.
  `QUIZ_CARDS=0` turns them off.
- **Final quality check** (`fftools.py`): size, length (60-70 s), audio present, loudness, silent gaps. A broken
  file fails the render (second try / reserve covers the slot); small issues go in the summary.
- **Weekly trend study** (`tools/trend_study.py`, yt-dlp + Whisper): Sunday night, the opening lines of the week's
  most-viewed niche Shorts go to `insights/trend_hooks.md` and into the writers' playbook. Study only: audio is
  deleted after transcription, nothing is reposted, writers copy the pattern, never the words.
- Paid tools (Higgsfield/Kling/Seedance) are deliberately NOT wired in: last resort only, by the owner's call.

## Hook card and key-word captions (2026-12-07)
- The episode's title is on screen as a "CHALLENGE" / "RETO" card from the very first frame (no fade-in), until the first quiz card (2.5-6 s). `HOOK_CARD=0` turns it off.
- On the line that reveals an answer ("A:" card), the answer words are shown bigger and in yellow in the captions. Host A's spoken-word colour moved from gold to orange so the yellow stands out. `KEYWORD_POP=0` off, `KEYWORD_SCALE` (default 125).

## Length by platform and the quiz series (2026-12-08)
- Quiz scripts carry a self-contained **bonus question** in segments 10-11. After the render, `make_short_cut`
  removes it: YouTube and Instagram get the ~50-55 s cut, TikTok keeps the full ~62-66 s video (TikTok only pays
  over 60 s). The cut is stored next to the queued video as `<stem>.short`. No clean bonus block, or a cut outside
  48-58 s, means the full video goes everywhere. OFF by default since the owner keeps one length everywhere
  (2026-12-08); `LENGTH_SPLIT=1` turns it back on. Stories and reserves are one length.
- Quizzes are a numbered series: titles end in " | Science Duel #N" / " | Duelo de Ciencia #N" (`QUIZ_SERIES_*`,
  counted from `QUIZ_SERIES_FROM`). Reserve videos stay unnumbered. The running score is on screen ("S:" card
  after each scored answer).
- Quizzes in both languages open on the question alone, 8 words or fewer (`OPENER_LANGS` default `es,en`, `OPENER_MAX_WORDS`).
- The first shot always has a host on screen, already mid-reaction from frame 1 with a steady camera (`FIRST_SHOT_MOTION`
  is added to shot 1's motion). TikTok analytics (Dec 2026) showed most viewers leaving at 0:01.
- Length gate: a queued or reserve video of 60.5 s or less is never posted (moved to `too_short/` with a phone alert, and
  the next video or a reserve covers the slot), and `crosspost` never sends one to TikTok (`fftools.TIKTOK_MIN_SEC`).
