#!/usr/bin/env bash
# One PC "day" for Jarvis (run by .github/workflows/pc-day.yml on the zangetsu runner).
#
#  1. Waits until exactly 1:00 AM Mountain (RENDER_AT).
#  2. Renders that day's animated videos (1 per language at 8 PM, cartoon and blocky on alternate days) in
#     posting order into G:\Jarvis Wan2.2\queue (about 65 min each), then a second try for
#     any slot whose render failed. Each finished video sends a phone message (ntfy) with its
#     title and virality score.
#  3. Closes ComfyUI and VoiceStudio on Windows as soon as the last video is finished,
#     so the PC is back to normal. Ubuntu and this runner stay on.
#  4. Posts every slot all day (a background poster running tools/catch_up.sh every 2 min),
#     from a separate copy of the repo so it never touches the render's files. A slot whose
#     time has passed is posted as soon as its video is ready, however late. There is no
#     slideshow fallback: a slot with no finished video is skipped and the owner is told.
#  Each posted slot is written to pc_slots.txt first, so the GitHub-hosted backups and
#  pc-post.yml skip it.
set -u
cd "${JARVIS_REPO:-$(dirname "$0")/..}"   # pc-day.yml runs a copy from RUNNER_TEMP and sets JARVIS_REPO
REPO=$PWD
git config user.name "github-actions[bot]"
git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
PY="$REPO/.venv/bin/python"
export PYTHONUNBUFFERED=1   # live job log (Python holds output back when piped)
QUEUE_DIR="/mnt/g/Jarvis Wan2.2/queue"
export QUEUE_DIR
MT=America/Denver
ET=America/New_York

now() { date +%s; }
mt() { TZ=$MT date "$@"; }
log() { echo "[$(mt +%H:%M:%S)] $*"; }

# The day we're preparing: started in the evening -> tomorrow, after midnight -> today.
if [ "$(mt +%H | sed 's/^0//')" -ge 12 ]; then DAY=$(mt -d tomorrow +%F); else DAY=$(mt +%F); fi
# A forced rerun during the day (FORCE=1 before 6 PM) remakes TODAY's videos, posted late
if [ "${FORCE:-0}" = "1" ] && [ "$(mt +%H | sed 's/^0//')" -lt 18 ]; then DAY=$(mt +%F); fi
mkdir -p "$QUEUE_DIR"
MARK="$QUEUE_DIR/.day_$DAY"
if [ -e "$MARK" ] && [ "${FORCE:-0}" != "1" ]; then
  echo "::notice::Day $DAY is already being handled by another run - nothing to do."; exit 0
fi
date > "$MARK"
[ "${FORCE:-0}" = "1" ] && rm -f "$QUEUE_DIR/.render_done_$DAY"   # a rerun renders again: posts wait for it
log "Preparing Jarvis day $DAY"

