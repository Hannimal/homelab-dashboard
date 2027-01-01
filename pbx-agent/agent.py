#!/usr/bin/env python
"""
Stand-in for a Glances agent on a FreePBX box, where Docker and current Glances don't run.

Serves the few Glances paths the dashboard reads, so the PBX is added on the Servers
screen like any other server. The services given with --service are listed as its
containers, so one that stops raises an alert. Read-only, no packages to install,
and it runs on Python 2.7 (CentOS 7) as well as 3.

    python agent.py --allow 192.168.1.50 --service asterisk --service httpd
"""

import argparse
import glob
import json
import multiprocessing
import os
import threading
import time

try:
    from BaseHTTPServer import BaseHTTPRequestHandler, HTTPServer
    from SocketServer import ThreadingMixIn
except ImportError:
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from socketserver import ThreadingMixIn

DISK_TYPES = ("ext2", "ext3", "ext4", "xfs", "btrfs")
CPU_SENSORS = ("coretemp", "k10temp")
SAMPLE_SECONDS = 5


def read_file(path):
    try:
        with open(path, "rb") as f:
            return f.read().decode("utf-8", "replace")
    except (IOError, OSError):
        return ""


def cpu_times(text):
    """(busy, total) jiffies from the first line of /proc/stat."""
    values = [int(v) for v in text.split("\n", 1)[0].split()[1:9]]
    total = sum(values)
    return total - sum(values[3:5]), total   # idle and iowait are not busy


def cpu_percent(before, after):
    total = after[1] - before[1]
    return round(100.0 * (after[0] - before[0]) / total, 1) if total > 0 else 0.0


def memory(text):
    info = {}
    for line in text.splitlines():
        key, _, rest = line.partition(":")
        if rest:
            info[key] = int(rest.split()[0]) * 1024
    total = info.get("MemTotal", 0)
    free = info.get("MemAvailable",
                    info.get("MemFree", 0) + info.get("Buffers", 0) + info.get("Cached", 0))
    used = max(0, total - free)
    return {"total": total, "used": used, "percent": round(100.0 * used / total, 1) if total else 0.0}


def disks(mounts, statvfs=os.statvfs):
    out = []
    for line in mounts.splitlines():
        parts = line.split()
        if len(parts) < 3 or parts[2] not in DISK_TYPES or parts[1].startswith("/boot"):
            continue
        device, mount, kind = parts[0], parts[1].replace("\\040", " "), parts[2]
        try:
            st = statvfs(mount)
        except OSError:
            continue
        used = (st.f_blocks - st.f_bfree) * st.f_frsize
        free = st.f_bavail * st.f_frsize   # what df counts: without the blocks kept for root
        if used + free:
            out.append({"device_name": device, "mnt_point": mount, "fs_type": kind,
                        "size": st.f_blocks * st.f_frsize, "used": used,
                        "percent": round(100.0 * used / (used + free), 1)})
    return out


