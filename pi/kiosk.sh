#!/usr/bin/env bash
# Opens the dashboard full screen. Started automatically at desktop login.
# The service publishes just its port once it has bound the socket.
URL="http://127.0.0.1:8080/"
for _ in $(seq 1 60); do
  PORT="$(cat /run/homelab-dashboard/port 2>/dev/null || true)"
  if [[ "$PORT" =~ ^[0-9]{1,5}$ ]]; then
    URL="http://127.0.0.1:${PORT}/"
    curl -fs "${URL}healthz" >/dev/null 2>&1 && break
  fi
  sleep 1
done

BROWSER="$(command -v chromium || command -v chromium-browser)"
if [ -z "$BROWSER" ]; then
  echo "Chromium not found" >&2; exit 1
fi

# Dedicated Chromium profile for the kiosk. Clear stale locks first: if Chromium
# was killed (power cut) or the hostname changed, the old lock blocks startup.
PROFILE_DIR="$HOME/.cache/homelab-kiosk-chromium"
mkdir -p "$PROFILE_DIR"
rm -f "$PROFILE_DIR"/SingletonLock "$PROFILE_DIR"/SingletonCookie "$PROFILE_DIR"/SingletonSocket

EXTRA=(--user-data-dir="$PROFILE_DIR")
# Running under cage (no desktop): talk Wayland directly
[ -n "${WAYLAND_DISPLAY:-}" ] && EXTRA+=(--ozone-platform=wayland)

# Switches the real display off and on when the dashboard goes to sleep (see "screen" in config.json).
# It stops by itself when this browser exits, and lets only one copy run.
if [ -x /opt/homelab-dashboard/screen-power.sh ]; then
  /opt/homelab-dashboard/screen-power.sh &   # its parent is this shell, which becomes the browser below
fi

exec "$BROWSER" "${EXTRA[@]}" \
  --kiosk "$URL" \
  --incognito \
  --noerrdialogs \
  --disable-infobars \
  --no-first-run \
  --disable-features=Translate,TranslateUI \
  --disable-gpu \
  --disable-pinch \
  --overscroll-history-navigation=0 \
  --check-for-update-interval=31536000 \
  --password-store=basic