at() { TZ=$1 date -d "$DAY $2" +%s; }   # epoch of a local time on DAY
# Episode format per day (owner's call 2026-12-08: half true-story episodes, half quizzes). With the style alternating
# by day, a 4-day cycle gives cartoon quiz, blocky quiz, cartoon story, blocky story.
# Look per day: the owner's 3D anime hosts for every video once they're approved (2026-12-08), before that
# cartoon and blocky alternate by day.
CHAR_APPROVED="${CHAR_DIR:-/mnt/g/Jarvis Wan2.2/characters/approved}"
style_for() {
  if [ -e "$CHAR_APPROVED/.anime_approved" ]; then echo anime
  elif [ $(( 10#$(date -d "$1" +%j) % 2 )) = 0 ]; then echo cartoon; else echo blocky; fi
}
# videos already queued for a language, in any look (finished videos are kept when the look changes)
qcount() { ls "$QUEUE_DIR/$1"_anime/*.mp4 "$QUEUE_DIR/$1"_cartoon/*.mp4 "$QUEUE_DIR/$1"_blocky/*.mp4 2>/dev/null | wc -l; }
fmt_for() { [ $(( 10#$(date -d "$1" +%j) / 2 % 2 )) = 1 ] && echo story || echo quiz; }
RENDER_AT=${RENDER_AT:-01:00}
RENDER_START=$(at $MT $RENDER_AT)
RENDER_DONE="${RUNNER_TEMP:-/tmp}/jarvis-render.done"
rm -f "$RENDER_DONE"
VIDEO_TIMEOUT=9000   # a single video that hangs for 2.5 h is stopped so the rest still get made

langs="en"
[ -n "${ES_READY:-}" ] && langs="es en"
# slots: "<epoch> <lang> <style> <local hour>", sorted by time
SLOTS=$(
  for lang in $langs; do
    # each channel posts in its audience's time zone: English = US Eastern, Spanish = Mexico City
    tz=America/New_York; [ "$lang" = es ] && tz=America/Mexico_City
    # Buffer's free plan allows 7 posts a week per channel: ONE video a day, 8 PM, styles alternating by day
    for h in ${SLOT_HOURS:-20}; do
      style=$(style_for "$DAY")
      echo "$(at $tz $(printf %02d $h):00) $lang $style $h"
    done
  done | sort -n
)
echo "Today's slots (Mountain time):"
while read -r e lang style h; do echo "  $(TZ=$MT date -d @$e +%H:%M)  $lang $style"; done <<< "$SLOTS"

# Render nights (owner's call 2026-12-11, replaces the Sat+Sun split of 2026-12-07): renders start at 1 AM on
# Friday, Saturday and Sunday only, so the PC is free Monday-Thursday.
# RENDER_PLAN = "<weekday>:<days ahead> ..." (date +%w: 0 = Sunday, 5 = Friday, 6 = Saturday).
#   Friday renders Fri-Sun (6 videos), Saturday Mon-Tue (4, plus anything Friday missed), Sunday Wed-Thu
#   (4, plus anything missed). Videos already queued are skipped. Other nights only post.
#   RENDER_PLAN="" = render every night as before.
RENDER_PLAN="${RENDER_PLAN-5:2 6:3 0:4}"
WD=$(date -d "$DAY" +%w)
AHEAD=-1
# switch-over: nightly renders continue until the first weekend batch (nothing is queued for this week yet)
if [ -z "$RENDER_PLAN" ] || [[ "$DAY" < "${BATCH_FROM:-2026-12-12}" ]]; then AHEAD=0
else for p in $RENDER_PLAN; do [ "${p%%:*}" = "$WD" ] && AHEAD=${p#*:}; done; fi
[ "$AHEAD" -lt 0 ] && [ "${FORCE:-0}" = "1" ] && AHEAD=0   # a manual forced run still renders that day
# One-off double nights (owner's call 2026-12-10, "just for tonight"): a DAY listed in BOOST_DAYS renders one extra
# day ahead (twice the usual videos; the extras fill the next slots, so the next render skips them) and starts
# right away instead of waiting for 1 AM. Dates that have passed do nothing, so the next night is normal again.
BOOST=0
for b in ${BOOST_DAYS-2026-12-11}; do [ "$b" = "$DAY" ] && BOOST=1; done
if [ "$BOOST" = 1 ]; then
  [ "$AHEAD" -lt 0 ] && AHEAD=0
  AHEAD=$(( AHEAD * 2 + 1 )); echo "Double night: rendering $(( AHEAD + 1 )) days of videos, starting now"
fi
# One-off render marathons (owner's call 2026-12-19: "start now and push as many videos as you can until Monday
# morning", PC unused all weekend): a DAY in MARATHON_DAYS starts right away, renders MARATHON_AHEAD days of slots
# (already-queued ones are skipped), then fills the reserve, with no afternoon stop. Used 2026-12-20 (spares skipped
# on JC's call so Frutas got the GPU); empty = off.
MARATHON=0; JOB_T0=$(now)
for b in ${MARATHON_DAYS-2026-12-25}; do [ "$b" = "$DAY" ] && MARATHON=1; done
if [ "$MARATHON" = 1 ]; then
  AHEAD=${MARATHON_AHEAD:-9}; echo "Render marathon: up to $(( AHEAD + 1 )) days of videos, starting now"
fi
# Saturday/Sunday batches may run into the afternoon (second tries, spare videos); Friday is a weekday for the
# owner, so it keeps the normal 8:58 AM stop. A double night keeps it too.
BATCH=0; [ "$AHEAD" -gt 0 ] && [ "$BOOST" = 0 ] && [[ " ${LONG_BATCH_DAYS:-6 0} " == *" $WD "* ]] && BATCH=1
[ "$MARATHON" = 1 ] && BATCH=1
# slots to render: "<epoch> <date> <lang> <style> <hour>" for DAY .. DAY+AHEAD, posting order
RSLOTS=$(
  [ "$AHEAD" -ge 0 ] && for i in $(seq 0 "$AHEAD"); do
    d=$(date -d "$DAY + $i day" +%F)
    style=$(style_for "$d")
    for lang in $langs; do
      tz=America/New_York; [ "$lang" = es ] && tz=America/Mexico_City
      for h in ${SLOT_HOURS:-20}; do echo "$(TZ=$tz date -d "$d $(printf %02d $h):00" +%s) $d $lang $style $h"; done
    done
  done | sort -n
)
if [ "$AHEAD" -lt 0 ]; then echo "No render tonight (weekend batch: RENDER_PLAN=$RENDER_PLAN) - posting only"
else echo "Videos to render tonight:"; while read -r e d lang style h; do echo "  $d $lang $style"; done <<< "$RSLOTS"; fi

use_lang() {  # pick the account and keys for a language
  export LANGUAGE=$1
  if [ "$1" = es ]; then
    export POLLINATIONS_API_KEY="$POLL_ES" YT_REFRESH_TOKEN="$YT_RT_ES" BUFFER_API_KEY="$BUF_ES" \
      BUFFER_INSTAGRAM_ID="$BUF_IG_ES" BUFFER_TIKTOK_ID="$BUF_TT_ES" BUFFER_YOUTUBE_ID="$BUF_YT_ES"
  else
    export POLLINATIONS_API_KEY="$POLL_EN" YT_REFRESH_TOKEN="$YT_RT_EN" BUFFER_API_KEY="$BUF_EN" \
      BUFFER_INSTAGRAM_ID="$BUF_IG_EN" BUFFER_TIKTOK_ID="$BUF_TT_EN" BUFFER_YOUTUBE_ID="$BUF_YT_EN"
  fi
}

push_retry() { for i in 1 2 3 4 5; do git pull --rebase -q && git push -q && return 0; sleep $((i * 5)); done; return 1; }
save_topics() {  # the render may have made a new monthly topic list or draft - keep it on GitHub
  if [ -n "$(git status --porcelain trending*.txt script_bank 2>/dev/null)" ]; then
    git add -A -- "trending*.txt" script_bank 2>/dev/null; git commit -qm "Topic list / script bank update (PC render)" && push_retry || echo "::warning::could not push the topic list"
  fi
}

# ---------------------------------------------------------------- poster (background)
POSTDIR="${RUNNER_TEMP:-/tmp}/jarvis-poster"
rm -rf "$POSTDIR"; mkdir -p "$POSTDIR"
tar --exclude=./.venv --exclude=./work --exclude=./output -cf - . | tar -xf - -C "$POSTDIR"

poster() {
  # Catch-up sweeps all day (tools/catch_up.sh): every due slot that isn't posted yet goes
  # out, however late, from the queue. A slot is never skipped.
  cd "$POSTDIR"
  local stop; stop=$(TZ=$MT date -d "$DAY 23:59" +%s)
  while [ "$(now)" -lt "$stop" ]; do
    out=$(PY="$PY" bash tools/catch_up.sh 2>&1); echo "$out" | grep -v '^OPEN=' || true
    open=$(echo "$out" | sed -n 's/^OPEN=//p' | tail -1)
    # The job starts the evening before DAY: then catch_up.sh still sees the audience's old date (all posted, OPEN=0),
    # so only stop once DAY has begun in both audiences' time zones (2026-12-11: the poster quit at 8:10 PM the
    # night before and the day's posts waited for the late pc-post.yml crons).
    if [ "$open" = "0" ] && ! [[ "$(TZ=$ET date +%F)" < "$DAY" ]] && ! [[ "$(TZ=America/Mexico_City date +%F)" < "$DAY" ]]; then
      log "poster: all of today's slots are posted"; return
    fi
    sleep 120
  done
  log "poster: day over"
}
poster > "$REPO/poster.log" 2>&1 &
POSTER=$!
( tail -n +1 -f "$REPO/poster.log" --pid=$POSTER | sed 's/^/  [post] /' ) &

if [ "$AHEAD" -lt 0 ]; then
  # Weekday: the weekend batch already made today's video. Nothing to render, so the posts never wait for one.
  date > "$QUEUE_DIR/.render_done_$DAY"
  log "Posting only today; videos come from the weekend batch (reserve if one is missing)"
  wait $POSTER
  log "Jarvis day $DAY complete"
  exit 0
fi

# ---------------------------------------------------------------- render
close_apps() {
  log "Closing ComfyUI and VoiceStudio on Windows"
  for exe in "Comfy Desktop.exe" "VoiceStudio.exe"; do
    /mnt/c/Windows/System32/taskkill.exe /IM "$exe" /T /F >/dev/null 2>&1 && echo "  closed $exe" || echo "  $exe was not running"
  done
}

# Overnight messages go into one summary sent at about 9 AM (tools/send_digest.py).
export NOTIFY_DIGEST="$QUEUE_DIR/.digest_$DAY.jsonl"
RENDER_LOG="$QUEUE_DIR/.render_$DAY.log"
rm -f "$NOTIFY_DIGEST" "$RENDER_LOG"
exec 5>&1                                   # the real job log
exec > >(tee -a "$RENDER_LOG") 2>&1         # everything from now on also goes to RENDER_LOG
# Hold a lock while rendering: tools/catch_up.sh waits for a missing video only while this lock is held,
# so a crashed render or a restarted PC doesn't leave the day's posts waiting on a stale .day marker.
exec 8>/tmp/jarvis-render.lock
flock -w 60 8 || echo "::warning::could not take the render lock"

if [ "$BOOST" = 0 ] && [ "$MARATHON" = 0 ] && [ "$(now)" -lt "$RENDER_START" ]; then
  log "Waiting until $RENDER_AT Mountain to start rendering"
  while [ "$(now)" -lt "$RENDER_START" ]; do sleep 15; done
fi

# Weekend batch renders past 9 AM: the 9 AM message still goes out on time with what's done so far
# (owner's rule: overnight results at 9 AM sharp); the rest follows when the batch ends.
if [ "$BATCH" = 1 ]; then
  ( SUM9=$(at $MT 09:00)
    while [ "$(now)" -lt "$SUM9" ] && [ ! -e "$RENDER_DONE" ]; do sleep 30; done
    [ -e "$RENDER_DONE" ] || NOTIFY_DIGEST= "$PY" tools/send_digest.py "$NOTIFY_DIGEST" "$RENDER_LOG" "$DAY" partial
  ) 8>&- &
fi

# ComfyUI / VoiceStudio close every morning; start them again if they're not running.
start_win_app() {  # $1 = exe path on Windows
  /mnt/c/Windows/System32/cmd.exe /c start "" "$1" >/dev/null 2>&1 8>&- &
}
ensure_apps() {
  if ! curl -sf http://127.0.0.1:8188/system_stats > /dev/null; then
    log "ComfyUI isn't running - starting it"
    start_win_app 'G:\Jarvis Wan2.2\Comfy Desktop\Comfy Desktop.exe'
    for i in $(seq 1 36); do curl -sf http://127.0.0.1:8188/system_stats > /dev/null && break; sleep 5; done
  fi
  if ! curl -sf http://127.0.0.1:3900/engines/tts > /dev/null; then
    log "VoiceStudio isn't running - starting it"
    start_win_app 'G:\New folder\VoiceStudio\VoiceStudio.exe'
    for i in $(seq 1 24); do curl -sf http://127.0.0.1:3900/engines/tts > /dev/null && break; sleep 5; done
  fi
}
ensure_apps

# Characters: render the review set once when new originals arrive, apply a phone approval.
git pull --rebase -q 2>/dev/null || true   # newest code and settings from the evening
if curl -sf http://127.0.0.1:8188/system_stats > /dev/null; then
  timeout 2700 "$PY" tools/make_characters.py check < /dev/null || echo "::warning::character step stopped"
  timeout 2700 "$PY" tools/make_anime_hosts.py check < /dev/null || echo "::warning::anime host step stopped"
fi

# Sunday night (Monday's videos): study the opening lines of the week's most-viewed niche Shorts
# (tools/trend_study.py: yt-dlp + Whisper, study only, nothing reposted) before tonight's scripts are written.
if [ "$(date -d "$DAY" +%u)" = 1 ] && [ -x "${EXTRAS_PY:-$HOME/jarvis-extras/bin/python}" ]; then
  log "Weekly trend study (top niche Shorts' opening lines)"
  curl -sf -X POST http://127.0.0.1:8188/free -H 'Content-Type: application/json' \
    -d '{"unload_models":true,"free_memory":true}' > /dev/null 2>&1 || true
  if timeout 1500 "$PY" tools/trend_study.py < /dev/null && [ -n "$(git status --porcelain insights/trend_hooks.md)" ]; then
    git add insights/trend_hooks.md && git commit -qm "Weekly trend study $DAY" && push_retry || echo "::warning::could not push the trend study"
  fi
fi

# Local AI (Ollama on F:): write and fact-check all of tonight's scripts first, while the GPU
# is free, then unload the models so ComfyUI/Wan gets the whole card.
ensure_ollama() {
  curl -sf http://127.0.0.1:11434/api/tags > /dev/null && return 0
  log "Ollama isn't running - starting it"
  /mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe -NoProfile -Command \
    "\$env:OLLAMA_MODELS='F:\AI models\Ollama\models'; Start-Process -WindowStyle Hidden -FilePath 'F:\AI models\Ollama\ollama.exe' -ArgumentList 'serve'" \
    >/dev/null 2>&1 < /dev/null 8>&-
  for i in $(seq 1 24); do curl -sf http://127.0.0.1:11434/api/tags > /dev/null && return 0; sleep 5; done
  echo "::warning::Ollama didn't start - scripts will use the online AI services"; return 1
}
if ensure_ollama; then
  curl -sf -X POST http://127.0.0.1:8188/free -H 'Content-Type: application/json' \
    -d '{"unload_models":true,"free_memory":true}' > /dev/null 2>&1 || true
  "$PY" -c "import voicestudio; voicestudio.release()" > /dev/null 2>&1 || true   # whole card for the local AI
  log "Writing tonight's scripts with the local AI"
  while read -r n lang style fmt; do
    git pull --rebase -q 2>/dev/null || true
    target=${LOCAL_BANK_TARGET:-2}; [ "$n" -gt "$target" ] && target=$n
    ( use_lang $lang
      VIDEO_STYLE=$style EPISODE_FORMAT=$fmt DUO=1 BANK_TARGET=$target BANK_MAX_NEW=$(( target + 2 )) \
        timeout $(( 1500 * (target + 1) / 3 )) "$PY" tools/bank_scripts.py < /dev/null ) || echo "::warning::script writing for $lang $style $fmt stopped"
    save_topics
  done < <(echo "$RSLOTS" | while read -r e d l st h; do grep -q "^$d $h $l " pc_slots.txt 2>/dev/null || echo "$l $st $(fmt_for $d)"; done | sort | uniq -c)
  "$PY" local.py unload
fi

if true; then
  if ! curl -sf http://127.0.0.1:8188/system_stats > /dev/null; then
    echo "::error::ComfyUI isn't running on the PC - no animated videos tonight (today's slots use reserve videos)"
  else
    curl -sf http://127.0.0.1:3900/engines/tts > /dev/null || echo "::warning::VoiceStudio isn't running - videos will be held until it is (no Piper fallback)"
    log "Rendering starts"
    declare -A covered
    while read -r -u 3 e d lang style h; do
      q="$lang"
      grep -q "^$d $h $lang " pc_slots.txt 2>/dev/null && { log "$d $lang $h:00 is already posted"; continue; }
      have=$(qcount $lang)
      if [ "${covered[$q]:-0}" -lt "$have" ]; then
        covered[$q]=$(( ${covered[$q]:-0} + 1 )); log "$d $lang $h:00 $style: a ready video is already queued"; continue
      fi
      git pull --rebase -q 2>/dev/null || true   # newest used topics from the poster
      log "Rendering $d $lang $h:00 ($style, $(fmt_for $d))"
      ( use_lang $lang
        SLOT_LABEL="$(date -d "$d" +%a) $lang $h:00" VIDEO_STYLE=$style EPISODE_FORMAT=$(fmt_for $d) RENDER_ONLY=1 DRY_RUN=1 VIDEO_ENGINE=wan DUO=1 WAN_MAX_SECONDS=5 REEL_MODE=topics VIDEOS_PER_RUN=1 \
          timeout $VIDEO_TIMEOUT "$PY" main.py < /dev/null ) || echo "::warning::render for $lang $h:00 failed or was stopped"
      save_topics
      covered[$q]=$(( ${covered[$q]:-0} + 1 ))
    done 3<<< "$RSLOTS"
    # Second try for any slot that still has no video (a failed render), while there's time.
    RETRY_UNTIL=$(at $MT 07:50)   # last start for second tries / reserve (~65 min each)
    HARD_STOP=$(at $MT 08:58)     # everything is done before the 9:00 AM summary
    DAYTIME=0
    if [ "$(now)" -ge "$RETRY_UNTIL" ] && [ "${FORCE:-0}" = "1" ] && [ "$MARATHON" = 0 ]; then
      # a forced rerun during the day: one second try for a failed video, no spare videos
      # (the PC is wanted back for gaming)
      DAYTIME=1; RETRY_UNTIL=$(( $(now) + 3*3600 )); HARD_STOP=$(( RETRY_UNTIL + 3600 ))
    fi
    if [ "$BATCH" = 1 ] && [ "$DAYTIME" = 0 ]; then
      # weekend batch: the PC isn't used, so second tries and spare videos may run into the afternoon
      RETRY_UNTIL=$(at $MT 15:00); HARD_STOP=$(at $MT 17:00)
      # ...and the spare GPU hours build a deeper reserve (extras stay reserves: Buffer's 7 posts a week don't change)
      RESERVE_TARGET=${RESERVE_TARGET:-${BATCH_RESERVE_TARGET:-6}}
      # marathon: no afternoon stop, run as long as the job may (GitHub ends a job after 24 h)
      [ "$MARATHON" = 1 ] && { RETRY_UNTIL=$(( JOB_T0 + 21*3600 )); HARD_STOP=$(( JOB_T0 + 22*3600 + 1800 )); }
    fi
    left() { local s=$(( HARD_STOP - $(now) )); [ $s -gt 60 ] && echo $s || echo 60; }
    declare -A need
    while read -r -u 3 e d lang style h; do
      q="$lang"
      grep -q "^$d $h $lang " pc_slots.txt 2>/dev/null && continue
      need[$q]=$(( ${need[$q]:-0} + 1 ))
      [ "$(qcount $lang)" -ge "${need[$q]}" ] && continue
      [ "$(now)" -ge "$RETRY_UNTIL" ] && { log "no time left for a second try on $d $lang $h:00"; continue; }
      log "Second try: rendering $d $lang $h:00 ($style)"
      ( use_lang $lang
        SLOT_LABEL="$(date -d "$d" +%a) $lang $h:00" VIDEO_STYLE=$style EPISODE_FORMAT=$(fmt_for $d) RENDER_ONLY=1 DRY_RUN=1 VIDEO_ENGINE=wan DUO=1 WAN_MAX_SECONDS=5 REEL_MODE=topics VIDEOS_PER_RUN=1 \
          timeout $(left) "$PY" main.py < /dev/null ) || echo "::warning::second render for $lang $h:00 failed too"
    done 3<<< "$RSLOTS"
    # Fill the reserve (fact-checked spare videos on timeless topics) with the GPU time left over,
    # so no slot is ever empty. RESERVE_TARGET per language and style.
    [ "$DAYTIME" = 1 ] || for pass in $(seq 1 "${RESERVE_TARGET:-3}"); do
      looks="cartoon blocky"; [ -e "$CHAR_APPROVED/.anime_approved" ] && looks=anime
      for lang in $langs; do for style in $looks; do
        [ "$(now)" -ge "$RETRY_UNTIL" ] && continue
        have=$("$PY" tools/reserve.py count "$QUEUE_DIR" $lang $style)
        [ "$have" -ge "${RESERVE_TARGET:-3}" ] && continue
        log "Reserve: rendering a spare $lang $style video ($have/${RESERVE_TARGET:-3})"
        git pull --rebase -q 2>/dev/null || true   # reserve scripts that script-bank.yml wrote since the render began
        ( use_lang $lang
          RESERVE=1 SLOT_LABEL="reserve" VIDEO_STYLE=$style RENDER_ONLY=1 DRY_RUN=1 VIDEO_ENGINE=wan DUO=1 WAN_MAX_SECONDS=5 REEL_MODE=topics VIDEOS_PER_RUN=1 \
            timeout $(left) "$PY" main.py < /dev/null ) || echo "::warning::reserve render for $lang $style failed or was stopped at 8:58"
      done; done
    done
    "$PY" tools/reserve.py sync "$QUEUE_DIR" || echo "::warning::could not upload the reserve videos"
    log "Rendering finished"
  fi
fi

# One summary message at 9:00 AM sharp (every render is finished or stopped by 8:58).
exec 8>&-                                   # render over: release the render lock
exec 1>&5 2>&5                              # stop copying output to RENDER_LOG
SUMMARY_AT=$(at $MT 09:00)
if [ "$(now)" -lt "$SUMMARY_AT" ]; then log "Summary message goes out at 9:00 AM"; fi
( while [ "$(now)" -lt "$SUMMARY_AT" ]; do sleep 30; done
  NOTIFY_DIGEST= "$PY" tools/send_digest.py "$NOTIFY_DIGEST" "$RENDER_LOG" "$DAY" ) &
unset NOTIFY_DIGEST

touch "$RENDER_DONE"
# ComfyUI/VoiceStudio are only needed for rendering: close them as soon as the last video is done.
# The Windows task "Jarvis Close Apps" watches for this marker and closes them (calling Windows
# programs from the runner isn't reliable); the taskkill below is a second try.
date > "$QUEUE_DIR/.render_done_$DAY"
close_apps
"$PY" local.py unload || true
NEXT="1 AM tomorrow"; [ "$WD" = 0 ] && NEXT="1 AM Friday"
"$PY" -c "import notify, sys; notify.send('PC is free for gaming', 'Rendering is done and ComfyUI/VoiceStudio are closed. Next render: ' + sys.argv[1] + '.', tags='video_game')" "$NEXT" || true

log "Waiting for the rest of today's posts"
wait $POSTER
log "Jarvis day $DAY complete"
