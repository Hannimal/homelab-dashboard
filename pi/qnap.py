#!/usr/bin/env python3
"""
Read a QNAP NAS over SNMPv3, so nothing has to be installed on it.

A server is polled this way when its entry in config.json has an "snmp" section:

    {"name": "nas", "address": "192.168.1.20",
     "snmp": {"user": "...", "auth_password": "...", "priv_password": "...",
              "auth_protocol": "SHA", "priv_protocol": "DES", "port": 161}}

It needs the net-snmp tools (apt install snmp). To try the settings by hand:

    python3 qnap.py 192.168.1.20                          # only read it and print the result
    sudo python3 qnap.py 192.168.1.20 --add NAME          # read it, then save it in config.json

Both ask for the user name and passwords, so they are never typed on a command line.
"""

import argparse
import atexit
import getpass
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time

HOST_MIB = "1.3.6.1.2.1.25"
QNAP = "1.3.6.1.4.1.24681.1"
UPTIME = f"{HOST_MIB}.1.1"
STORAGE = f"{HOST_MIB}.2.3.1"        # descr .3, unit .4, size .5, used .6
PROCESSORS = f"{HOST_MIB}.3.3.1.1"
CPU = f"{QNAP}.2.1"
DISKS = f"{QNAP}.3.11.1"             # name .2, temp .3, status .4, SMART .7
FANS = f"{QNAP}.3.15.1"              # name .2, RPM .3
VOLUMES = f"{QNAP}.3.17.1"           # description .2, total KB .4, free KB .5, status .6
SYSTEM = f"{QNAP}.4.1.1.1.1.1.2.1"   # system temperature .7
RAIDS = f"{QNAP}.4.1.1.1.2.1.2.1"    # status .5, level .7
VOLUME_NAMES = f"{QNAP}.4.1.1.1.2.3.2.1.8"
OPTIONAL = (STORAGE, PROCESSORS, CPU, DISKS, FANS, VOLUMES, SYSTEM, RAIDS, VOLUME_NAMES)

NO_DISK = -5          # an empty bay
REFRESH_SECONDS = 30  # a NAS answers slowly, and asking about its disks too often keeps them awake

_conf_dirs = {}
_cache = {}           # key -> {"at": when read, "data": result, "busy": a read is running}
_lock = threading.Lock()


class SnmpError(Exception):
    pass


def check_settings(snmp):
    """Raise ValueError for settings that could not work or would break the snmp.conf file."""
    if not isinstance(snmp, dict):
        raise ValueError('"snmp" must be a section with "user" and "auth_password"')
    for key in ("user", "auth_password", "priv_password"):
        value = snmp.get(key, "")
        if not isinstance(value, str) or any(c in value for c in '"\\\r\n'):
            raise ValueError(f'snmp "{key}" must be text without quotes or backslashes')
    if not re.fullmatch(r"\S+", snmp.get("user", "")):
        raise ValueError('snmp "user" is missing or has spaces')
    for key in ("auth_password", "priv_password"):
        if (key == "auth_password" or snmp.get(key)) and len(snmp.get(key, "")) < 8:
            raise ValueError(f'snmp "{key}" needs at least 8 characters')
    if snmp.get("auth_protocol", "SHA") not in ("SHA", "MD5"):
        raise ValueError('snmp "auth_protocol" must be SHA or MD5')
    if snmp.get("priv_protocol", "DES") not in ("DES", "AES"):
        raise ValueError('snmp "priv_protocol" must be DES or AES')
    port = snmp.get("port", 161)
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError('snmp "port" must be between 1 and 65535')


def snmp_conf(snmp):
    private = bool(snmp.get("priv_password"))
    lines = ["defVersion 3",
             f"defSecurityLevel {'authPriv' if private else 'authNoPriv'}",
             f"defSecurityName {snmp['user']}",
             f"defAuthType {snmp.get('auth_protocol', 'SHA')}",
             f"defAuthPassphrase \"{snmp['auth_password']}\""]
    if private:
        lines += [f"defPrivType {snmp.get('priv_protocol', 'DES')}",
                  f"defPrivPassphrase \"{snmp['priv_password']}\""]
    return "\n".join(lines) + "\n"


def conf_dir(snmp):
    """A private folder holding these credentials, so passwords never appear on a command line."""
    text = snmp_conf(snmp)
    key = hashlib.sha256(text.encode()).hexdigest()
    with _lock:
        path = _conf_dirs.get(key)
        if path is None or not os.path.exists(os.path.join(path, "snmp.conf")):
            path = tempfile.mkdtemp(prefix="homelab-snmp-")   # mode 0700
            with open(os.path.join(path, "snmp.conf"), "w", encoding="utf-8") as f:
                f.write(text)
            atexit.register(shutil.rmtree, path, True)
            _conf_dirs[key] = path
    return path


