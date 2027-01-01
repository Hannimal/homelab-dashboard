#!/usr/bin/env bash
# Installs the dashboard agent on a FreePBX box (CentOS 7), without installing any package.
# Usage: ./install.sh PI_IP [SERVICE...]     (as root)
#   PI_IP    - the only address allowed to read the agent, as the PBX sees it. If the Pi
#              comes in through a router port forward, that is the Pi's public address.
#   SERVICE  - processes that must stay running. Default: asterisk, plus whichever
#              of httpd, mysqld, fail2ban-server and crond are running now.
set -euo pipefail

DEST=/opt/homelab-agent
UNIT=/etc/systemd/system/homelab-agent.service
cd "$(dirname "$0")"

if [ "$(id -u)" -ne 0 ]; then
  echo "Run as root: sudo ./install.sh PI_IP" >&2; exit 1
fi
PI_IP="${1:-}"
if ! [[ "$PI_IP" =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}$ ]]; then
  echo "Give the dashboard Pi's IP: ./install.sh 192.168.1.50" >&2; exit 1
fi
shift
PYTHON="$(command -v python3 || command -v python || true)"
[ -n "$PYTHON" ] || { echo "Python is not installed." >&2; exit 1; }

services=("$@")
if [ "${#services[@]}" -eq 0 ]; then
  services=(asterisk)
  for name in httpd mysqld fail2ban-server crond; do
    if pgrep -f "(^|/| )$name( |\$)" >/dev/null; then services+=("$name"); fi
  done
fi
args="--allow $PI_IP"
for name in "${services[@]}"; do
  [[ "$name" =~ ^[A-Za-z0-9_.-]+$ ]] || { echo "Not a process name: $name" >&2; exit 1; }
  args="$args --service $name"
done

mkdir -p "$DEST"
install -m 644 agent.py "$DEST/agent.py"
cat > "$UNIT" <<EOF
[Unit]
Description=Status agent for the home lab dashboard
After=network.target

[Service]
ExecStart=$PYTHON -u $DEST/agent.py $args
User=nobody
Restart=always
RestartSec=5
NoNewPrivileges=true
ProtectSystem=full
ProtectHome=true
PrivateTmp=true

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable homelab-agent >/dev/null 2>&1
systemctl restart homelab-agent

echo -n "Waiting for the agent"
for _ in $(seq 1 15); do
  if curl -fs http://127.0.0.1:61208/api/4/mem >/dev/null 2>&1; then
    echo " - ready."
    echo "Watching: ${services[*]}"
    echo "Only $PI_IP can read port 61208."
    echo "If the FreePBX firewall is on, it must also let $PI_IP reach TCP port 61208:"
    echo "  Connectivity > Firewall > Services > Custom Services."
    exit 0
  fi
  echo -n "."; sleep 1
done
echo
echo "The agent did not answer. Check: journalctl -u homelab-agent" >&2
exit 1
