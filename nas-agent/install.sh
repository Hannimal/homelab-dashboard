#!/usr/bin/env bash
# Builds the NAS agent, asks for the NAS if it is not set up yet, and starts it.
# Run it as a user who may use docker, or with sudo: ./install.sh   (--setup asks again)
set -euo pipefail
cd "$(dirname "$0")"

# With sudo, the container still runs as the person who called it, not as root
uid="${SUDO_UID:-$(id -u)}"
gid="${SUDO_GID:-$(id -g)}"
mkdir -p data
chown "$uid:$gid" data
chmod 700 data
printf 'AGENT_UID=%s\nAGENT_GID=%s\n' "$uid" "$gid" > .env
docker compose build
if [ ! -f data/nas.json ] || [ "${1:-}" = "--setup" ]; then
  docker compose run --rm --no-deps nas-agent python3 -B /app/agent.py --setup
fi
docker compose up -d --force-recreate
echo "Running on port 61210."
