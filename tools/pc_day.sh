#!/usr/bin/env bash
# One PC "day" for Jarvis (run by .github/workflows/pc-day.yml on the zangetsu runner).
#
#  1. Waits until exactly 1:00 AM Mountain.
#  2. Renders all of that day's 8 animated videos in posting order (Spanish 8 AM Eastern
#     first) into G:\Jarvis Wan2.2\queue, however long it takes (about 65 min each).
#  3. Closes ComfyUI and VoiceStudio on Windows as soon as the last video is finished,
#     so the PC is back to normal. Ubuntu and this runner stay on.
#  4. Posts every slot at its exact time all day (a background poster), from a separate
#     copy of the repo so it never touches the render's files. If a slot's video isn't
#     finished yet, the poster waits for it and posts it late. A slot is never skipped:
#     if a render failed, that slot gets the quick still-image version.
#  Each posted slot is written to pc_slots.txt first, so the GitHub-hosted backups and
#  pc-post.yml skip it.
set -u
cd "$(dirname "$0")/.."
REPO=$PWD
PY="$REPO/.venv/bin/python"
QUEUE_DIR="/mnt/g/Jarvis Wan2.2/queue"
export QUEUE_DIR
MT=America/Denver
ET=America/New_York

now() { date +%s; }
mt() { TZ=$MT date "$@"; }
log() { echo "[$(mt +%H:%M:%S)] $*"; }

# The day we're preparing: started in the evening -> tomorrow, after midnight -> today.
if [ "$(mt +%H | sed 's/^0//')" -ge 12 ]; then DAY=$(mt -d tomorrow +%F); else DAY=$(mt +%F); fi
mkdir -p "$QUEUE_DIR"
MARK="$QUEUE_DIR/.day_$DAY"
if [ -e "$MARK" ] && [ "${FORCE:-0}" != "1" ]; then
  echo "::notice::Day $DAY is already being handled by another run - nothing to do."; exit 0
fi
date > "$MARK"
log "Preparing Jarvis day $DAY"

at() { TZ=$1 date -d "$DAY $2" +%s; }   # epoch of a local time on DAY
RENDER_START=$(at $MT 01:00)
RENDER_DONE="${RUNNER_TEMP:-/tmp}/jarvis-render.done"
rm -f "$RENDER_DONE"
VIDEO_TIMEOUT=9000   # a single video that hangs for 2.5 h is stopped so the rest still get made

langs="en"
[ -n "${ES_READY:-}" ] && langs="es en"
# slots: "<epoch> <lang> <style> <local hour>", sorted by time
SLOTS=$(
  for lang in $langs; do
    tz=$MT; [ "$lang" = es ] && tz=$ET
    for h in 8 12 16 20; do
      style=blocky; { [ $h = 8 ] || [ $h = 16 ]; } && style=cartoon
      echo "$(at $tz $(printf %02d $h):00) $lang $style $h"
    done
  done | sort -n
)
echo "Today's slots (Mountain time):"
while read -r e lang style h; do echo "  $(TZ=$MT date -d @$e +%H:%M)  $lang $style"; done <<< "$SLOTS"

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

# ---------------------------------------------------------------- poster (background)
POSTDIR="${RUNNER_TEMP:-/tmp}/jarvis-poster"
rm -rf "$POSTDIR"; mkdir -p "$POSTDIR"
tar --exclude=./.venv --exclude=./work --exclude=./output -cf - . | tar -xf - -C "$POSTDIR"