def parse_walk(text, base):
    """{"2.1": value} for the lines of `snmpwalk -OnQ` output below `base`."""
    rows = {}
    prefix = f".{base}."
    for line in text.splitlines():
        oid, sep, value = line.partition(" = ")
        if not sep or not oid.startswith(prefix) or value.startswith("No Such"):
            continue
        rows[oid[len(prefix):]] = value.strip().strip('"')
    return rows


def walk(target, snmp, oid, timeout):
    folder = conf_dir(snmp)
    env = {**os.environ, "SNMPCONFPATH": folder, "SNMP_PERSISTENT_DIR": folder, "MIBS": ""}
    cmd = ["snmpwalk", "-OnQeUt", "-t", str(timeout), "-r", "1", target, f".{oid}"]
    try:
        done = subprocess.run(cmd, env=env, capture_output=True, text=True, errors="replace",
                              timeout=timeout * 2 + 10)
    except FileNotFoundError:
        raise SnmpError("The SNMP tools are missing (apt install snmp)") from None
    except subprocess.TimeoutExpired:
        raise SnmpError("SNMP timed out") from None
    if done.returncode != 0:
        lines = done.stderr.strip().splitlines()
        raise SnmpError(lines[-1] if lines else "SNMP request failed")
    return parse_walk(done.stdout, oid)


def read_tables(address, snmp, timeout):
    """All the tables. Fails only if the NAS does not answer at all."""
    target = f"udp:{address}:{snmp.get('port', 161)}"
    tables = {UPTIME: walk(target, snmp, UPTIME, timeout)}
    if not tables[UPTIME]:
        raise SnmpError("SNMP answers, but without an uptime")
    for oid in OPTIONAL:
        try:
            tables[oid] = walk(target, snmp, oid, timeout)
        except SnmpError:
            tables[oid] = {}
    if not tables[STORAGE] or not tables[CPU]:
        raise SnmpError("This does not look like a QNAP, or it stopped answering")
    return tables


def number(text):
    """The leading number of "2.10 %", "32 C/89 F" or "657888469"; None if there is none."""
    match = re.match(r"\s*(-?\d+(?:\.\d+)?)", text or "")
    return float(match.group(1)) if match else None


def rows(table):
    """{"<column>.<row>": value} -> [{column: value}], in row order."""
    out = {}
    for key, value in table.items():
        column, _, row = key.partition(".")
        out.setdefault(row, {})[column] = value
    return [out[row] for row in sorted(out, key=lambda r: [int(p) for p in r.split(".") if p.isdigit()])]


def memory(storage):
    """(used, total) bytes, not counting buffers and cache as used."""
    entries = {e.get("3"): e for e in rows(storage)}

    def size(name, column):
        e = entries.get(name) or {}
        return (number(e.get(column)) or 0) * (number(e.get("4")) or 0)

    total = size("Physical memory", "5")
    used = size("Physical memory", "6") - size("Memory buffers", "6") - size("Cached memory", "6")
    return int(max(0, used)), int(total)


def parse(tables, disk_temp_warn):
    """Turn the raw tables into the numbers and problems the dashboard shows."""
    used, total = memory(tables[STORAGE])
    uptime = number(tables[UPTIME].get("0"))
    temp = number(tables[SYSTEM].get("7.1"))
    problems = []   # (stable key, text)

    names = [tables[VOLUME_NAMES][k] for k in sorted(tables[VOLUME_NAMES], key=lambda k: int(k))]
    volumes = []
    for i, vol in enumerate(rows(tables[VOLUMES])):
        name = names[i] if i < len(names) else str(i + 1)
        size, free, status = number(vol.get("4")), number(vol.get("5")), vol.get("6", "")
        if size and free is not None:
            volumes.append({"mount": name, "pct": round((size - free) / size * 100, 2),
                            "used": int((size - free) * 1024), "size": int(size * 1024)})
        if status and status != "Ready":
            problems.append((f"volume:{name}", f"Volume {name} is {status}"))

    for i, raid in enumerate(rows(tables[RAIDS])):
        status = raid.get("5", "")
        if status and status != "Ready":
            problems.append((f"raid:{i}", f"RAID group {i + 1} ({raid.get('7', 'RAID')}) is {status}"))

    for disk in rows(tables[DISKS]):
        name, state = disk.get("2", "Disk"), number(disk.get("4"))
        if state == NO_DISK:
            continue
        smart, heat = disk.get("7", ""), number(disk.get("3"))
        if state not in (None, 0):
            problems.append((f"drive:{name}", f"{name} is not ready (status {state:.0f})"))
        elif smart and smart != "GOOD":
            problems.append((f"drive:{name}", f"{name} health is {smart}"))
        if heat is not None and heat >= disk_temp_warn:
            problems.append((f"drivetemp:{name}", f"{name} temperature {heat:.0f}°C"))

    for fan in rows(tables[FANS]):
        if number(fan.get("3")) == 0:
            name = fan.get("2", "Fan")
            problems.append((f"fan:{name}", f"{name} has stopped"))

    return {
        "cpu": round(number(tables[CPU].get("0")) or 0.0, 1),
        "cores": len(tables[PROCESSORS]) or None,
        "mem_used": used, "mem_total": total,
        "mem_pct": round(used / total * 100, 1) if total else 0.0,
        "uptime_seconds": int(uptime / 100) if uptime is not None else None,   # hundredths of a second
        "disks": sorted(volumes, key=lambda d: -d["pct"]),
        "temp": int(temp) if temp and temp > 0 else None,
        "problems": problems,
    }


