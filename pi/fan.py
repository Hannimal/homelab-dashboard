"""The temperature at which a GPIO fan (the gpio-fan overlay) switches on.

The dashboard runs without root, so it only writes the temperature it wants to fan.json in its state
directory. systemd then runs this file as root (homelab-dashboard-fan.path, installed by
`install.sh pi --fan`), which changes that one number on the existing dtoverlay=gpio-fan line of
config.txt and nothing else. The Pi reads config.txt at boot, so a change applies after a restart.
"""
import glob
import json
import os
import re
import stat
import sys

BOOT_CONFIGS = ("/boot/firmware/config.txt", "/boot/config.txt")
REQUEST = "/var/lib/homelab-dashboard/fan.json"
HELPER_UNIT = "/etc/systemd/system/homelab-dashboard-fan.path"
MIN_C, MAX_C = 35, 75          # the Pi slows itself down at 80 °C
DEFAULT_C = 55                 # what the overlay uses when the line has no temp=
LINE = re.compile(r"^([ \t]*dtoverlay=gpio-fan)((?:,[^\s#]*)?)([ \t\r]*(?:#[^\n]*)?)$", re.M)


def valid(temp):
    return type(temp) is int and MIN_C <= temp <= MAX_C


def read_temp(text):
    """The switch-on temperature in °C from config.txt, or None when it has no GPIO fan."""
    found = list(LINE.finditer(text or ""))
    if not found:
        return None
    m = re.search(r",temp=(\d+)", found[-1].group(2))
    return round(int(m.group(1)) / 1000) if m else DEFAULT_C


def with_temp(text, temp):
    """config.txt with the new temperature on its gpio-fan line(s); other settings stay."""
    def change(m):
        params = [p for p in m.group(2).split(",")[1:] if not p.startswith("temp=")]
        return m.group(1) + "".join("," + p for p in params + [f"temp={temp * 1000}"]) + m.group(3)
    return LINE.sub(change, text)


def boot_config():
    return next((p for p in BOOT_CONFIGS if os.path.isfile(p)), None)


def read_config():
    path = boot_config()
    if not path:
        return None
    try:
        with open(path, encoding="utf-8", errors="surrogateescape", newline="") as f:
            return f.read()
    except OSError:
        return None


def running_temps():
    """The fan switch-on temperatures the kernel is using now (°C)."""
    temps = []
    for path in glob.glob("/sys/class/thermal/thermal_zone0/trip_point_*_type"):
        try:
            with open(path, encoding="ascii") as f:
                if f.read().strip() != "active":
                    continue
            with open(path[:-len("type")] + "temp", encoding="ascii") as f:
                temps.append(round(int(f.read()) / 1000))
        except (OSError, ValueError):
            continue
    return temps


def status():
    """What the settings page shows: 'ready', 'no_helper' or 'no_fan', with the temperature."""
    temp = read_temp(read_config())
    if temp is None:
        return {"status": "no_fan"}
    running = running_temps()
    return {"status": "ready" if os.path.exists(HELPER_UNIT) else "no_helper", "temp": temp,
            "pending_restart": bool(running) and temp not in running}


def read_request(path):
    # The file belongs to the unprivileged service: don't follow links or read anything large
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as f:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("not a file")
        data = json.loads(f.read(256))
    if not isinstance(data, dict) or not valid(data.get("temp")):
        raise ValueError(f"temp must be a whole number from {MIN_C} to {MAX_C}")
    return data["temp"]


def apply(request=REQUEST):
    temp = read_request(request)
    path, text = boot_config(), read_config()
    if read_temp(text) is None:
        raise ValueError("config.txt has no dtoverlay=gpio-fan line")
    new = with_temp(text, temp)
    if new == text:
        return
    tmp = path + ".homelab.tmp"
    with open(tmp, "w", encoding="utf-8", errors="surrogateescape", newline="") as f:
        f.write(new)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    print(f"Fan switches on at {temp} C after the next restart")


if __name__ == "__main__":
    try:
        apply()
    except (OSError, ValueError, TypeError, RecursionError) as e:
        sys.exit(f"Fan setting not applied: {e}")
