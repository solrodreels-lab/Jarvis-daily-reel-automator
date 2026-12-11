#!/usr/bin/env bash
# Catch-up poster: posts EVERY slot of today whose time has passed and that isn't in
# pc_slots.txt yet, however late it is. Used by pc_day.sh (every few minutes all day)
# and by pc-post.yml (each scheduled or manual run), so a finished video is never skipped.
#
#  - A slot is posted from the queue (the animated video). If its video isn't in the queue:
#      * tonight's render is still running  -> wait, a later sweep posts it
#      * the render finished, failed or never ran -> post a fact-checked RESERVE video
#        (tools/reserve.py); only if the reserve is empty is the slot skipped (phone alert)
#  - Two posts on the same language are kept at least POST_GAP_MIN minutes apart.
#  - Run from a checkout of the repo; needs the same env as pc_day.sh (POLL_EN, YT_RT_EN, BUF_EN, ...).
#  - Exit code 0; prints how many of today's slots are still open as "OPEN=<n>" on the last line.
set -u
cd "$(dirname "$0")/.."
PY="${PY:-$PWD/.venv/bin/python}"
QUEUE_DIR="${QUEUE_DIR:-/mnt/g/Jarvis Wan2.2/queue}"; export QUEUE_DIR
GAP=$(( ${POST_GAP_MIN:-20} * 60 ))
MT=America/Denver; ET=America/New_York
now() { date +%s; }
log() { echo "[$(TZ=$MT date +%H:%M:%S)] $*"; }
DAY_MT=$(TZ=$MT date +%F)

# one sweep at a time (pc_day.sh and pc-post.yml can overlap)
exec 9>/tmp/jarvis-post.lock
if ! flock -n 9; then log "another poster is running - leaving it to that one"; echo "OPEN=?"; exit 0; fi

use_lang() {
  export LANGUAGE=$1
  if [ "$1" = es ]; then
    export POLLINATIONS_API_KEY="${POLL_ES:-}" YT_REFRESH_TOKEN="${YT_RT_ES:-}" BUFFER_API_KEY="${BUF_ES:-}" \
      BUFFER_INSTAGRAM_ID="${BUF_IG_ES:-}" BUFFER_TIKTOK_ID="${BUF_TT_ES:-}" BUFFER_YOUTUBE_ID="${BUF_YT_ES:-}"
  else
    export POLLINATIONS_API_KEY="${POLL_EN:-}" YT_REFRESH_TOKEN="${YT_RT_EN:-}" BUFFER_API_KEY="${BUF_EN:-}" \
      BUFFER_INSTAGRAM_ID="${BUF_IG_EN:-}" BUFFER_TIKTOK_ID="${BUF_TT_EN:-}" BUFFER_YOUTUBE_ID="${BUF_YT_EN:-}"
  fi
}
push_retry() { for i in 1 2 3 4 5; do git pull --rebase -q < /dev/null && git push -q && return 0; sleep $((i * 5)); done; return 1; }

