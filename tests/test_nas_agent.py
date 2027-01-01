import json
import os
import sys
import threading
import unittest
from http.server import ThreadingHTTPServer

for folder in ("pi", "nas-agent"):
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", folder))
import agent  # noqa: E402
import server  # noqa: E402

READING = {"cpu": 2.2, "cores": 4, "mem_used": 1, "mem_total": 4, "mem_pct": 25.0, "uptime_seconds": 90000,
           "disks": [{"mount": "Disk1", "pct": 90.0, "used": 9, "size": 10}], "temp": 43,
           "problems": [("drive:HDD1", "HDD1 health is WARNING")]}


class ThroughTheAgent(unittest.TestCase):
    def collect(self, reading):
        srv = ThreadingHTTPServer(("127.0.0.1", 0), agent.make_handler(lambda: reading))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        cfg = json.loads(json.dumps(server.DEFAULTS))
        host = {"name": "nas", "address": "127.0.0.1", "port": srv.server_address[1]}
        return server.evaluate(server.collect_host(host, cfg), cfg, host)

    def test_reading(self):
        h = self.collect(READING)
        self.assertEqual((h["nas"], h["status"], h["uptime"]), (True, "warn", "1 day"))
        self.assertEqual([a["text"] for a in h["alerts"]], ["Volume Disk1 at 90%", "HDD1 health is WARNING"])

    def test_nas_not_answering(self):
        h = self.collect({"error": "Timeout"})
        self.assertEqual((h["status"], h["alerts"][0]["text"]), ("down", "SNMP not responding"))

    def test_bad_reading(self):
        self.assertFalse(self.collect({"cpu": "lots"})["online"])


if __name__ == "__main__":
    unittest.main()
