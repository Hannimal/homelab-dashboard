import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "pi"))
import qnap  # noqa: E402
import recovery  # noqa: E402
import server  # noqa: E402

SNMP = {"user": "monitor", "auth_password": "authpass123", "priv_password": "privpass123"}


def tables(**over):
    """Trimmed readings from a TS-269L on QTS 4.3.4."""
    t = {
        qnap.UPTIME: {"0": "276513839"},
        qnap.STORAGE: {"3.1": "Physical memory", "3.6": "Memory buffers", "3.7": "Cached memory",
                       "4.1": "1024", "4.6": "1024", "4.7": "1024",
                       "5.1": "3072244", "6.1": "2378612", "6.6": "754904", "6.7": "358940"},
        qnap.PROCESSORS: {"768": ".0.0", "769": ".0.0", "770": ".0.0", "771": ".0.0"},
        qnap.CPU: {"0": "2.10 %"},
        qnap.DISKS: {"2.1": "HDD1", "2.2": "HDD2", "3.1": "32", "3.2": "26", "4.1": "0", "4.2": "0",
                     "7.1": "GOOD", "7.2": "GOOD"},
        qnap.FANS: {"2.1": "System FAN 1", "3.1": "964"},
        qnap.VOLUMES: {"4.1": "2845202368", "4.2": "2882216596", "5.1": "213648492", "5.2": "384718528",
                       "6.1": "Ready", "6.2": "Ready"},
        qnap.VOLUME_NAMES: {"1": "Disk2", "2": "Disk1"},
        qnap.SYSTEM: {"7.1": "43"},
        qnap.RAIDS: {"5.1": "Ready", "7.1": "Single"},
    }
    t.update(over)
    return t


class Parsing(unittest.TestCase):
    def test_walk_output(self):
        text = ('.1.3.6.1.4.1.24681.1.3.11.1.7.1 = "GOOD"\n'
                '.1.3.6.1.4.1.24681.1.3.11.1.7.2 = No Such Instance currently exists\n'
                '.1.3.6.1.9.9 = 1\n')
        self.assertEqual(qnap.parse_walk(text, qnap.DISKS), {"7.1": "GOOD"})

    def test_healthy_nas(self):
        d = qnap.parse(tables(), 50)
        self.assertEqual((d["cpu"], d["cores"], d["temp"]), (2.1, 4, 43))
        self.assertEqual(d["mem_total"], 3072244 * 1024)
        self.assertEqual(d["mem_used"], (2378612 - 754904 - 358940) * 1024)
        self.assertEqual(d["uptime_seconds"], 2765138)
        self.assertEqual([(v["mount"], v["pct"]) for v in d["disks"]], [("Disk2", 92.49), ("Disk1", 86.65)])
        self.assertEqual(d["problems"], [])

    def test_problems(self):
        d = qnap.parse(tables(**{
            qnap.DISKS: {"2.1": "HDD1", "2.2": "HDD2", "2.3": "HDD3", "3.1": "55", "4.1": "0", "4.2": "-9",
                         "4.3": "-5", "7.1": "WARNING", "7.2": "--"},
            qnap.RAIDS: {"5.1": "Degraded", "7.1": "1"},
            qnap.FANS: {"2.1": "System FAN 1", "3.1": "0"}}), 50)
        self.assertEqual([k for k, _ in d["problems"]],
                         ["raid:0", "drive:HDD1", "drivetemp:HDD1", "drive:HDD2", "fan:System FAN 1"])


class InTheDashboard(unittest.TestCase):
    HOST = {"name": "nas", "address": "10.0.0.9", "snmp": SNMP}

    def cfg(self):
        return json.loads(json.dumps(server.DEFAULTS))

    def test_collect_and_evaluate(self):
        with mock.patch.object(qnap, "read", return_value=qnap.parse(tables(), 50)):
            h = server.evaluate(server.collect_host(self.HOST, self.cfg()), self.cfg(), self.HOST)
        self.assertTrue(h["online"] and h["nas"])
        self.assertEqual(h["uptime"], "32 days")
        self.assertNotIn("problems", h)
        self.assertEqual([a["text"] for a in h["alerts"]], ["Volume Disk2 at 92%", "Volume Disk1 at 87%"])
        self.assertNotIn("password", json.dumps(h))

    def test_unreachable(self):
        with mock.patch.object(qnap, "read", return_value={"error": "Timeout"}):
            h = server.evaluate(server.collect_host(self.HOST, self.cfg()), self.cfg(), self.HOST)
        self.assertEqual((h["status"], h["alerts"][0]["text"]), ("down", "SNMP not responding"))

    def test_settings(self):
        qnap.check_settings(SNMP)
        for bad in ({"user": "a b"}, {"auth_password": "short"}, {"priv_password": 'quote"quote'},
                    {"priv_protocol": "ROT13"}, {"port": "161"}):
            with self.assertRaises(ValueError):
                qnap.check_settings({**SNMP, **bad})
        recovery.validate_config({"hosts": [self.HOST]})

    def test_passwords_stay_off_the_command_line(self):
        with mock.patch.object(qnap.subprocess, "run") as run:
            run.return_value = mock.Mock(returncode=0, stdout="", stderr="")
            qnap.walk("udp:10.0.0.9:161", SNMP, qnap.CPU, 3)
        cmd, env = run.call_args.args[0], run.call_args.kwargs["env"]
        self.assertNotIn("authpass123", " ".join(cmd))
        with open(os.path.join(env["SNMPCONFPATH"], "snmp.conf"), encoding="utf-8") as f:
            self.assertIn('defAuthPassphrase "authpass123"', f.read())

    def test_add_to_config(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "config.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"pin": "1234", "hosts": [{"name": "a", "address": "10.0.0.1"}]}, f)
            os.chmod(path, 0o640)
            qnap.add_to_config(path, "nas", "10.0.0.9", SNMP)
            qnap.add_to_config(path, "nas", "10.0.0.8", SNMP)
            with open(path, encoding="utf-8") as f:
                cfg = json.load(f)
            self.assertEqual([h["address"] for h in cfg["hosts"]], ["10.0.0.1", "10.0.0.8"])
            self.assertEqual((cfg["pin"], os.stat(path).st_mode & 0o777), ("1234", 0o640))


if __name__ == "__main__":
    unittest.main()