poster() {
  cd "$POSTDIR"
  git config user.name "github-actions[bot]"
  git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
  while read -r -u 3 e lang style h; do
    while [ "$(now)" -lt "$e" ]; do sleep 20; done
    mark="$DAY $h $lang"
    git pull --rebase -q < /dev/null || true
    if grep -q "^$mark " pc_slots.txt 2>/dev/null; then log "poster: $mark already posted - skipping"; continue; fi
    echo "$mark pc" >> pc_slots.txt
    tail -n 200 pc_slots.txt > pc_slots.tmp && mv pc_slots.tmp pc_slots.txt
    git add pc_slots.txt && git commit -qm "PC posting $mark" && push_retry
    # only animated videos: wait for this slot's video if it isn't finished yet
    q="$QUEUE_DIR/${lang}_${style}"
    if ! ls "$q"/*.mp4 >/dev/null 2>&1; then log "poster: $mark video not finished yet - waiting for it"; fi
    while ! ls "$q"/*.mp4 >/dev/null 2>&1 && [ ! -e "$RENDER_DONE" ]; do sleep 30; done
    if ! ls "$q"/*.mp4 >/dev/null 2>&1; then
      # never skip a slot: no animated video (its render failed) -> post the quick still-image version
      echo "::warning::No animated video for $mark (its render failed) - posting the quick version so the slot isn't missed"
    fi
    log "poster: posting $mark ($style)"
    ( use_lang $lang
      VIDEO_STYLE=$style POST_FROM_QUEUE=1 VIDEO_ENGINE=wan DUO=1 REEL_MODE=topics VIDEOS_PER_RUN=1 YT_PRIVACY=public \
        timeout 3000 "$PY" main.py < /dev/null ) || echo "::warning::post $mark had a problem (see log above)"
    if [ -n "$(git status --porcelain used_topics*.txt trending*.txt 2>/dev/null)" ]; then
      git add used_topics*.txt trending*.txt 2>/dev/null; git commit -qm "Update topic history (PC $mark)"; push_retry
    fi
  done 3<<< "$SLOTS"
  log "poster: all of today's slots are done"
}
poster > "$REPO/poster.log" 2>&1 &
POSTER=$!
( tail -n +1 -f "$REPO/poster.log" --pid=$POSTER | sed 's/^/  [post] /' ) &

# ---------------------------------------------------------------- render
close_apps() {
  log "Closing ComfyUI and VoiceStudio on Windows"
  for exe in "Comfy Desktop.exe" "VoiceStudio.exe"; do
    /mnt/c/Windows/System32/taskkill.exe /IM "$exe" /T /F >/dev/null 2>&1 && echo "  closed $exe" || echo "  $exe was not running"
  done
}

if [ "$(now)" -lt "$RENDER_START" ]; then
  log "Waiting until 1:00 AM Mountain to start rendering"
  while [ "$(now)" -lt "$RENDER_START" ]; do sleep 15; done
fi

if true; then
  if ! curl -sf http://127.0.0.1:8188/system_stats > /dev/null; then
    echo "::error::ComfyUI isn't running on the PC - no animated videos tonight; slots get the quick version"
  else
    curl -sf http://127.0.0.1:3900/engines/tts > /dev/null || echo "::warning::VoiceStudio isn't running - videos get one Piper voice"
    log "Rendering starts"
    declare -A covered
    while read -r -u 3 e lang style h; do
      q="${lang}_${style}"
      have=$(ls "$QUEUE_DIR/$q"/*.mp4 2>/dev/null | wc -l)
      if [ "${covered[$q]:-0}" -lt "$have" ]; then
        covered[$q]=$(( ${covered[$q]:-0} + 1 )); log "$lang $h:00 $style: a ready video is already queued"; continue
      fi
      git pull --rebase -q 2>/dev/null || true   # newest used topics from the poster
      log "Rendering $lang $h:00 ($style)"
      ( use_lang $lang
        VIDEO_STYLE=$style RENDER_ONLY=1 DRY_RUN=1 VIDEO_ENGINE=wan DUO=1 WAN_MAX_SECONDS=5 REEL_MODE=topics VIDEOS_PER_RUN=1 \
          timeout $VIDEO_TIMEOUT "$PY" main.py < /dev/null ) || echo "::warning::render for $lang $h:00 failed or was stopped"
      covered[$q]=$(( ${covered[$q]:-0} + 1 ))
    done 3<<< "$SLOTS"
    log "Rendering finished"
  fi
fi

touch "$RENDER_DONE"
# ComfyUI/VoiceStudio are only needed for rendering: close them as soon as the last video is done.
# The Windows task "Jarvis Close Apps" watches for this marker and closes them (calling Windows
# programs from the runner isn't reliable); the taskkill below is a second try.
date > "$QUEUE_DIR/.render_done_$DAY"
close_apps

log "Waiting for the rest of today's posts"
wait $POSTER
log "Jarvis day $DAY complete"