def _refresh(entry, address, snmp, timeout, disk_temp_warn):
    try:
        entry["data"] = parse(read_tables(address, snmp, timeout), disk_temp_warn)
    except Exception as e:   # whatever goes wrong, this one server is offline, not the dashboard
        entry["data"] = {"error": str(e)}
    entry["at"] = time.monotonic()
    entry["busy"] = False


def read(address, snmp, timeout, disk_temp_warn):
    """The latest reading, or {"error": ...}. Only the first call for a NAS waits for it."""
    try:
        check_settings(snmp)
    except ValueError as e:
        return {"error": str(e)}
    key = (address, json.dumps(snmp, sort_keys=True), disk_temp_warn)
    with _lock:
        entry = _cache.setdefault(key, {"at": None, "data": None, "busy": False})
        due = not entry["busy"] and (entry["at"] is None or time.monotonic() - entry["at"] >= REFRESH_SECONDS)
        if due:
            entry["busy"] = True
    if due:
        if entry["data"] is None:
            _refresh(entry, address, snmp, timeout, disk_temp_warn)
        else:
            threading.Thread(target=_refresh, args=(entry, address, snmp, timeout, disk_temp_warn),
                             daemon=True).start()
    return entry["data"] or {"error": "Still waiting for the first answer"}


def add_to_config(path, name, address, snmp):
    """Add or replace one server in config.json, keeping its owner and permissions."""
    with open(path, encoding="utf-8") as f:
        cfg = json.load(f)
    host = {"name": name, "address": address, "snmp": snmp}
    old = next((h for h in cfg["hosts"] if h["name"] == name), None)
    cfg["hosts"] = [{**h, **host} if h is old else h for h in cfg["hosts"]] + ([] if old else [host])
    info = os.stat(path)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(os.path.abspath(path)))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2, ensure_ascii=False)
            f.write("\n")
            os.fchown(f.fileno(), info.st_uid, info.st_gid)
            os.fchmod(f.fileno(), info.st_mode & 0o777)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def main():
    ap = argparse.ArgumentParser(description="Read a QNAP over SNMPv3")
    ap.add_argument("address")
    ap.add_argument("--port", type=int, default=161)
    ap.add_argument("--add", metavar="NAME", help="save the server in config.json once it answers")
    ap.add_argument("--config", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json"))
    args = ap.parse_args()
    if args.add and not os.access(args.config, os.W_OK):
        raise SystemExit(f"Can't write {args.config}. Run this with sudo.")

    snmp = {"user": input("SNMP user name: "),
            "auth_protocol": (input("Authentication protocol, MD5 or SHA [SHA]: ") or "SHA").upper(),
            "auth_password": getpass.getpass("Authentication password: "),
            "priv_protocol": (input("Privacy protocol, DES or AES [DES]: ") or "DES").upper(),
            "priv_password": getpass.getpass("Privacy password (empty for none): ")}
    if args.port != 161:
        snmp["port"] = args.port
    data = read(args.address, snmp, 5, 50)
    print(json.dumps(data, indent=2, ensure_ascii=False))
    if "error" in data:
        raise SystemExit(1)
    if args.add:
        add_to_config(args.config, args.add, args.address, snmp)
        print(f"Saved {args.add} in {args.config}. The dashboard picks it up by itself.")


if __name__ == "__main__":
    main()
