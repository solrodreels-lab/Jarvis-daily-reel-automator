# Auto Story Shorts

Posts **2 AI-generated story videos a day** to **YouTube Shorts, Instagram Reels and TikTok**,
fully hands-free. Runs in the cloud on GitHub Actions, so your PC can be off.

Each run:
1. AI writes an original 45–65 s story (new genre, narrator and premise every time, never repeats)
2. Free Microsoft neural voice reads it (voice changes every run)
3. Free Pexels stock footage is matched to each scene, cut every ~4 s with a gentle zoom
4. Word-by-word animated captions are burned in
5. A 1080×1920 MP4 is rendered and posted to all 3 platforms through Blotato

Schedule: **9:17 AM and 6:17 PM Denver time** (edit the `cron` lines in
`.github/workflows/post-videos.yml`; times there are UTC).

---

## One-time setup (about 30 minutes)

### 1. Get the 3 keys you're missing
| Service | What for | Cost | Where |
|---|---|---|---|
| **Pexels** | Stock footage | Free | pexels.com/api → "Get started" |
| **Blotato** | Posting to YT / IG / TikTok | Paid plan required for API access | blotato.com → Settings → API |
| Anthropic **or** OpenAI | Writes the stories | Pennies per video | you already have one |

In Blotato, **connect your YouTube channel, Instagram (must be a Business or Creator account) and TikTok**.

### 2. Put this folder on GitHub
1. github.com → **New repository** → name it e.g. `story-shorts` → **Private** → Create.
2. On the new repo page click **"uploading an existing file"**, drag in **everything inside this folder
   except `_github_workflows`**, and commit.
3. Add the two schedule files: in the repo click **Add file → Create new file**, type the name
   `.github/workflows/post-videos.yml`, paste in the contents of `_github_workflows/post-videos.yml`, commit.
   Do the same for `.github/workflows/list-accounts.yml`.
   (GitHub only runs them from that exact `.github/workflows/` path.)

### 3. Add your keys as secrets
Repo → **Settings → Secrets and variables → Actions → New repository secret**. Add:
- `PEXELS_API_KEY`
- `BLOTATO_API_KEY`
- `ANTHROPIC_API_KEY` **or** `OPENAI_API_KEY`

### 4. Get your account IDs
Repo → **Actions** tab → enable workflows if asked → **List Blotato accounts** → **Run workflow**.
Open the run's log and copy the `id` for YouTube, Instagram and TikTok into `config.yaml`
under `publish:` → `account_id`. Commit the change.

### 5. Test it (doesn't post)
Actions → **Post story shorts** → **Run workflow** → leave *dry run* ticked → Run.
When it finishes (~5 min), download the video from the run's **Artifacts** section and watch it.

### 6. Go live
Run it once more with *dry run* **unticked** to post for real. Check all 3 platforms.
From then on it runs by itself twice a day. Nothing else to do.

---

## Day to day
- **See what was posted:** `data/history.json`, or any run's log in the Actions tab.
- **Watch a video before or after it posts:** each run's *Artifacts* (kept 7 days).
- **Failures:** GitHub emails you if a run fails. Re-run it from the Actions tab.
- **Pause:** Actions → Post story shorts → "…" → *Disable workflow*.

## Customizing (all in `config.yaml`)
- `channel.identity` — the overall vibe of your channel
- `writer.genres` — add/remove story types
- `voice.voices` — which voices to use
- `video.caption_styles` — caption colors/size
- Drop royalty-free `.mp3` files into a `music/` folder to add quiet background music
- Drop `.ttf` fonts into a `fonts/` folder and set `video.caption_font` to use a custom font
- Set any platform's `enabled: false` to stop posting there

## Run it on your PC instead (optional)
Needs Python 3.11+ and ffmpeg on PATH.
```
pip install -r requirements.txt
set PEXELS_API_KEY=...   (and the other keys)
python main.py --dry-run
```

## Things to know
- **Monetization:** YouTube won't monetize channels that look mass-produced. The variety engine
  (genres, narrators, voices, caption styles, footage, never-repeat memory) is there to help,
  but the stories have to be genuinely good. Watch a few, then adjust `channel.identity` and `genres`.
- **AI labels:** videos are marked as AI/synthetic on YouTube and TikTok (TikTok requires it).
- **GitHub costs:** private repos get 2,000 free Action minutes a month; this uses roughly 300.
- **Voice outage fallback:** if the free voice service fails and you have an OpenAI key,
  it switches to OpenAI's voice automatically.
