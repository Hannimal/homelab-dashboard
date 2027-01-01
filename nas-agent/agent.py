#!/usr/bin/env python3
"""
Stand-in for a Glances agent on a NAS that the Pi can't reach itself.

It reads the NAS over SNMP (with pi/qnap.py) from a machine on the same network,
and serves the reading on the few Glances paths the dashboard asks for, so the
NAS is added on the Servers screen like any other server. Read-only, and the
SNMP passwords are never sent.

    python3 agent.py --setup     # ask for the NAS and save it
    python3 agent.py             # serve it
"""

import argparse
import getpass
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import qnap

CONFIG = os.environ.get("NAS_CONFIG", "/data/nas.json")
PORT = int(os.environ.get("NAS_PORT", "61210"))
EMPTY = ("cpu", "uptime", "load", "fs", "sensors", "containers")


def answer(path, read):
    """(status, body) for a request. Everything the dashboard needs travels in /api/4/mem."""
    if path == "/api/4/mem":
        data = read()
        return 200, {"percent": data.get("mem_pct", 0), "nas": data}
    if path.startswith("/api/4/") and path[len("/api/4/"):] in EMPTY:
        return 200, {}
    return 404, {}


def make_handler(read):
    class Handler(BaseHTTPRequestHandler):
        timeout = 10   # this port faces the router: drop connections that send nothing

        def do_GET(self):
            status, body = answer(self.path, read)
            data = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    return Handler


def setup():
    address = input("NAS address on this network: ").strip()
    snmp = {"user": input("SNMP user name: "),
            "auth_protocol": (input("Authentication protocol, MD5 or SHA [SHA]: ") or "SHA").upper(),
            "auth_password": getpass.getpass("Authentication password: "),
            "priv_protocol": (input("Privacy protocol, DES or AES [DES]: ") or "DES").upper(),
            "priv_password": getpass.getpass("Privacy password (empty for none): ")}
    data = qnap.read(address, snmp, 5, 50)
    print(json.dumps(data, indent=2, ensure_ascii=False))
    if "error" in data:
        raise SystemExit("Not saved.")
    with open(os.open(CONFIG, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
        json.dump({"address": address, "snmp": snmp}, f, indent=2)
    print("Saved.")


def main():
    ap = argparse.ArgumentParser(description="Serve a NAS reading to the dashboard")
    ap.add_argument("--setup", action="store_true")
    if ap.parse_args().setup:
        return setup()
    with open(CONFIG, encoding="utf-8") as f:
        nas = json.load(f)
    read = lambda: qnap.read(nas["address"], nas["snmp"], 5, 50)
    read()   # so the first request doesn't wait for the NAS
    ThreadingHTTPServer(("0.0.0.0", PORT), make_handler(read)).serve_forever()


if __name__ == "__main__":
    main()
