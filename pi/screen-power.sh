#!/usr/bin/env bash
# Switches the physical display off and on to follow the dashboard's sleep state.
#
# Started by kiosk.sh, so it runs in the same session as the browser (inside cage, or the
# desktop) and can reach the display. The dashboard page decides WHEN to sleep (the "screen"
# block in config.json); this script only carries that out. It never runs anything taken
# from the network: the methods below are fixed, and config.json only picks one of them.
#
# Every switch is logged to ~/.cache/homelab-screen.log, which says which method worked.
DEST=/opt/homelab-dashboard
PORT="$(python3 -c "import json;print(json.load(open('$DEST/config.json')).get('port',8080))" 2>/dev/null || echo 8080)"
URL="http://127.0.0.1:${PORT}/api/screen"
LOG="$HOME/.cache/homelab-screen.log"
mkdir -p "$(dirname "$LOG")"
BL_SAVE="$HOME/.cache/homelab-backlight"
log() { printf '%s %s\n' "$(date '+%F %T')" "$*" >> "$LOG"; }

# One watcher at a time, even if the kiosk restarts
exec 9>"${XDG_RUNTIME_DIR:-/tmp}/homelab-screen.lock"
flock -n 9 || exit 0

active=""    # the method that last worked
current=on   # what we last asked the display to do
method=auto

# power on|off METHOD: try one way of switching the display; success means the command accepted it
power() {
  local want="$1" how="$2" out
  case "$how" in
    wlr-randr)   # Wayland compositors that support output management (labwc, wayfire; not every kiosk compositor)
      command -v wlr-randr >/dev/null || return 1
      out="$(wlr-randr 2>/dev/null | awk '/^[^ ]/{print $1; exit}')"
      [ -n "$out" ] && wlr-randr --output "$out" "--$want" >/dev/null 2>&1 ;;
    backlight)   # panels with a backlight device (many DSI screens, some Waveshare models)
      command -v brightnessctl >/dev/null || return 1
      if [ "$want" = off ]; then
        cur="$(brightnessctl g 2>/dev/null)" || return 1
        # Remember the level to come back to, but never remember "off" itself (that left the panel black for good)
        [ "${cur:-0}" -gt 0 ] && echo "$cur" > "$BL_SAVE"
        brightnessctl -q set 0 >/dev/null 2>&1
      else
        val="$(cat "$BL_SAVE" 2>/dev/null)"
        case "$val" in ''|*[!0-9]*|0) val="$(brightnessctl m 2>/dev/null)" ;; esac
        brightnessctl -q set "${val:-100%}" >/dev/null 2>&1
      fi ;;
    x11)         # X11 sessions
      command -v xset >/dev/null || return 1
      xset dpms force "$want" >/dev/null 2>&1 ;;
    vcgencmd)    # legacy firmware display driver; often accepted but ignored on current KMS systems
      command -v vcgencmd >/dev/null || return 1
      vcgencmd display_power "$([ "$want" = on ] && echo 1 || echo 0)" >/dev/null 2>&1 ;;
    *) return 1 ;;
  esac
}

# apply on|off: use the configured method, or in auto mode the one that worked last, then the others
apply() {
  local want="$1" m
  if [ "$method" != auto ]; then
    if power "$want" "$method"; then active="$method"; log "$want via $method"; return 0; fi
    log "$want via $method FAILED"; return 1
  fi
  if [ -n "$active" ] && power "$want" "$active"; then log "$want via $active"; return 0; fi
  # Backlight first: switching the output itself (wlr-randr) kills Chromium's page on wake (grey screen)
  for m in backlight x11 wlr-randr vcgencmd; do
    if power "$want" "$m"; then active="$m"; log "$want via $m"; return 0; fi
  done
  log "$want: none of backlight, x11, wlr-randr, vcgencmd worked (the dashboard still goes black)"
  return 1
}

# Never leave the display off if this watcher stops
trap '[ "$current" = off ] && apply on' EXIT

# Waits up to $1 seconds for a touch (or any input) straight from the kernel, so a sleeping display
# wakes even if the browser never sees the touch. Prints the device that woke it. Needs the "input" group.
wait_for_touch() {
  python3 - "$1" << 'PYEOF' 2>/dev/null
import glob, os, select, sys
fds = {}
for path in glob.glob("/dev/input/event*"):
    try:
        fds[os.open(path, os.O_RDONLY | os.O_NONBLOCK)] = path
    except OSError:
        pass
if not fds:
    sys.exit(2)   # no access: the caller falls back to the page's own touch handling
ready, _, _ = select.select(list(fds), [], [], float(sys.argv[1]))
if ready:
    print(fds[ready[0]])
    sys.exit(0)
sys.exit(1)
PYEOF
}

log "watcher started (method from config: ${method})"
# The display may have been left dark by an earlier run that was killed: start from a known state
apply on >/dev/null 2>&1
tick=0; seen_fresh=0; stale_n=0
# Stop when the browser (our parent, since kiosk.sh exec's into it) goes away
while kill -0 "$PPID" 2>/dev/null; do
  json="$(curl -fs --max-time 3 "$URL" 2>/dev/null)" || json=""
  want="$(printf '%s' "$json" | sed -n 's/.*"state": *"\([a-z]*\)".*/\1/p')"
  m="$(printf '%s' "$json" | sed -n 's/.*"method": *"\([a-z0-9-]*\)".*/\1/p')"
  method="${m:-auto}"
  # Watchdog: a healthy page reports at least every 30 s. If it goes quiet (the browser's renderer died but the
  # process lives on, leaving a grey screen), restart the browser. Only after we have seen it report once,
  # because before that the age counts from when the service started.
  age="$(printf '%s' "$json" | sed -n 's/.*"age": *\([0-9]*\).*/\1/p')"
  if [ -n "$age" ]; then
    if [ "$age" -lt 60 ]; then seen_fresh=1; stale_n=0
    elif [ "$age" -ge 150 ] && [ "$seen_fresh" = 1 ]; then
      stale_n=$((stale_n + 1))
      if [ "$stale_n" -ge 3 ]; then
        log "page has not reported for ${age}s: restarting the browser"
        [ "$current" = off ] && apply on
        kill "$PPID" 2>/dev/null; sleep 2; kill -9 "$PPID" 2>/dev/null
        exit 0
      fi
    fi
  fi
  [ "$want" = off ] || want=on     # server unreachable or unclear: fail safe to "on"
  if [ "$method" != none ] && [ "$want" != "$current" ]; then
    apply "$want"
    current="$want"
  fi
  tick=$((tick + 1))
  # Self-heal: the page says "on" but a backlight panel is still dark (a missed switch-on)
  if [ "$current" = on ] && [ "$active" = backlight ] && [ $((tick % 10)) -eq 0 ] \
     && [ "$(brightnessctl g 2>/dev/null)" = 0 ]; then
    log "backlight was still at 0 while awake: switching it on again"
    power on backlight
  fi
  if [ "$current" = off ] && [ "$method" != none ]; then
    # Asleep: wait for a touch in the kernel, not in the page. The page cannot see touches while the display is off.
    dev="$(wait_for_touch 2)"; rc=$?
    if [ $rc -eq 0 ]; then
      log "touch on ${dev}: waking"
      apply on
      current=on
      curl -fs --max-time 3 -X POST -H 'Content-Type: application/json' -d '{}' "${URL}/wake" >/dev/null 2>&1
    elif [ $rc -ne 1 ]; then
      sleep 2   # no access to /dev/input: wake by the page's own touch handling
    fi
  else
    sleep 2
  fi
done
