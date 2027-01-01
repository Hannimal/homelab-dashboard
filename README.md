# Home lab dashboard

[![CI](https://github.com/Hannimal/homelab-dashboard/actions/workflows/ci.yml/badge.svg)](https://github.com/Hannimal/homelab-dashboard/actions/workflows/ci.yml)

A small status screen for a 5" Raspberry Pi display. Each Docker server runs a Glances agent, a lightweight aggregator on the Pi polls them, and a minimal dashboard runs full screen in Chromium.

```
 node-01 ─┐  Glances agent (Docker, :61208)
 node-02 ─┼──────────────►  Pi: server.py (:8080)  ──►  Chromium kiosk on the Waveshare
 node-03 ─┘                 polls every 5 s, works out alerts
```

Nothing to compile and no pip packages: the agent is the official `nicolargo/glances` image, and the Pi side is plain Python 3 plus one HTML file.

<p>
  <img src="docs/screenshot-home.png" alt="Overview: one tile per server with its main problem, CPU, memory and disk" width="49%">
  <img src="docs/screenshot-containers.png" alt="Containers of one server, problems first" width="49%">
</p>
<p>
  <img src="docs/screenshot-server.png" alt="One server: CPU, memory, disk, temperature and containers" width="49%">
  <img src="docs/screenshot-settings.png" alt="Settings: Servers, Wi-Fi and Power, and the Pi's own status" width="49%">
</p>

_Screenshots use the built-in demo data (`python3 server.py --demo`), at the screen's native 800×480._

> **Network use only.** There is no authentication anywhere in this setup. It is designed for a trusted home network. Read [Security notes](#security-notes) before exposing anything.

## Install

Both machines install from this repo with `install.sh`. It clones the repo into `~/homelab-dashboard-src`, runs the right installer, and **running it again updates everything**. Run it as your normal user, not with `sudo`. Docker, `git` access to GitHub and an internet connection are all it needs; `git` is installed for you if missing.

### 0. Get the installer

On each machine, download the installer and read it (it runs with `sudo`, so you should know what it does):

```bash
curl -fsSL https://raw.githubusercontent.com/Hannimal/homelab-dashboard/main/install.sh -o install.sh
less install.sh      # press q to quit. Prefer plain output? Use: cat install.sh
chmod +x install.sh
```

If `less` ever shows `[1]+ Stopped`, it was suspended by Ctrl+Z. Type `fg`, then `q`.

The installer follows `main`. To stay on another branch or a tag, see [Updating](#updating).

### 1. Each of the 3 servers

Pass the Pi's IP so the firewall (`ufw`, when active) opens the agent's port only to the Pi:

```bash
./install.sh server 192.168.1.50      # ← your Pi's IP
```

It finishes with "Agent running on …". Repeat on the other servers. Docker and the Docker Compose plugin must already be installed.

### 2. The Raspberry Pi

No desktop is needed. The recommended base is **Raspberry Pi OS Lite (64-bit)**. The dashboard runs in `cage`, a tiny Wayland compositor that shows a single full-screen app, so there is no desktop, window manager or login screen.

1. Flash Raspberry Pi OS Lite (64-bit) with Raspberry Pi Imager. In Imager's settings, set the hostname, your user and password, Wi-Fi if needed, and turn on SSH.
2. Boot the Pi with the screen attached, SSH in, and run:

```bash
./install.sh pi --console
sudo nano /opt/homelab-dashboard/config.json     # put in your 3 server names and IPs
sudo reboot
```

The first run installs only `python3`, `curl`, `chromium` and `cage` (and `git` if missing), turns on console auto-login, and starts the service. The config you edit picks up changes within a few seconds, so there is no need to re-run anything. Before you reboot, check `curl -fsS localhost:8080/healthz` or run `/opt/homelab-dashboard/diagnose.sh`.

To try the screen before the servers are ready, run `./install.sh pi --demo`. It shows sample data. Run `./install.sh pi` later to switch to real data.

If the Pi already runs the desktop edition, leave out `--console` and the installer adds the dashboard to the desktop's autostart instead.

**Which Pi.** Chromium is the heaviest part of this setup. A Pi 3B+, 4 or 5 runs it comfortably. A Pi Zero 2 W or 3A+ (512 MB) works, but only just.

### Updating

Run the same command again on any machine. It fast-forwards the clone, reinstalls, and keeps your live settings in `/opt/homelab-dashboard/config.json`.

```bash
./install.sh pi --console
./install.sh server 192.168.1.50
```

To follow something other than `main`, set `REPO_REF` to a branch or tag that exists in the repo: `REPO_REF=<branch-or-tag> ./install.sh pi`. `INSTALL_DIR` changes where the clone lives.

**Using a private fork?** Set `REPO_URL` to your fork and give git access with a read-only fine-grained token (`REPO_TOKEN=github_pat_...`), an SSH deploy key (`REPO_URL=git@github.com:you/homelab-dashboard.git`), or `gh auth login`. A token is used for the clone only and is never saved in the clone's settings.

### Without GitHub access (copy from your computer)

If you'd rather push your local checkout straight to a machine over SSH, use `deploy.sh` (see [Working on the code](#working-on-the-code)).

### Backups and SD card recovery

[Set up encrypted backups](docs/backups.md) before the card fails. The optional systemd timer sends both the live config and the saved server list to your NAS over SFTP every night. Keep the age recovery key off the Pi and test a downloaded snapshot before enabling the timer.

For a replacement card, follow [the rebuild guide](docs/rebuild.md). Use `restore.sh --check` to validate first. Replacing existing settings requires `--replace` and creates a private safety copy.

## Using the screen

- **Overview** shows one tile per server: what is wrong, in plain words, the number of problems, plus CPU, memory and the fullest disk. The strip on the left is green when all is well, amber for a problem, red when offline and grey when paused. The line at the top counts the servers in each state. Up to eight servers fit on the screen; more than that scroll.
- **Tap a server** for its own page: CPU, memory, every disk, temperature, uptime, its current problems and how many containers run. **Pause monitoring** is here too (it asks for the PIN).
- **Containers** on that page lists the server's containers, problems first. Tap one to see its CPU, memory and uptime.
- **Problems** lists everything that needs attention. Tap a problem to go to its server.
- **Settings** has the [Dashboard](#changing-settings-on-the-screen), Servers, Wi-Fi and Power pages, and the status of the Pi that runs the dashboard: CPU, memory, disk, temperature, fan, under-voltage warnings, Ethernet and Wi-Fi details, model, system, uptime and load. Fan and power only appear when the Pi exposes them (Pi 4 and 5 with the official fan).
- The screen goes back to Overview after 90 seconds without a touch.

A server turns amber when any of these happen:

- CPU, memory, disk or temperature passes a threshold.
- A container is in any state other than running normally: stopped, restarting, unhealthy, paused or never started. Containers in `expected_stopped` are ignored.

It turns red when its agent stops answering. If the data stops updating, or the Pi service can't be reached, a red bar under the title says so.

## Adding servers from the screen

Install the agent on the new server first (`./install.sh server <Pi's IP>`), then on the screen: **Settings → Servers → PIN → Add server**. Type a name and an IP address or host name, tap **Test** to check that the agent answers, then **Save**. It appears within a few seconds. Tap a server in the list to change, pause or remove it.

**Change the order** under **Settings → Servers → PIN**. Tap the up or down arrow beside a server. Each move saves immediately and the Overview follows on its next refresh. Paused servers can move too. The saved order survives restarts and restores. New servers appear at the end.

**Pause** stops checking a server until you tap **Resume**, for example during maintenance or when a remote site is down on purpose. It stays on the overview, marked "Paused", raises no alerts and is left out of the online count. The pause survives a restart.

The page needs a `pin` in `/opt/homelab-dashboard/config.json`. If you use Wi-Fi settings or the power menu you already have one. Otherwise add it by hand, digits only; no reinstall flag is needed.

**From your computer.** The page only answers the Pi itself, so open it through an SSH tunnel and use your own keyboard:

```bash
ssh -L 8080:127.0.0.1:8080 you@192.168.1.50
# then open http://localhost:8080/#servers
```

The service can't write to `config.json`, so these changes are saved in `/var/lib/homelab-dashboard/servers.json`. You can still edit `hosts` in `config.json`: whatever you change there is applied on top of the saved list. To go back to `config.json` alone, delete `servers.json` and restart the service.

## Monitoring a FreePBX

The Glances agent needs Docker or a recent Python, and FreePBX on CentOS 7 has neither. `pbx-agent/` is a small stand-in that needs only the Python already there (no packages). It reports CPU, memory, disks, temperature and uptime, and lists Asterisk and other services where containers would be, so one that stops raises an alert. From your computer:

```bash
./deploy.sh pbx root@192.168.1.12 192.168.1.50   # the PBX, then the Pi's IP
```

It watches `asterisk`, plus whichever of `httpd`, `mysqld`, `fail2ban-server` and `crond` are running when you install; name processes after the Pi's IP to choose them yourself. Only the Pi can read port 61208. If the FreePBX firewall is on, also allow the Pi to reach that port (**Connectivity > Firewall > Services > Custom Services**). Then add the PBX under **Settings → Servers**.

**A PBX on another network:** give the installer the Pi's public address instead, and forward a free port on the PBX's router to port 61208 of the PBX, allowing only that address. In the FreePBX firewall, enable the custom service for the **External** zone. Add the router's address and the forwarded port on the screen. The reading is not encrypted, and if that public address changes, run the installer again and update the router rule.

To remove it: `systemctl disable --now homelab-agent; rm -rf /opt/homelab-agent /etc/systemd/system/homelab-agent.service`.

## Monitoring a QNAP over SNMP

A QNAP needs nothing installed on it: the Pi reads it with SNMPv3. The screen shows CPU, memory, volumes, system temperature and uptime, and raises alerts for volume, RAID, disk health, disk temperature and a stopped fan. Tested on a TS-269L with QTS 4.3.4.

1. On the NAS, open **Control Panel → Network & File Services → SNMP**, enable SNMPv3, and set a user name, authentication (SHA) and privacy passwords. Use at least 8 characters, without quotes or backslashes.
2. On the Pi, after updating the dashboard:

```bash
sudo python3 /opt/homelab-dashboard/qnap.py 192.168.1.20 --add my-nas
```

It asks for the user name and passwords, reads the NAS once, and saves it in `config.json` only if it answers. The passwords stay in that file, which only root and the dashboard can read (and in `servers.json` once you edit servers on the screen).

**A NAS on another network:** instead of exposing SNMP, run `nas-agent/` on a Docker machine next to the NAS. From your computer:

```bash
./deploy.sh nas user@docker-machine
```

It asks for the NAS and serves its reading on port 61210, read-only and without a password. Forward that port on the router, allowing only your own public address, then add it on the Pi under **Settings → Servers** with the router's address and port 61210.

- A NAS is read every 30 seconds.
- Disk temperature warns at `thresholds.disk_temp_warn` (default 50 °C), volumes at `disk_warn`.
- The disk warning level can differ per server: set **Disk warn %** under **Settings → Servers**, or `"disk_warn": 95` on its entry in `hosts`. Left empty, the server follows `thresholds.disk_warn` (default 85).

## Changing Wi-Fi from the screen

Off by default. To turn it on, install with `--wifi`:

```bash
./install.sh pi --console --wifi
```

This needs **NetworkManager** (the default on Raspberry Pi OS Bookworm and newer; not on older Bullseye images). The installer then:

1. asks you to choose a **PIN** (4 to 8 digits) and stores it as `pin` in `/opt/homelab-dashboard/config.json` (the same PIN also protects the [power menu](#power-menu-reboot-shut-down-restart)),
2. runs the dashboard service as a dedicated login-less user and installs one polkit rule (`/etc/polkit-1/rules.d/50-homelab-dashboard-wifi.rules`) that lets only that user scan for and join Wi-Fi networks. NetworkManager asks polkit before accepting a change, and this is what makes it say yes without root,
3. installs `iw`, so the info panel can show the network name and signal.

On the screen: **Settings → Wi-Fi → PIN → choose a network → type the password → Connect**. Hidden networks are under "Other network…". Open networks connect straight away. Wrong PINs lock the feature for a minute after five tries, and leaving the screen forgets the PIN and password.

Without `--wifi` there is no Wi-Fi button. Ethernet is never touched, so a bad Wi-Fi change can't lock you out of SSH if the cable is plugged in.

> **Not yet tested on real hardware.** The scan, connect and PIN logic is covered by unit tests with a fake NetworkManager, and the screen flow was checked in the built-in demo (`--demo` accepts PIN `1234`), but I haven't run the real `nmcli` path on a Pi. If connecting fails, run `journalctl -u homelab-dashboard -n 50` on the Pi and open an issue with the message.

## Power menu: reboot, shut down, restart

Off by default. To turn it on, install with `--power` (add `--wifi` too if you use that, and run the same flags on later updates; an update without flags keeps whatever you already enabled):

```bash
./install.sh pi --console --power
```

The installer asks for the **PIN** if none is set yet, runs the service as a dedicated login-less user, and installs one polkit rule (`/etc/polkit-1/rules.d/50-homelab-dashboard-power.rules`). That rule lets only that user reboot or power off the machine and restart the `homelab-dashboard` service, and nothing else.

On the screen: **Settings → Power → PIN**, then choose **Reboot**, **Shut down**, **Restart dashboard** or **Reload this page**. Reboot, shut down and restart ask you to confirm first, so a stray tap can't do anything. After a shutdown the Pi stays off until you unplug and replug the power (or press its power button). "Restart dashboard" is handy after changing `listen` or `port`. "Reload this page" needs no permissions.

Wrong PINs lock Wi-Fi settings and the power menu together for a minute after five tries. If a power action says "Not allowed yet", the polkit rule isn't installed: re-run the installer with `--power`. To remove the feature, delete that rules file and re-install without the flag.

## Turning the screen off on a timer

Add a `screen` block to `/opt/homelab-dashboard/config.json` (changes apply within a few seconds, no restart):

```json
"screen": {
  "off_at": "23:00",
  "on_at": "07:00",
  "idle_minutes": 0,
  "wake_seconds": 60,
  "wake_on_alert": false,
  "method": "auto"
}
```

| Key | What it does |
| --- | --- |
| `off_at`, `on_at` | A daily window (24-hour `"HH:MM"`, Pi's clock) in which the screen is asleep. It can cross midnight, as above. Set both or neither. |
| `idle_minutes` | Also sleep after this many minutes without a touch, outside the window. `0` means never. |
| `wake_seconds` | A touch inside the window wakes the screen for this long, then it sleeps again (5 to 3600, default 60). |
| `wake_on_alert` | `true` wakes a sleeping screen when a new alert appears, for `wake_seconds`. Default `false`. |
| `method` | How the real display is switched off: `auto` (try them all), `backlight`, `x11`, `wlr-randr`, `vcgencmd`, or `none` to only black out the page. |

**How it works.** The dashboard page covers itself in black on your schedule, and the first touch wakes it (that touch doesn't press anything underneath). That part works on any display. A small helper (`screen-power.sh`, started with the kiosk) then also tries to switch the real display or backlight off, which saves power and stops a lit-up black panel glowing in a dark room. Whether the helper can do that depends on your screen and compositor:

- `backlight`: panels that expose a backlight (many DSI screens). Needs `brightnessctl`, which the installer adds.
- `x11`: X11 sessions.
- `wlr-randr`: Wayland compositors with output management (labwc, wayfire). Not every minimal kiosk compositor supports it.
- `vcgencmd`: the older firmware driver.

With `"method": "auto"` it tries them in that order and remembers the first one whose command succeeds. **Check which one did:** `cat ~/.cache/homelab-screen.log` on the Pi, or run `/opt/homelab-dashboard/diagnose.sh`. If the log says none worked, the screen still goes black, but the backlight stays on. Set `"method": "none"` to stop the helper trying.

**Panel still glows while asleep?** Some DSI panels accept a backlight level of 0 but stay lit, so `auto` settles on `backlight` and the log looks fine. Set `"method": "wlr-randr"` to switch the whole output off instead. `auto` tries `backlight` first because switching the output off has left Chromium with a grey screen on wake; if the page stops reporting, the helper restarts the browser and says so in the log.

**It can't leave you with a dark screen.** The page reports its state every 30 seconds. If the browser crashes or the service stops, the helper switches the display back on within about two minutes, and it also switches it on when it exits.

## Changing settings on the screen

**Settings > Dashboard** (needs the PIN) has three tabs. Change what you like, then tap **Save**.

| Tab | What you can set |
| --- | --- |
| Screen | The sleep timetable, sleep when not touched, how long a touch wakes it, wake on a new problem, and how the display is turned off. |
| Alerts | The CPU, memory, disk, temperature and NAS drive temperature warning levels, how many checks a problem must last, and how often the servers are checked. |
| Fan | The temperature at which a GPIO fan switches on, see below. |

Screen and alert settings apply within a few seconds. They are saved in `/var/lib/homelab-dashboard/settings.json`, which updates and [backups](docs/backups.md) keep. `config.json` still works: if you edit a value there after saving it on the screen, the file wins.

**Fan.** This is for a fan driven by the `gpio-fan` overlay ([set one up](docs/rebuild.md#fan-control)). Such a fan is only on or off, so there is a switch-on temperature (35 to 75 °C) and no speed. The service has no root access, so turn the control on once:

```bash
./install.sh pi --console --fan
```

That installs a small root helper which changes only the fan temperature in `/boot/firmware/config.txt`. The new temperature applies after the Pi restarts. Use your usual flags next to `--fan`. The fan built into a Pi 5 is not covered.

## Settings (`/opt/homelab-dashboard/config.json` on the Pi)

| Key | What it does |
| --- | --- |
| `hosts` | Name and IP of each server. You can also [add them on the screen](#adding-servers-from-the-screen). |
| `thresholds` | Warning levels for CPU %, memory %, disk % and temperature °C. |
| `hide_containers` | Containers never shown (the agent itself by default). |
| `expected_stopped` | Containers that are allowed to be stopped, such as one-shot backup jobs, so they don't raise alerts. Also accepted inside a single host entry (`"expected_stopped": ["backup"]`) to apply to that host only. |
| `screen` | Sleep schedule and idle timeout for the screen, see [Turning the screen off on a timer](#turning-the-screen-off-on-a-timer). |
| `pin` | The PIN that unlocks the on-screen controls: servers, Wi-Fi settings and the power menu (4+ characters; digits recommended). Empty means they are off. Set by `./install.sh pi --wifi` or `--power`, or edit by hand. The older name `wifi_pin` still works. |
| `alert_confirm_samples` | How many polls in a row a problem must last before it shows (default 2, about 10 s). Stops a value hovering at a threshold from flipping the screen back and forth. Set to 1 for instant alerts. |
| `paused` (per host) | `true` stops monitoring that server without removing it. Same as **Pause** on the Servers page. |
| `disk_mounts` (per host) | Limit which mount points count as disks, e.g. `["/", "/host/data"]`. |
| `listen` / `port` | Where the Pi serves the page. Set `listen` to `"0.0.0.0"` to open the dashboard from your laptop too. |

Edit it on the Pi with `sudo nano /opt/homelab-dashboard/config.json`. Changes apply within a few seconds, with no restart needed. The only exceptions are `listen` and `port`, which need `sudo systemctl restart homelab-dashboard`.

The installer keeps the live config on updates, even if a stale `pi/config.json` is present. A local checkout copy can seed a first install only. `deploy.sh` excludes both local settings files. Edit the live file in `/opt` with sudo. It is owned by `root:homelab-config` with mode 0640. The kiosk reads just the port from `/run/homelab-dashboard/port`. After changing the port, reboot to reopen the kiosk.

If you save invalid JSON, such as a missing quote or a trailing comma, the dashboard keeps running on the last good settings and shows the error in a red bar at the top of the screen.

**Extra data disks.** The agent sees the server's root disk automatically. To include another disk such as `/mnt/data`, uncomment the example volume line in `/opt/homelab-agent/docker-compose.yml` on that server. Then run `docker compose up -d` in that folder. Updating the agent replaces this file, so make the change again after each update.

## The Waveshare 5" display

Most Waveshare 5" screens work out of the box on current Raspberry Pi OS. If yours shows a wrong resolution or a black border:

- **HDMI models:** add `video=HDMI-A-1:800x480M@60` to the end of the single line in `/boot/firmware/cmdline.txt`, then reboot. Touch works over the USB cable.
- **DSI models:** follow the `dtoverlay` line on your model's Waveshare wiki page.

The dashboard scales itself to fit whatever resolution the screen reports, so it never gets cut off.

## Troubleshooting

| Symptom | Check |
| --- | --- |
| A server shows Offline | From the Pi: `curl http://SERVER_IP:61208/api/4/status`. On the server: `docker logs glances-agent`. |
| "Can't reach the dashboard service" | `systemctl status homelab-dashboard` and `journalctl -u homelab-dashboard -n 50` |
| Containers list is empty | The agent can't read Docker. Check that `/var/run/docker.sock` exists on that server. |
| No temperature shown | That machine exposes no CPU sensor to Glances. This is common in VMs, and harmless. |
| Kiosk didn't open after reboot | Over SSH, run `/opt/homelab-dashboard/diagnose.sh`. It checks each piece and prints the fix. The kiosk's own log is `~/.cache/homelab-kiosk.log`. |
| Pi has a desktop installed but you want the console kiosk | `./install.sh pi --console` |
| Screen still glows while asleep | Set `"method": "wlr-randr"` in the `screen` block, see [Turning the screen off on a timer](#turning-the-screen-off-on-a-timer). |
| Screen goes black after a while | `sudo raspi-config` → Display Options → Screen Blanking → No |

## Security notes

This project is meant for a **trusted home network**. What that means in practice:

| Piece | Exposure | What protects it |
| --- | --- | --- |
| Glances API on each server (`:61208`) | Read-only JSON, **no password** | The installer adds a `ufw` rule allowing only the Pi's IP. It prints a warning when it can't (no Pi IP given, or `ufw` missing or inactive). Never expose this port to the internet. |
| NAS agent (`:61210`), optional | Read-only NAS readings (volumes, disk health, load), **no password**. The SNMP passwords stay on that machine and are never sent | Docker publishes the port past `ufw`, so restrict it on the router: if you forward it, allow only your own public address. |
| Agent container | Mounts the Docker socket, so a compromised agent can control Docker on that host. `:ro` does not prevent this, it only stops the socket file being replaced | Image pinned to a specific version, `no-new-privileges`, firewall rule above. Keep the pin updated (Dependabot opens a PR monthly). |
| Dashboard on the Pi (`:8080`) | Shows server names, IPs and container names, **no password** | Listens on `127.0.0.1` by default. Only set `listen` to `0.0.0.0` on a network you trust. Responses carry a strict Content-Security-Policy, `nosniff` and no-referrer headers, and all data is HTML-escaped in the page. |
| Aggregator service | Polls the agents over plain HTTP | Runs as a throwaway user (`DynamicUser`) with no capabilities, a read-only filesystem, a private `/tmp` and only IP, local and netlink sockets allowed (netlink is how it reads network and Wi-Fi status). |
| Screen sleep (`POST /api/screen`) | Lets the page tell the Pi to switch the display off. Worst case someone blanks your screen | Only accepts requests from the Pi itself, same checks as Wi-Fi setup. `screen-power.sh` runs a fixed list of display commands and never anything it receives over the network. A stale or unreachable state means "on". |
| Power menu (opt-in, `--power`) | Can **reboot or power off the Pi** and restart the dashboard service. Worst case someone with the PIN switches it off | Same protections as Wi-Fi setup: off until a PIN is set, only requests from the Pi itself, shared lockout after five wrong PINs, and a confirm step on screen. The commands are a fixed list (`systemctl reboot`, `poweroff`, `restart` of its own unit), nothing from a request is ever put on a command line, and a polkit rule lets only the service user do exactly these things. Each use is logged to the journal. |
| Server list (`POST /api/servers`) | Changes which addresses the Pi polls. Worst case someone with the PIN hides a server or points the Pi at another address | Same protections as Wi-Fi setup: off until a PIN is set, only requests from the Pi itself, shared lockout. Addresses are limited to host names and IPv4. The list is saved in the service's own state folder; `config.json` stays read-only to it. |
| Wi-Fi changes (opt-in, `--wifi`) | Can change the Pi's network. Anyone who gets past it could join the Pi to another network | Disabled until you set a PIN. Only accepts requests that come from the Pi itself (loopback address, matching `Host` and `Origin`, JSON only), so other machines on the LAN and DNS-rebinding web pages are refused even if you set `listen` to `0.0.0.0`. PIN is compared in constant time, with a one-minute lockout after five wrong tries. The password goes to NetworkManager on stdin, never on a command line, and is never logged. The service then runs as a fixed user that polkit lets scan and join networks (four NetworkManager actions, nothing else); the PIN is stored in plain text in `config.json`. |
| `install.sh` | Runs repository code with `sudo` | Read it before running, set `REPO_REF` to a tag you have reviewed, or review changes after `git pull`. Tokens are never written into the clone's remote URL. |

What is **not** in this repo: no credentials, tokens or keys of any kind. Your real `pi/config.json` (which holds your server IPs) is git-ignored. Only `config.example.json` with placeholder addresses is tracked.

Hardening ideas if you want more: put the servers and the Pi on their own VLAN, or tunnel the agent port over WireGuard instead of opening it to the LAN.

To report a vulnerability, see [SECURITY.md](SECURITY.md).

## Working on the code

This folder is a git repository. Your real `pi/config.json`, which holds your IPs, is git-ignored. Only `config.example.json` is tracked.

To push your local checkout to a machine and run its installer without going through GitHub, use `deploy.sh`. It replaces the remote folder each time, so the nested-folder problem with `scp` can't happen.

```bash
./deploy.sh pi you@192.168.1.50 --console
./deploy.sh server you@192.168.1.11 192.168.1.50   # last argument: the Pi's IP, for the firewall rule
```

Re-deploying the Pi keeps your live settings in `/opt/homelab-dashboard/config.json`.

To test the dashboard on your computer without a Pi:

```bash
cd pi && cp config.example.json config.json && python3 server.py --demo
# open http://127.0.0.1:8080
```

Tests (standard library only) and the checks CI runs:

```bash
node --test tests/*.test.js
python3 -m unittest discover -s tests -v
shellcheck -S warning deploy.sh install.sh pi/*.sh servers/*.sh
```

### Layout

| Path | What it is |
| --- | --- |
| `servers/` | Glances agent: `docker-compose.yml`, `glances.conf`, `install-agent.sh` |
| `nas-agent/` | Reads a NAS on another network over SNMP and serves it to the Pi (port 61210) |
| `pi/server.py` | Aggregator. Polls the agents, works out alerts, serves `/api/state` and the page. Standard library only. |
| `pi/web/index.html` | The dashboard, designed at 800×480 |
| `pi/kiosk.sh`, `pi/start-kiosk.sh` | Start Chromium in cage, with logging and retries |
| `pi/backup.sh`, `pi/restore.sh`, `pi/recovery.py` | Encrypted off-device backups and validated restores. See [setup](docs/backups.md) and [rebuild](docs/rebuild.md). |
| `pi/install-pi.sh`, `pi/diagnose.sh` | Pi installer and health check |
| `install.sh` | Install or update a machine from GitHub (clones the repo, runs the installer) |
| `deploy.sh` | Push your local checkout to a machine over SSH and install |
| `pi/web/words.js` | The plain wording for alerts and states (tested in Node) |
| `pi/web/screen.js`, `pi/screen-power.sh` | Sleep rules (tested in Node) and the helper that switches the real display |
| `docs/` | Screenshots used in this README (taken from `--demo`, with deep links such as `/#info`, `/#server=node-01`) |
| `tests/` | Unit tests for the aggregator |
| `.github/workflows/ci.yml` | Runs the tests, ShellCheck and a compose-file check |

## Uninstall

Before removing the Pi installation, verify an off-device backup, then run the following. Revoke the Pi's upload key on the NAS. Review and remove any private files left in `/etc/homelab-dashboard/backup` and `/var/backups/homelab-dashboard` when you no longer need them.

```bash
sudo systemctl disable --now homelab-dashboard-backup.timer
sudo systemctl stop homelab-dashboard-backup.service
sudo rm -f /etc/systemd/system/homelab-dashboard-backup.{service,timer}
sudo systemctl daemon-reload
```

- **Server:** `cd /opt/homelab-agent && sudo docker compose down && sudo rm -rf /opt/homelab-agent`
- **Pi:** `sudo systemctl disable --now homelab-dashboard && sudo rm -rf /opt/homelab-dashboard /var/lib/homelab-dashboard /var/lib/private/homelab-dashboard /etc/systemd/system/homelab-dashboard.service`, then remove the "homelab-dashboard kiosk" block from `~/.profile` (Lite) or the `kiosk.sh` line from `~/.config/labwc/autostart` (desktop). If you used `--wifi` or `--power`, also remove the polkit rules and the service user: `sudo rm -f /etc/polkit-1/rules.d/50-homelab-dashboard-*.rules && sudo userdel homelab-dashboard`. Last, remove the config group: `sudo groupdel homelab-config`.

## License

[MIT](LICENSE)
