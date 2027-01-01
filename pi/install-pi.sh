#!/usr/bin/env bash
# Installs the home lab dashboard on a Raspberry Pi.
# Works on Raspberry Pi OS Lite (recommended, no desktop) and on the desktop edition.
# Run as your normal desktop user (NOT with sudo); it asks for sudo when needed.
#
#   ./install-pi.sh           # install / update
#   ./install-pi.sh --demo    # install, but show fake data (to test the screen)
#   ./install-pi.sh --console # use the no-desktop kiosk even if a desktop is installed
#   ./install-pi.sh --wifi    # let the screen's Wi-Fi settings change networks (needs NetworkManager)
#   ./install-pi.sh --power   # let the screen's power menu reboot, shut down and restart (PIN-protected)
#   ./install-pi.sh --fan     # let the screen set the temperature at which a GPIO fan switches on
set -euo pipefail

DEST=/opt/homelab-dashboard
SRC="$(cd "$(dirname "$0")" && pwd)"
DEMO_FLAG=""
FORCE_CONSOLE=""
WIFI=""
POWER=""
FAN=""
for arg in "$@"; do
  case "$arg" in
    --demo) DEMO_FLAG=" --demo" ;;
    --console) FORCE_CONSOLE=1 ;;   # no-desktop kiosk even if a desktop is installed
    --wifi) WIFI=1 ;;
    --power) POWER=1 ;;
    --fan) FAN=1 ;;
    *) echo "Unknown option: $arg (use --demo, --console, --wifi, --power and/or --fan)" >&2; exit 1 ;;
  esac
done

if [ "$(id -u)" -eq 0 ]; then
  echo "Run this as your normal desktop user, without sudo." >&2; exit 1
fi
if [ -n "$WIFI" ] && ! command -v nmcli >/dev/null; then
  echo "--wifi needs NetworkManager (nmcli), which this system does not have." >&2
  echo "Raspberry Pi OS Bookworm and newer include it." >&2; exit 1
fi

echo "==> Installing packages"
sudo apt-get update -qq
BROWSER_PKG=chromium
apt-cache show chromium >/dev/null 2>&1 || BROWSER_PKG=chromium-browser
# No desktop installed (Raspberry Pi OS Lite)? Use cage, a tiny kiosk-only Wayland compositor.
HEADLESS=""
if [ -n "$FORCE_CONSOLE" ] || { ! command -v labwc >/dev/null && ! command -v wayfire >/dev/null && ! command -v lxsession >/dev/null; }; then
  HEADLESS=1
  echo "   No desktop found - installing the minimal kiosk mode (cage + Chromium)"
fi
sudo apt-get install -y -qq --no-install-recommends python3 curl snmp "$BROWSER_PKG" ${HEADLESS:+cage}
sudo apt-get install -y -qq brightnessctl wlr-randr 2>/dev/null || echo "   (brightnessctl / wlr-randr not available; screen sleep will only black out the page)"
sudo apt-get install -y -qq iw 2>/dev/null || echo "   (iw not available; the info panel will show less Wi-Fi detail)"
sudo apt-get install -y -qq fonts-inter 2>/dev/null || echo "   (fonts-inter not available; using the system font)"