langs="en"; [ -n "${ES_READY:-}" ] && langs="es en"
# today's slots that are due: "<epoch> <date> <lang> <style> <hour>", oldest first
SLOTS=$(
  for lang in $langs; do
    # each channel posts in its audience's time zone: English = US Eastern, Spanish = Mexico City
    tz=America/New_York; [ "$lang" = es ] && tz=America/Mexico_City
    d=$(TZ=$tz date +%F)
    for h in ${SLOT_HOURS:-20}; do   # 7 posts a week per channel (Buffer free plan): one a day at 8 PM
      # the owner's 3D anime hosts once approved (2026-12-08), before that cartoon and blocky alternate by day
      if [ -e "${CHAR_DIR:-/mnt/g/Jarvis Wan2.2/characters/approved}/.anime_approved" ]; then style=anime
      else style=blocky; [ $(( 10#$(date -d "$d" +%j) % 2 )) = 0 ] && style=cartoon; fi
      echo "$(TZ=$tz date -d "$d $(printf %02d $h):00" +%s) $d $lang $style $h"
    done
  done | sort -n
)
RENDER_LOCK=/tmp/jarvis-render.lock   # tools/pc_day.sh holds this lock while it renders
render_running() {  # tonight's render started (day marker), hasn't finished (no done marker) and is still alive
  [ -e "$QUEUE_DIR/.day_$DAY_MT" ] && [ ! -e "$QUEUE_DIR/.render_done_$DAY_MT" ] || return 1
  # The markers alone stay behind when the render crashes or the PC restarts: then nobody holds the lock
  if flock -n "$RENDER_LOCK" true 2>/dev/null; then
    log "the render marker is there but no render is running (crash or restart?) - not waiting for it"; return 1
  fi
}

git config user.name "github-actions[bot]"
git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
declare -A last
open=0
while read -r -u 3 e d lang style h; do
  [ -z "$e" ] && continue
  mark="$d $h $lang"
  git pull --rebase -q < /dev/null || true
  grep -q "^$mark " pc_slots.txt 2>/dev/null && continue          # already posted
  if [ "$(now)" -lt "$e" ]; then open=$((open + 1)); continue; fi  # not due yet
  # a finished video in any look is posted (oldest first), so videos made before a look change still go out
  oldest=$(ls -1 "$QUEUE_DIR/${lang}"_anime/*.mp4 "$QUEUE_DIR/${lang}"_cartoon/*.mp4 "$QUEUE_DIR/${lang}"_blocky/*.mp4 2>/dev/null \
           | awk -F/ '{print $NF "\t" $0}' | sort | head -1 | cut -f2)
  if [ -n "$oldest" ]; then style=$(basename "$(dirname "$oldest")"); style=${style#${lang}_}; fi
  q="$QUEUE_DIR/${lang}_${style}"
  if ! ls "$q"/*.mp4 >/dev/null 2>&1; then
    if render_running; then log "$mark: video still rendering - will post it as soon as it's ready"; open=$((open + 1)); continue; fi
    # No video for this slot: use a fact-checked reserve video instead (never a slideshow).
    "$PY" tools/reserve.py sync "$QUEUE_DIR" >/dev/null 2>&1 || true
    if "$PY" tools/reserve.py use "$QUEUE_DIR" "$lang" "$style"; then
      left=$(( $("$PY" tools/reserve.py count "$QUEUE_DIR" "$lang" cartoon) + $("$PY" tools/reserve.py count "$QUEUE_DIR" "$lang" blocky) + $("$PY" tools/reserve.py count "$QUEUE_DIR" "$lang" anime) ))
      log "$mark: using a reserve video ($left $lang reserve videos left)"
      [ -n "${NTFY_TOPIC:-}" ] && curl -s -H "Title: $lang $h:00 used a reserve video" -H "Tags: package" \
        -d "Tonight's video for $mark wasn't ready, so a fact-checked reserve video went out. $left $lang left; tonight's render refills them." \
        "https://ntfy.sh/$NTFY_TOPIC" > /dev/null
    else
      echo "::error::No video and no reserve video for $mark - slot skipped"
      echo "$mark skipped" >> pc_slots.txt
      git add pc_slots.txt && git commit -qm "Skipped $mark (no video, reserve empty)" && push_retry
      [ -n "${NTFY_TOPIC:-}" ] && curl -s -H "Title: $lang $h:00 slot SKIPPED" -H "Tags: rotating_light" -H "Priority: high" \
        -d "No video for $mark and the reserve is empty. Check the PC tonight." "https://ntfy.sh/$NTFY_TOPIC" > /dev/null
      continue
    fi
  fi
  wait_s=$(( ${last[$lang]:-0} + GAP - $(now) ))
  if [ "$wait_s" -gt 0 ]; then log "$mark: waiting $((wait_s / 60)) min so $lang posts stay ${GAP}s apart"; sleep "$wait_s"; fi
  late=$(( ($(now) - e) / 60 ))
  echo "$mark pc" >> pc_slots.txt
  tail -n 200 pc_slots.txt > pc_slots.tmp && mv pc_slots.tmp pc_slots.txt
  git add pc_slots.txt && git commit -qm "PC posting $mark" && push_retry
  log "posting $mark ($style), $late min after its slot"
  ( use_lang "$lang"
    VIDEO_STYLE=$style POST_FROM_QUEUE=1 VIDEO_ENGINE=wan DUO=1 REEL_MODE=topics VIDEOS_PER_RUN=1 YT_PRIVACY=public \
      timeout 3000 "$PY" main.py < /dev/null ); rc=$?
  [ "$rc" != 0 ] && echo "::warning::post $mark had a problem (exit $rc, see log above)"
  last[$lang]=$(now)
  if [ "$rc" = 4 ]; then
    # Nothing went out anywhere and the video is back in the queue: free the slot so a later sweep (or the
    # GitHub backup) tries again. The slot was claimed first so the backup can't post it at the same time.
    tries_f="$QUEUE_DIR/.tries_${d}_${h}_${lang}"
    tries=$(( $(cat "$tries_f" 2>/dev/null || echo 0) + 1 )); echo "$tries" > "$tries_f"
    if [ "$tries" -lt "${POST_TRIES:-3}" ]; then
      grep -v "^$mark pc\$" pc_slots.txt > pc_slots.tmp; mv pc_slots.tmp pc_slots.txt
      git add pc_slots.txt && git commit -qm "Retry $mark (nothing was posted, try $tries)" && push_retry
      log "$mark: nothing was posted - slot freed, the next sweep tries again"
      open=$((open + 1))
    else
      log "$mark: nothing was posted after $tries tries - giving up on this slot"
      [ -n "${NTFY_TOPIC:-}" ] && curl -s -H "Title: $lang $h:00 post FAILED" -H "Tags: rotating_light" -H "Priority: high" \
        -d "$mark failed to post $tries times (YouTube and Buffer both refused). The video is still in the queue for the next slot." \
        "https://ntfy.sh/$NTFY_TOPIC" > /dev/null
    fi
  fi
  if [ -n "$(git status --porcelain used_topics*.txt trending*.txt virality_log.csv 2>/dev/null)" ]; then
    git add used_topics*.txt trending*.txt virality_log.csv 2>/dev/null; git commit -qm "Update topic history (PC $mark)"; push_retry
  fi
done 3<<< "$SLOTS"
echo "OPEN=$open"
