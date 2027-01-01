import importlib.util
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from unittest import mock

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, "..", "pi"))
import server  # noqa: E402

# nas-agent/ has an agent.py too, so this one is loaded under its own name
spec = importlib.util.spec_from_file_location("pbx_agent", os.path.join(HERE, "..", "pbx-agent", "agent.py"))
agent = importlib.util.module_from_spec(spec)
spec.loader.exec_module(agent)

MEMINFO = "MemTotal:    1000 kB\nMemFree:  100 kB\nMemAvailable:  250 kB\n"
MOUNTS = ("rootfs / rootfs rw 0 0\n/dev/sda2 / xfs rw 0 0\n/dev/sda1 /boot xfs rw 0 0\n"
          "tmpfs /run tmpfs rw 0 0\n")


def fake_proc(folder, processes):
    with open(os.path.join(folder, "uptime"), "w") as f:
        f.write("100000.0 0.0\n")
    for pid, (comm, cmdline) in enumerate(processes, 1):
        os.mkdir(os.path.join(folder, str(pid)))
        for name, text in (("comm", comm + "\n"), ("cmdline", cmdline), ("status", "VmRSS:\t2048 kB\n"),
                           ("stat", f"{pid} ({comm}) S " + "0 " * 18 + "0 0\n")):
            with open(os.path.join(folder, str(pid), name), "w") as f:
                f.write(text)


class Readings(unittest.TestCase):
    def test_cpu(self):
        before = agent.cpu_times("cpu  100 0 100 700 100 0 0 0 0 0\ncpu0 1\n")
        after = agent.cpu_times("cpu  150 0 150 750 150 0 0 0 0 0\n")
        self.assertEqual(agent.cpu_percent(before, after), 50.0)

    def test_memory(self):
        self.assertEqual(agent.memory(MEMINFO), {"total": 1024000, "used": 768000, "percent": 75.0})

    def test_disks(self):
        st = mock.Mock(f_blocks=100, f_bfree=30, f_bavail=20, f_frsize=1024)
        found = agent.disks(MOUNTS, lambda path: st)
        self.assertEqual([(d["mnt_point"], d["percent"]) for d in found], [("/", 77.8)])

    def test_uptime_is_what_the_dashboard_parses(self):
        for seconds in (59, 3600, 86400 + 61, 3 * 86400 + 5):
            self.assertEqual(server.parse_uptime(agent.duration(seconds)), seconds)

    def test_services(self):
        with tempfile.TemporaryDirectory() as proc:
            fake_proc(proc, [("asterisk", "/usr/sbin/asterisk\0-f\0"),
                             ("python", "/usr/bin/python\0/usr/bin/fail2ban-server\0")])
            found = agent.services(["asterisk", "fail2ban-server", "httpd"], proc)
        self.assertEqual([(s["name"], s["status"]) for s in found],
                         [("asterisk", "running"), ("fail2ban-server", "running"), ("httpd", "stopped")])
        self.assertEqual((found[0]["memory_usage"], found[0]["uptime"]), (2048 * 1024, "1 day"))


class WithTheDashboard(unittest.TestCase):
    def serve(self, allow):
        fake = agent.Agent.__new__(agent.Agent)
        fake.cpu, fake.wanted = 12.5, ["asterisk"]
        httpd = agent.Server(("127.0.0.1", 0), agent.make_handler(fake, allow))
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        return httpd.server_address[1]

    def test_dashboard_reads_it(self):
        texts = {"/proc/meminfo": MEMINFO, "/proc/uptime": "200000 0\n", "/proc/mounts": ""}
        stopped = [{"name": "asterisk", "status": "stopped"}]
        with mock.patch.object(agent, "read_file", lambda p: texts.get(p, "")), \
                mock.patch.object(agent, "services", return_value=stopped):
            port = self.serve([])
            cfg = json.loads(json.dumps(server.DEFAULTS))
            host = {"name": "pbx", "address": "127.0.0.1", "port": port}
            h = server.evaluate(server.collect_host(host, cfg), cfg, host)
        self.assertEqual((h["online"], h["cpu"], h["mem_pct"], h["uptime"]), (True, 12.5, 75.0, "2 days"))
        self.assertEqual([a["text"] for a in h["alerts"]], ["asterisk is stopped"])

    def test_other_addresses_are_refused(self):
        fake = mock.Mock()
        handler = agent.make_handler(fake, ["10.0.0.5"])
        request = handler.__new__(handler)
        request.client_address, request.path, request.wfile = ("10.0.0.6", 1), "/api/4/mem", mock.Mock()
        for name in ("send_response", "send_header", "end_headers"):
            setattr(request, name, mock.Mock())
        with mock.patch("builtins.print"):
            request.do_GET()
        request.send_response.assert_called_once_with(403)
        fake.answer.assert_not_called()


if __name__ == "__main__":
    unittest.main()