def duration(seconds):
    """The str(timedelta) shape Glances uses for uptime: "3 days, 4:05:12"."""
    days, rest = divmod(int(seconds), 86400)
    clock = "%d:%02d:%02d" % (rest // 3600, rest % 3600 // 60, rest % 60)
    return "%d day%s, %s" % (days, "" if days == 1 else "s", clock) if days else clock


def age(seconds):
    for size, unit in ((86400, "day"), (3600, "hour"), (60, "minute")):
        if seconds >= size:
            n = int(seconds // size)
            return "%d %s%s" % (n, unit, "" if n == 1 else "s")
    return "just now"


def processes(proc="/proc"):
    """[(names, pid folder)]: a script such as fail2ban is known by its second argument."""
    out = []
    for folder in glob.glob(os.path.join(proc, "[0-9]*")):
        args = read_file(os.path.join(folder, "cmdline")).split("\0")[:2]
        names = set(os.path.basename(a) for a in args if a)
        names.add(read_file(os.path.join(folder, "comm")).strip())
        out.append((names, folder))
    return out


def services(wanted, proc="/proc"):
    """One "container" per service, running if any process has that name."""
    running = processes(proc)
    uptime = float((read_file(os.path.join(proc, "uptime")) or "0").split()[0])
    ticks = os.sysconf("SC_CLK_TCK")
    out = []
    for name in wanted:
        short = name[:15]   # the kernel cuts comm to 15 characters
        found = [folder for names, folder in running if name in names or short in names]
        if not found:
            out.append({"name": name, "status": "stopped"})
            continue
        rss, started = 0, None
        for folder in found:
            for line in read_file(os.path.join(folder, "status")).splitlines():
                if line.startswith("VmRSS:"):
                    rss += int(line.split()[1]) * 1024
            stat = read_file(os.path.join(folder, "stat")).rpartition(")")[2].split()
            if len(stat) > 19:
                since = float(stat[19]) / ticks
                started = since if started is None else min(started, since)
        out.append({"name": name, "status": "running", "memory_usage": rss,
                    "uptime": "" if started is None else age(uptime - started)})
    return out


def sensors(root="/sys/class/hwmon"):
    out = []
    for hwmon in glob.glob(os.path.join(root, "hwmon*")):
        # CentOS 7 keeps the readings one level down, in device/
        for folder in (hwmon, os.path.join(hwmon, "device")):
            if read_file(os.path.join(folder, "name")).strip() not in CPU_SENSORS:
                continue
            for path in glob.glob(os.path.join(folder, "temp*_input")):
                try:
                    value = int(read_file(path)) / 1000.0
                except ValueError:
                    continue
                out.append({"type": "temperature_core", "label": os.path.basename(path), "value": value})
    return out


class Agent(object):
    def __init__(self, wanted):
        self.wanted = wanted
        self.cpu = 0.0
        self.sample = cpu_times(read_file("/proc/stat"))

    def watch_cpu(self):
        while True:
            time.sleep(SAMPLE_SECONDS)
            now = cpu_times(read_file("/proc/stat"))
            self.cpu, self.sample = cpu_percent(self.sample, now), now

    def answer(self, path):
        """(status, body) for a request."""
        if path == "/api/4/cpu":
            return 200, {"total": self.cpu, "cpucore": multiprocessing.cpu_count()}
        if path == "/api/4/mem":
            return 200, memory(read_file("/proc/meminfo"))
        if path == "/api/4/fs":
            return 200, disks(read_file("/proc/mounts"))
        if path == "/api/4/uptime":
            return 200, duration(float(read_file("/proc/uptime").split()[0]))
        if path == "/api/4/load":
            return 200, {"min1": round(os.getloadavg()[0], 2)}
        if path == "/api/4/sensors":
            return 200, sensors()
        if path == "/api/4/containers":
            return 200, services(self.wanted)
        return 404, {}


def make_handler(agent, allow):
    allowed = set(allow) | {"127.0.0.1"}

    class Handler(BaseHTTPRequestHandler):
        timeout = 10

        def do_GET(self):
            who = self.client_address[0]
            if who not in allowed:
                print("Refused %s (not given with --allow)" % who)
                status, body = 403, {}
            else:
                status, body = agent.answer(self.path)
            data = json.dumps(body).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    return Handler


class Server(ThreadingMixIn, HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def main():
    ap = argparse.ArgumentParser(description="Serve this PBX's status to the dashboard")
    ap.add_argument("--allow", action="append", default=[], metavar="IP",
                    help="an address that may read it (the dashboard Pi)")
    ap.add_argument("--service", action="append", default=[], metavar="NAME",
                    help="a process that should always be running")
    ap.add_argument("--port", type=int, default=61208)
    args = ap.parse_args()
    agent = Agent(args.service)
    watcher = threading.Thread(target=agent.watch_cpu)
    watcher.daemon = True
    watcher.start()
    Server(("0.0.0.0", args.port), make_handler(agent, args.allow)).serve_forever()


if __name__ == "__main__":
    main()
