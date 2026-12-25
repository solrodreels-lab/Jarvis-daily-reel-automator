#!/usr/bin/env bash
# Schedule finished videos ahead in Buffer (owner's call 2026-12-24: "upload it to Buffer so they are in the app
# ready to post"), for when the PC will be off. For every slot from tomorrow through AHEAD_UNTIL that isn't in
# pc_slots.txt yet, it takes the next queued video (else a reserve video), hosts it and creates the posts in Buffer
# with dueAt = the slot time (YouTube without Buffer: uploaded private with publishAt). The slot is written to
# pc_slots.txt as "<date> <hour> <lang> buffer", so the PC poster and the GitHub backups skip it.
# Buffer's free plan holds about 10 scheduled posts per channel, so keep AHEAD_UNTIL within ~9 days.
# Run on the PC runner (.github/workflows/buffer-ahead.yml): needs the queue on G: and the same env as catch_up.sh.
set -u
cd "$(dirname "$0")/.."
PY="${PY:-$PWD/.venv/bin/python}"
QUEUE_DIR="${QUEUE_DIR:-/mnt/g/Jarvis Wan2.2/queue}"; export QUEUE_DIR
MT=America/Denver
UNTIL="${AHEAD_UNTIL:-2027-01-03}"
log() { echo "[$(TZ=$MT date +%H:%M:%S)] $*"; }
push_retry() { for i in 1 2 3 4 5; do git pull --rebase -q < /dev/null && git push -q && return 0; sleep $((i * 5)); done; return 1; }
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
exec 9>/tmp/jarvis-post.lock
flock -w 3600 9 || { log "the poster is busy - try again later"; exit 1; }
git config user.name "github-actions[bot]"
git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
git pull --rebase -q < /dev/null || true

langs="en"; [ -n "${ES_READY:-}" ] && langs="es en"
n_ok=0; n_fail=0
for lang in $langs; do
  tz=America/New_York; [ "$lang" = es ] && tz=America/Mexico_City
  d=$(TZ=$tz date -d tomorrow +%F)
  while [[ ! "$d" > "$UNTIL" ]]; do
    for h in ${SLOT_HOURS:-20}; do
      mark="$d $h $lang"
      if grep -q "^$mark " pc_slots.txt 2>/dev/null; then d2=1; else d2=0; fi
      if [ "$d2" = 1 ]; then log "$mark is already taken care of"; continue; fi
      style=anime
      if ! ls "$QUEUE_DIR/${lang}_anime"/*.mp4 > /dev/null 2>&1; then
        "$PY" tools/reserve.py use "$QUEUE_DIR" "$lang" "$style" || { log "$mark: no video and no reserve - stopping $lang here"; break 2; }
      fi
      due=$(TZ=$tz date -u -d "$d $(printf %02d $h):00 $(TZ=$tz date -d "$d 12:00" +%z)" +%Y-%m-%dT%H:%M:%S.000Z)
      echo "$mark buffer" >> pc_slots.txt
      git add pc_slots.txt && git commit -qm "Buffer ahead $mark" && push_retry
      log "scheduling $mark for $due"
      ( use_lang "$lang"
        BUFFER_DUE_AT="$due" VIDEO_STYLE=$style POST_FROM_QUEUE=1 VIDEO_ENGINE=wan DUO=1 REEL_MODE=topics VIDEOS_PER_RUN=1 \
          YT_PRIVACY=public timeout 3000 "$PY" main.py < /dev/null ); rc=$?
      if [ "$rc" = 4 ] || [ "$rc" = 3 ]; then
        grep -v "^$mark buffer\$" pc_slots.txt > pc_slots.tmp; mv pc_slots.tmp pc_slots.txt
        git add pc_slots.txt && git commit -qm "Buffer ahead failed for $mark (slot freed)" && push_retry
        log "$mark: nothing was scheduled - slot left for the normal poster"; n_fail=$((n_fail + 1))
      else
        [ "$rc" != 0 ] && echo "::warning::$mark scheduled with a problem (exit $rc, see log above)"
        n_ok=$((n_ok + 1))
      fi
      if [ -n "$(git status --porcelain used_topics*.txt virality_log.csv 2>/dev/null)" ]; then
        git add used_topics*.txt virality_log.csv 2>/dev/null; git commit -qm "Update topic history (Buffer ahead $mark)"; push_retry
      fi
    done
    d=$(date -d "$d + 1 day" +%F)
  done
done
"$PY" tools/reserve.py sync "$QUEUE_DIR" || true
log "scheduled $n_ok slots ahead in Buffer, $n_fail failed"
[ -n "${NTFY_TOPIC:-}" ] && curl -s -H "Title: Buffer: $n_ok posts scheduled ahead" -H "Tags: calendar" \
  -d "Slots through $UNTIL are in Buffer ($n_fail failed and stay with the normal poster)." "https://ntfy.sh/$NTFY_TOPIC" > /dev/null
exit 0
