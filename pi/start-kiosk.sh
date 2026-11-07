#!/usr/bin/env bash
# Started from the login profile on tty1 (no-desktop mode).
# Runs the dashboard in cage, logs everything, retries, and if it keeps failing
# leaves you at a shell with the reason on screen instead of looping silently.
LOG="$HOME/.cache/homelab-kiosk.log"
mkdir -p "$(dirname "$LOG")"

if ! command -v cage >/dev/null; then
  echo "cage is not installed. Re-run ./install-pi.sh" | tee -a "$LOG"
  exit 1
fi

# Hide the mouse pointer. The page hides it with CSS, but the compositor still draws its own over
# the desktop background and between page loads. A theme whose pointer is one transparent pixel fixes that.
ICONS="$HOME/.cache/homelab-icons"
if [ ! -f "$ICONS/blank/cursors/default" ]; then
  mkdir -p "$ICONS/blank/cursors"
  python3 - "$ICONS/blank" << 'PYEOF' || true
import os, struct, sys
root = sys.argv[1]
hdr = struct.pack("<4sIII", b"Xcur", 16, 0x10000, 1)
toc = struct.pack("<III", 0xfffd0002, 1, 28)
img = struct.pack("<IIIIIIIII", 36, 0xfffd0002, 1, 1, 1, 1, 0, 0, 0) + struct.pack("<I", 0)
data = hdr + toc + img
names = ["default", "left_ptr", "arrow", "top_left_arrow", "pointer", "hand1", "hand2", "text", "xterm",
         "watch", "wait", "crosshair", "grab", "grabbing", "move", "fleur", "not-allowed", "progress"]
for n in names:
    with open(os.path.join(root, "cursors", n), "wb") as f:
        f.write(data)
with open(os.path.join(root, "index.theme"), "w") as f:
    f.write("[Icon Theme]\nName=blank\n")
PYEOF
fi
export XCURSOR_PATH="$ICONS" XCURSOR_THEME=blank XCURSOR_SIZE=1

# The log once grew to 24 GB from a repeating message and filled the disk, which stopped the kiosk.
# Keep the last run's log as .1, fold repeated lines into one "(repeated N times)" note, and stop
# writing after 5 MB (the program keeps running; only the logging stops).
[ -f "$LOG" ] && mv -f "$LOG" "$LOG.1"
logcap() {
  python3 -u -c '
import sys
LIMIT, used, last, n = 5 * 1024 * 1024, 0, None, 0
out = open(sys.argv[1], "a")
def emit(t):
    global used
    if used < LIMIT:
        out.write(t); out.flush(); used += len(t)
        if used >= LIMIT:
            out.write("=== log limit reached, further output not saved\n"); out.flush()
for line in sys.stdin:
    if line == last:
        n += 1
        continue
    if n:
        emit("(previous line repeated %d more times)\n" % n)
    n, last = 0, line
    emit(line)
' "$LOG"
}

# Restart whenever the browser ends. Only give up after 3 quick failures in a row (a run that lasted
# a couple of minutes counts as working), so one crash a week never ends in a dead screen.
attempt=0
while [ "$attempt" -lt 3 ]; do
  attempt=$((attempt + 1))
  echo "=== $(date '+%F %T') starting kiosk (attempt $attempt)" >> "$LOG"
  started=$SECONDS
  cage -s -- /opt/homelab-dashboard/kiosk.sh 2>&1 | logcap
  echo "=== cage exited with code ${PIPESTATUS[0]}" >> "$LOG"
  [ $((SECONDS - started)) -ge 120 ] && attempt=0
  sleep 3
done

clear
echo "The dashboard failed to start 3 times. Last lines of $LOG:"
echo
tail -n 25 "$LOG"
echo
echo "Full check: /opt/homelab-dashboard/diagnose.sh"