echo "==> Copying files to $DEST"
sudo mkdir -p "$DEST/web"
sudo cp "$SRC/server.py" "$SRC/qnap.py" "$SRC/fan.py" "$SRC/kiosk.sh" "$SRC/start-kiosk.sh" "$SRC/screen-power.sh" "$SRC/diagnose.sh" "$DEST/"
sudo cp "$SRC"/web/* "$DEST/web/"
# deploy.sh sends a VERSION file; an install from a git checkout works it out here.
if [ -f "$SRC/VERSION" ]; then cat "$SRC/VERSION"; else bash "$SRC/version.sh" 2>/dev/null || echo unknown; fi |
  sudo tee "$DEST/VERSION" >/dev/null
sudo chmod 0644 "$DEST/VERSION"
sudo chmod +x "$DEST/server.py" "$DEST/kiosk.sh" "$DEST/start-kiosk.sh" "$DEST/screen-power.sh" "$DEST/diagnose.sh"
sudo install -m 0755 "$SRC/backup.sh" "$SRC/restore.sh" "$DEST/"
sudo install -m 0644 "$SRC/recovery.py" "$DEST/"
sudo install -m 0644 "$SRC/homelab-dashboard-backup.service" "$SRC/homelab-dashboard-backup.timer" /etc/systemd/system/
# The timer is opt-in. Never replace backup credentials or change its enabled state.
getent group homelab-config >/dev/null || sudo groupadd --system homelab-config

RUN_AS="DynamicUser=yes"
# On-screen controls (Wi-Fi changes, power menu) need the service to be allowed to do one specific thing
# through polkit. A DynamicUser has no stable name to write a rule for, so the service then gets a fixed,
# login-less account. Once a rule from an earlier run exists the account is kept, so updating without
# the flags does not quietly switch a feature off.
CONTROLS=""
if [ -n "$WIFI" ] || [ -n "$POWER" ] || [ -n "$FAN" ] ||
   sudo test -f /etc/polkit-1/rules.d/50-homelab-dashboard-wifi.rules ||
   sudo test -f /etc/polkit-1/rules.d/50-homelab-dashboard-power.rules; then
  CONTROLS=--controls
fi
if ! sudo flock -n "$DEST" python3 -I -B "$SRC/install_config.py" ${CONTROLS:+"$CONTROLS"}; then
  echo "Settings installation failed. If a backup or restore is running, retry when it finishes." >&2
  exit 1
fi
if [ -n "$CONTROLS" ]; then
  echo "==> Setting up on-screen controls"
  # A running DynamicUser also appears in "id". Release it before creating
  # the persistent local account used by the polkit rules.
  if ! getent -s files passwd homelab-dashboard >/dev/null; then
    was_running=""
    if systemctl is-active --quiet homelab-dashboard; then
      sudo systemctl stop homelab-dashboard
      was_running=1
    fi
    if ! sudo useradd --system --no-create-home --shell /usr/sbin/nologin homelab-dashboard; then
      if [ -n "$was_running" ]; then sudo systemctl start homelab-dashboard; fi
      exit 1
    fi
  fi
  sudo gpasswd -d homelab-dashboard netdev >/dev/null 2>&1 || true   # earlier versions added it; polkit ignores it for services
  sudo mkdir -p /etc/polkit-1/rules.d
  RUN_AS="User=homelab-dashboard"
  if [ -n "$WIFI" ]; then
    # NetworkManager asks polkit before anyone may scan or join a network (membership in netdev is
    # not enough: polkit answers "auth required" to a service and NetworkManager says "Not authorized").
    sudo tee /etc/polkit-1/rules.d/50-homelab-dashboard-wifi.rules >/dev/null << 'RULES_EOF'
// Installed by homelab-dashboard (install.sh pi --wifi).
// Lets the dashboard's service user scan for and join Wi-Fi networks, and nothing else.
polkit.addRule(function(action, subject) {
  var allowed = [
    "org.freedesktop.NetworkManager.network-control",
    "org.freedesktop.NetworkManager.wifi.scan",
    "org.freedesktop.NetworkManager.settings.modify.system",
    "org.freedesktop.NetworkManager.settings.modify.own"
  ];
  if (subject.user == "homelab-dashboard" && allowed.indexOf(action.id) !== -1) {
    return polkit.Result.YES;
  }
});
RULES_EOF
  fi
  if [ -n "$POWER" ]; then
    sudo tee /etc/polkit-1/rules.d/50-homelab-dashboard-power.rules >/dev/null << 'RULES_EOF'
// Installed by homelab-dashboard (install.sh pi --power).
// Lets the dashboard's service user reboot or power off this machine, and restart its own service. Nothing else.
polkit.addRule(function(action, subject) {
  if (subject.user != "homelab-dashboard") return;
  var allowed = [
    "org.freedesktop.login1.reboot",
    "org.freedesktop.login1.reboot-multiple-sessions",
    "org.freedesktop.login1.power-off",
    "org.freedesktop.login1.power-off-multiple-sessions"
  ];
  if (allowed.indexOf(action.id) !== -1) {
    return polkit.Result.YES;
  }
  if (action.id == "org.freedesktop.systemd1.manage-units" &&
      action.lookup("unit") == "homelab-dashboard.service" && action.lookup("verb") == "restart") {
    return polkit.Result.YES;
  }
});
RULES_EOF
  fi
fi

# The service can't write config.txt. This root helper changes only the fan temperature in it, when the
# service asks through fan.json. Once installed it is kept up to date without the flag.
if [ -n "$FAN" ] || [ -f /etc/systemd/system/homelab-dashboard-fan.path ]; then
  echo "==> Setting up fan control"
  if ! grep -qs '^[[:space:]]*dtoverlay=gpio-fan' /boot/firmware/config.txt /boot/config.txt; then
    echo "   No GPIO fan is set up yet. See \"Fan control\" in docs/rebuild.md."
  fi
  sudo tee /etc/systemd/system/homelab-dashboard-fan.service >/dev/null << EOF
[Unit]
Description=Apply the dashboard's fan temperature to config.txt

[Service]
Type=oneshot
ExecStart=/usr/bin/python3 -I -B $DEST/fan.py
ProtectSystem=strict
ReadWritePaths=-/boot
ProtectHome=yes
NoNewPrivileges=yes
PrivateTmp=yes
PrivateNetwork=yes
CapabilityBoundingSet=CAP_DAC_OVERRIDE
EOF
  sudo tee /etc/systemd/system/homelab-dashboard-fan.path >/dev/null << 'EOF'
[Unit]
Description=Watch for a new fan temperature from the dashboard

[Path]
PathChanged=/var/lib/homelab-dashboard/fan.json

[Install]
WantedBy=multi-user.target
EOF
  sudo systemctl daemon-reload
  sudo systemctl enable --now homelab-dashboard-fan.path
fi

echo "==> Creating the homelab-dashboard service"
sudo tee /etc/systemd/system/homelab-dashboard.service >/dev/null << EOF
[Unit]
Description=Home lab dashboard aggregator
After=network-online.target
Wants=network-online.target

[Service]
ExecStart=/usr/bin/python3 $DEST/server.py --config $DEST/config.json$DEMO_FLAG
Restart=always
RestartSec=5
$RUN_AS
SupplementaryGroups=homelab-config
UMask=0077
StateDirectory=homelab-dashboard
StateDirectoryMode=0700
RuntimeDirectory=homelab-dashboard
RuntimeDirectoryMode=0755
ProtectSystem=strict
ProtectHome=yes
NoNewPrivileges=yes
PrivateTmp=yes
ProtectKernelTunables=yes
ProtectControlGroups=yes
RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX AF_NETLINK
CapabilityBoundingSet=

[Install]
WantedBy=multi-user.target
EOF
sudo systemctl daemon-reload
sudo systemctl enable --now homelab-dashboard
sudo systemctl restart homelab-dashboard

if [ -n "$HEADLESS" ]; then
  echo "==> Setting up kiosk on the console (no desktop)"
  MARK="# homelab-dashboard kiosk"
  # Remove blocks left by earlier versions from every login file
  for f in "$HOME/.bash_profile" "$HOME/.bash_login" "$HOME/.profile"; do
    [ -f "$f" ] && sed -i "/^$MARK/,/^fi\$/d" "$f"
  done
  # Bash reads only the FIRST of these that exists, so write to that one
  PROFILE_FILE="$HOME/.profile"
  for f in "$HOME/.bash_profile" "$HOME/.bash_login" "$HOME/.profile"; do
    if [ -f "$f" ]; then PROFILE_FILE="$f"; break; fi
  done
  cat >> "$PROFILE_FILE" << EOF
$MARK - starts the dashboard on the physical screen only (not over SSH)
if [ -z "\$WAYLAND_DISPLAY" ] && [ "\$(tty)" = "/dev/tty1" ]; then
  $DEST/start-kiosk.sh
fi
EOF
  echo "   Kiosk start added to $PROFILE_FILE"
  if command -v raspi-config >/dev/null; then
    sudo raspi-config nonint do_boot_behaviour B2 || true   # console auto-login
  else
    echo "   raspi-config not found - enable console auto-login on tty1 manually."
  fi
  # Make sure this user can open the display and touch screen
  sudo usermod -aG video,render,input "$USER" || true
else
  echo "==> Setting up kiosk autostart (desktop)"
  AUTOSTART_LINE="$DEST/kiosk.sh &"
  configured=""
  # labwc (Raspberry Pi OS default since late 2024)
  mkdir -p "$HOME/.config/labwc"
  touch "$HOME/.config/labwc/autostart"
  grep -qF "$DEST/kiosk.sh" "$HOME/.config/labwc/autostart" || echo "$AUTOSTART_LINE" >> "$HOME/.config/labwc/autostart"
  configured="labwc"
  # wayfire (older Bookworm images)
  if [ -f "$HOME/.config/wayfire.ini" ]; then
    if ! grep -qF "$DEST/kiosk.sh" "$HOME/.config/wayfire.ini"; then
      if grep -q '^\[autostart\]' "$HOME/.config/wayfire.ini"; then
        sed -i "/^\[autostart\]/a homelab = $DEST/kiosk.sh" "$HOME/.config/wayfire.ini"
      else
        printf '\n[autostart]\nhomelab = %s/kiosk.sh\n' "$DEST" >> "$HOME/.config/wayfire.ini"
      fi
    fi
    configured="$configured, wayfire"
  fi
  # X11 / LXDE (legacy images)
  if [ -d /etc/xdg/lxsession/LXDE-pi ] || [ -d "$HOME/.config/lxsession" ]; then
    mkdir -p "$HOME/.config/autostart"
    cat > "$HOME/.config/autostart/homelab-dashboard.desktop" << EOF
[Desktop Entry]
Type=Application
Name=Home lab dashboard
Exec=$DEST/kiosk.sh
EOF
    configured="$configured, X11"
  fi
  echo "   Autostart added for: $configured"

  if command -v raspi-config >/dev/null; then
    sudo raspi-config nonint do_boot_behaviour B4 || true   # boot to desktop, logged in
    sudo raspi-config nonint do_blanking 1 || true          # 1 = disable screen blanking
  else
    echo "   raspi-config not found - enable desktop auto-login and disable screen blanking manually."
  fi
fi

echo "==> Checking the service"
for _ in $(seq 1 15); do
  PORT="$(cat /run/homelab-dashboard/port 2>/dev/null || true)"
  if [[ "$PORT" =~ ^[0-9]{1,5}$ ]] && curl -fs "http://127.0.0.1:$PORT/healthz" >/dev/null; then
    echo "Done. Reboot to start the kiosk:  sudo reboot"
    echo "Settings live in $DEST/config.json (edit with: sudo nano $DEST/config.json)."
    echo "You can also add servers on the screen: Settings > Servers (needs a \"pin\" in that file)."
    echo "Changes apply within a few seconds. Updates keep the live config."
    echo "See docs/backups.md to set up encrypted off-device backups."
    exit 0
  fi
  sleep 1
done
echo "The service did not start. Check: journalctl -u homelab-dashboard -n 50" >&2
exit 1
