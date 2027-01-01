import copy
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "pi"))
import server  # noqa: E402


def cfg(**over):
    c = copy.deepcopy(server.DEFAULTS)
    c["hosts"] = [{"name": "a", "address": "10.0.0.1"}]
    c.update(over)
    return c


def host(**over):
    h = {"name": "a", "address": "10.0.0.1", "online": True, "cpu": 10.0, "mem_pct": 20.0,
         "disks": [{"mount": "/", "pct": 30.0}], "temp": 40, "containers": []}
    h.update(over)
    return h


def ctr(name, status="running"):
    return {"name": name, "status": status}


class Formatting(unittest.TestCase):
    def test_parse_uptime(self):
        self.assertEqual(server.parse_uptime("4:05:12"), 4 * 3600 + 5 * 60 + 12)
        self.assertEqual(server.parse_uptime("23 days, 4:05:12"), 23 * 86400 + 4 * 3600 + 5 * 60 + 12)
        self.assertEqual(server.parse_uptime("1 day, 0:00:01"), 86401)
        self.assertIsNone(server.parse_uptime(None))

    def test_human_uptime(self):
        self.assertEqual(server.human_uptime(None), "")
        self.assertEqual(server.human_uptime(30), "1 min")
        self.assertEqual(server.human_uptime(3 * 3600), "3 hours")
        self.assertEqual(server.human_uptime(86400), "1 day")
        self.assertEqual(server.human_uptime(5 * 86400), "5 days")

    def test_human_bytes(self):
        self.assertEqual(server.human_bytes(None), "—")
        self.assertEqual(server.human_bytes(512), "512 B")
        self.assertEqual(server.human_bytes(5 * 1024 ** 2), "5 MB")
        self.assertEqual(server.human_bytes(3 * 1024 ** 3), "3.0 GB")

    def test_short_uptime(self):
        self.assertEqual(server.short_uptime("2 days"), "2d")
        self.assertEqual(server.short_uptime("an hour"), "1h")
        self.assertEqual(server.short_uptime("3 minutes"), "3m")
        self.assertEqual(server.short_uptime(""), "—")


class CpuTemp(unittest.TestCase):
    def s(self, label, value, type_="temperature_core"):
        return {"label": label, "value": value, "type": type_}

    def test_none_without_sensors(self):
        self.assertIsNone(server.cpu_temp(None))
        self.assertIsNone(server.cpu_temp([]))
        self.assertIsNone(server.cpu_temp([self.s("x", 0)]))

    def test_raspberry_pi(self):
        self.assertEqual(server.cpu_temp([self.s("cpu_thermal 0", 52.6)]), 53)

    def test_prefers_cpu_over_nvme_and_wifi(self):
        sensors = [self.s("Package id 0", 55), self.s("Core 1", 58), self.s("Composite", 71), self.s("iwlwifi_1", 66)]
        self.assertEqual(server.cpu_temp(sensors), 58)

    def test_falls_back_to_any_temperature(self):
        self.assertEqual(server.cpu_temp([self.s("Composite", 40)]), 40)

    def test_ignores_non_temperature_types(self):
        self.assertIsNone(server.cpu_temp([self.s("fan1", 3000, "fan_speed")]))


class Evaluate(unittest.TestCase):
    def test_healthy(self):
        h = server.evaluate(host(), cfg())
        self.assertEqual((h["status"], h["alerts"]), ("ok", []))

    def test_thresholds(self):
        h = server.evaluate(host(cpu=95, mem_pct=91, temp=85, disks=[{"mount": "/data", "pct": 90}]), cfg())
        self.assertEqual(h["status"], "warn")
        self.assertEqual({a["key"] for a in h["alerts"]}, {"cpu", "mem", "temp", "disk:/data"})

    def test_offline(self):
        h = server.evaluate(host(online=False), cfg())
        self.assertEqual(h["status"], "down")
        self.assertEqual(h["alerts"][0]["level"], "down")

    def test_stopped_container_alerts(self):
        h = server.evaluate(host(containers=[ctr("web"), ctr("job", "exited")]), cfg())
        self.assertEqual([a["text"] for a in h["alerts"]], ["job is exited"])

    def test_expected_stopped_global_and_per_host(self):
        containers = [ctr("job", "exited"), ctr("other", "exited")]
        self.assertEqual(len(server.evaluate(host(containers=containers), cfg())["alerts"]), 2)
        g = server.evaluate(host(containers=containers), cfg(expected_stopped=["job"]))
        self.assertEqual([a["text"] for a in g["alerts"]], ["other is exited"])
        per = server.evaluate(host(containers=containers), cfg(), {"expected_stopped": ["other"]})
        self.assertEqual([a["text"] for a in per["alerts"]], ["job is exited"])

    def test_per_host_setting_does_not_leak_to_other_hosts(self):
        containers = [ctr("job", "exited")]
        server.evaluate(host(containers=containers), cfg(), {"expected_stopped": ["job"]})
        again = server.evaluate(host(containers=containers), cfg(), {"name": "b"})
        self.assertEqual(len(again["alerts"]), 1)


class Debounce(unittest.TestCase):
    def poll(self, streaks, confirm=2, **over):
        hosts = [server.evaluate(host(**over), cfg())]
        return server.debounce(hosts, streaks, confirm)[0]

    def test_needs_consecutive_samples(self):
        streaks = {}
        first = self.poll(streaks, cpu=95)
        self.assertEqual((first["status"], first["alerts"]), ("ok", []))
        second = self.poll(streaks, cpu=96)
        self.assertEqual(second["status"], "warn")
        self.assertEqual(len(second["alerts"]), 1)

    def test_flapping_never_alerts(self):
        streaks = {}
        for cpu in (95, 10, 95, 10, 95):
            self.assertEqual(self.poll(streaks, cpu=cpu)["alerts"], [])

    def test_recovery_resets_streak(self):
        streaks = {}
        self.poll(streaks, cpu=95)
        self.poll(streaks, cpu=95)
        self.poll(streaks, cpu=10)
        self.assertEqual(streaks, {})

    def test_confirm_one_is_immediate(self):
        self.assertEqual(len(self.poll({}, confirm=1, cpu=95)["alerts"]), 1)

    def test_unconfirmed_offline_is_warn_then_down(self):
        streaks = {}
        self.assertEqual(self.poll(streaks, online=False)["status"], "warn")
        self.assertEqual(self.poll(streaks, online=False)["status"], "down")


class Collect(unittest.TestCase):
    PAYLOAD = {
        "cpu": {"total": 12.34, "cpucore": 4},
        "mem": {"used": 2 * 1024 ** 3, "total": 8 * 1024 ** 3, "percent": 25.0},
        "fs": [
            {"fs_type": "ext4", "mnt_point": "/", "device_name": "sda1", "size": 100, "used": 40, "percent": 40.0},
            {"fs_type": "ext4", "mnt_point": "/etc/hosts", "device_name": "sda1", "size": 100, "used": 40, "percent": 40.0},
            {"fs_type": "tmpfs", "mnt_point": "/run", "device_name": "tmpfs", "size": 10, "percent": 1.0},
        ],
        "uptime": "2 days, 1:00:00",
        "sensors": [{"type": "temperature_core", "value": 55}, {"type": "temperature_core", "value": 61}],
        "containers": [
            {"name": "glances-agent", "status": "running"},
            {"name": "web", "status": "running", "cpu_percent": 1.5, "memory_usage": 50 * 1024 ** 2, "uptime": "2 days"},
            {"name": "db", "status": "exited"},
        ],
        "load": {"min1": 0.4},
    }

    def fake(self, payload):
        def fetch(url, timeout):
            ep = url.rsplit("/", 1)[1]
            if payload.get(ep) is KeyError:
                raise OSError("boom")
            return payload.get(ep)
        return fetch

    def collect(self, payload):
        with mock.patch.object(server, "fetch_json", self.fake(payload)):
            return server.collect_host({"name": "a", "address": "10.0.0.1"}, cfg())

    def test_normalises(self):
        h = self.collect(self.PAYLOAD)
        self.assertTrue(h["online"])
        self.assertEqual((h["cpu"], h["temp"], h["uptime"]), (12.3, 61, "2 days"))
        self.assertEqual(len(h["disks"]), 1)  # bind-mount dup and tmpfs dropped
        self.assertEqual([c["name"] for c in h["containers"]], ["db", "web"])  # agent hidden, problems first
        self.assertEqual((h["running"], h["total"]), (1, 2))

    def test_health_states_are_not_treated_as_problems(self):
        containers = [
            {"name": "plain", "status": "running", "cpu_percent": 1.0, "memory_usage": 1024 ** 2, "uptime": "1 day"},
            {"name": "ok", "status": "healthy", "cpu_percent": 2.0, "memory_usage": 1024 ** 2, "uptime": "1 day"},
            {"name": "booting", "status": "starting", "cpu_percent": 0.5, "memory_usage": 1024 ** 2, "uptime": "5 seconds"},
            {"name": "sick", "status": "unhealthy", "cpu_percent": 9.0, "memory_usage": 1024 ** 2, "uptime": "1 day"},
            {"name": "never-ran", "status": "created"},
        ]
        h = self.collect({**self.PAYLOAD, "containers": containers})
        by_name = {c["name"]: c for c in h["containers"]}
        self.assertEqual([by_name[n]["status"] for n in ("plain", "ok", "booting", "sick", "never-ran")],
                         ["running", "running", "running", "unhealthy", "created"])
        self.assertEqual(by_name["sick"]["cpu"], "9.0%")      # an unhealthy container is still running
        self.assertEqual((h["running"], h["total"]), (4, 5))
        h = server.evaluate(h, cfg())
        self.assertEqual(sorted(a["text"] for a in h["alerts"]), ["never-ran is created", "sick is unhealthy"])
        self.assertEqual(h["containers"][0]["name"], "sick")   # problems sort first

    def test_optional_plugin_failure_keeps_host_online(self):
        h = self.collect({**self.PAYLOAD, "sensors": KeyError})
        self.assertTrue(h["online"])
        self.assertIsNone(h["temp"])

    def test_core_plugin_failure_marks_offline(self):
        h = self.collect({**self.PAYLOAD, "cpu": KeyError})
        self.assertFalse(h["online"])
        self.assertIn("boom", h["error"])

    def test_disk_mounts_filter(self):
        with mock.patch.object(server, "fetch_json", self.fake(self.PAYLOAD)):
            h = server.collect_host({"name": "a", "address": "x", "disk_mounts": ["/nope"]}, cfg())
        self.assertEqual(h["disks"], [])


class Config(unittest.TestCase):
    def test_load_merges_defaults(self):
        import json, tempfile
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump({"hosts": [{"name": "a", "address": "1"}], "thresholds": {"cpu_warn": 50}}, f)
        try:
            c = server.load_config(f.name)
        finally:
            os.unlink(f.name)
        self.assertEqual(c["thresholds"]["cpu_warn"], 50)
        self.assertEqual(c["thresholds"]["mem_warn"], 90)
        self.assertEqual(c["alert_confirm_samples"], 2)

    def test_no_hosts_is_an_error(self):
        import json, tempfile
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump({}, f)
        try:
            with self.assertRaises(SystemExit):
                server.load_config(f.name)
        finally:
            os.unlink(f.name)


class Http(unittest.TestCase):
    def test_security_headers_and_endpoints(self):
        import threading
        import urllib.request
        c = server.Collector(cfg(), demo=True)
        c.poll_once()
        httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.make_handler(c))
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        try:
            base = f"http://127.0.0.1:{httpd.server_address[1]}"
            for path in ("/", "/api/state", "/healthz"):
                with urllib.request.urlopen(base + path) as r:
                    self.assertEqual(r.status, 200, path)
                    self.assertIn("frame-ancestors 'none'", r.headers["Content-Security-Policy"], path)
                    self.assertEqual(r.headers["X-Content-Type-Options"], "nosniff", path)
            with self.assertRaises(urllib.error.HTTPError) as e:
                urllib.request.urlopen(base + "/../server.py")
            self.assertEqual(e.exception.code, 404)
            with self.assertRaises(urllib.error.HTTPError):
                urllib.request.urlopen(base + "/%2e%2e/server.py")
        finally:
            httpd.shutdown()
            httpd.server_close()


class PiInfoParsing(unittest.TestCase):
    def test_cpu_stat(self):
        self.assertEqual(server.parse_cpu_stat("cpu  100 0 50 800 50 0 0 0 0 0\ncpu0 1 2"), (150, 1000))
        self.assertIsNone(server.parse_cpu_stat("nonsense"))
        self.assertIsNone(server.parse_cpu_stat(None))

    def test_meminfo(self):
        text = "MemTotal:        4000000 kB\nMemFree: 1 kB\nMemAvailable:    3000000 kB\n"
        self.assertEqual(server.parse_meminfo(text), (1000000 * 1024, 4000000 * 1024))
        self.assertIsNone(server.parse_meminfo("MemTotal: 1 kB"))

    def test_ip_addr(self):
        text = ("2: eth0    inet 10.1.2.2/24 brd 10.1.2.255 scope global eth0\\       valid_lft forever\n"
                "3: wlan0    inet 10.1.2.3/24 brd 10.1.2.255 scope global wlan0\n"
                "3: wlan0    inet 169.254.1.1/16 scope link wlan0\n")
        self.assertEqual(server.parse_ip_addr(text), {"eth0": "10.1.2.2", "wlan0": "10.1.2.3"})

    def test_iw_link(self):
        text = "Connected to aa:bb (on wlan0)\n\tSSID: Home Net\n\tsignal: -52 dBm\n\ttx bitrate: 433.3 MBit/s\n"
        self.assertEqual(server.parse_iw_link(text), {"ssid": "Home Net", "signal": -52, "bitrate": 433})
        self.assertIsNone(server.parse_iw_link("Not connected."))
        self.assertIsNone(server.parse_iw_link(None))

    def test_proc_wireless(self):
        text = ("Inter-| sta-|   Quality        |   Discarded packets\n face | tus | link level noise |\n"
                " wlan0: 0000   70.  -40.  -256        0      0\n")
        self.assertEqual(server.parse_proc_wireless(text), {"wlan0": -40})

    def test_power_status(self):
        self.assertIsNone(server.power_status(None))
        self.assertEqual(server.power_status(0), ("ok", "OK"))
        self.assertEqual(server.power_status(0x50000)[0], "note")
        self.assertEqual(server.power_status(0x50005), ("warn", "Now: under-voltage, throttled"))

    def test_demo_snapshot_shape(self):
        info = server.PiInfo(lambda: {"cpu_warn": 90}, demo=True).snapshot()
        self.assertEqual(info["thresholds"], {"cpu_warn": 90})
        self.assertEqual({n["kind"] for n in info["network"]}, {"ethernet", "wifi"})


class WifiSetup(unittest.TestCase):
    def make(self, pin="4321"):
        return server.WifiSetup(lambda: {"wifi_pin": pin}, demo=True)

    def test_nmcli_split_and_list(self):
        self.assertEqual(server.split_nmcli(r"*:Home\:Net:82:WPA2"), ["*", "Home:Net", "82", "WPA2"])
        text = "*:Home:82:WPA2\n :Home:60:WPA2\n :Cafe:38:--\n ::50:WPA2\n"
        nets = server.parse_wifi_list(text)
        self.assertEqual([(n["ssid"], n["signal"], n["secure"], n["active"]) for n in nets],
                         [("Home", 82, True, True), ("Cafe", 38, False, False)])

    def test_validation(self):
        v = server.validate_wifi_input
        self.assertIsNone(v("Home", "password1"))
        self.assertIsNone(v("Open", ""))
        self.assertIn("1 to 32", v("", "password1"))
        self.assertIn("1 to 32", v("x" * 33, "password1"))
        self.assertIn("-", v("-evil", "password1"))
        self.assertIn("8 to 63", v("Home", "short"))
        self.assertIn("8 to 63", v("Home", "password1\nsecond line"))

    def test_disabled_without_pin(self):
        for pin in ("", "123", None):
            ws = server.WifiSetup(lambda: {"wifi_pin": pin}, demo=False)
            self.assertEqual(ws.status(), "no_pin")
            with self.assertRaises(server.WifiError) as e:
                ws.authorise("1234")
            self.assertEqual(e.exception.status, 503)

    def test_demo_mode_defaults_to_pin_1234(self):
        ws = server.WifiSetup(lambda: {}, demo=True)
        self.assertEqual(ws.status(), "ready")
        ws.authorise("1234")

    def test_pin_check_and_lockout(self):
        ws = self.make()
        ws.authorise("4321")
        for _ in range(ws.MAX_FAILS):
            with self.assertRaises(server.WifiError) as e:
                ws.authorise("0000")
        self.assertEqual(e.exception.status, 403)
        with self.assertRaises(server.WifiError) as e:
            ws.authorise("4321")  # even the right PIN is refused while locked
        self.assertEqual(e.exception.status, 429)

    def test_non_string_pin_rejected(self):
        with self.assertRaises(server.WifiError):
            self.make().authorise(4321)

    def test_connect_runs_nmcli_with_password_on_stdin_only(self):
        ws = server.WifiSetup(lambda: {"wifi_pin": "4321"}, demo=False)
        done = mock.Mock(returncode=0, stdout="", stderr="")
        with mock.patch.object(server.subprocess, "run", return_value=done) as run, \
                mock.patch.object(server.shutil, "which", return_value="/usr/bin/nmcli"):
            ws.connect("Home Net", "s3cret-pass", hidden=True)
        cmd = run.call_args.args[0]
        self.assertEqual(cmd, ["nmcli", "--ask", "device", "wifi", "connect", "Home Net", "hidden", "yes"])
        self.assertNotIn("s3cret-pass", " ".join(cmd))
        self.assertEqual(run.call_args.kwargs["input"], "s3cret-pass\n")

    def real(self):
        return server.WifiSetup(lambda: {"wifi_pin": "4321"}, demo=False)

    def test_scan_waits_for_a_slow_rescan(self):
        ok = mock.Mock(returncode=0, stdout="*:Home:82:WPA2\n", stderr="")
        with mock.patch.object(server.subprocess, "run", return_value=ok) as run:
            nets = self.real().scan()
        self.assertEqual(nets[0]["ssid"], "Home")
        self.assertGreaterEqual(run.call_args.kwargs["timeout"], 15)

    def test_scan_falls_back_to_cached_list_when_rescan_times_out(self):
        import subprocess
        ok = mock.Mock(returncode=0, stdout=":Cafe:40:--\n", stderr="")
        effects = [subprocess.TimeoutExpired("nmcli", 20), ok]
        with mock.patch.object(server.subprocess, "run", side_effect=effects) as run:
            nets = self.real().scan()
        self.assertEqual([n["ssid"] for n in nets], ["Cafe"])
        self.assertEqual([c.args[0][-1] for c in run.call_args_list], ["yes", "no"])

    def test_scan_reports_nmcli_error(self):
        bad = mock.Mock(returncode=1, stdout="", stderr="Error: Not authorized to control networking.\n")
        with mock.patch.object(server.subprocess, "run", return_value=bad):
            with self.assertRaises(server.WifiError) as e:
                self.real().scan()
        self.assertEqual(e.exception.message, "Not authorized to control networking.")

    def test_scan_timeout_and_missing_nmcli(self):
        import subprocess
        with mock.patch.object(server.subprocess, "run", side_effect=subprocess.TimeoutExpired("nmcli", 20)):
            with self.assertRaises(server.WifiError) as e:
                self.real().scan()
        self.assertEqual(e.exception.message, "Scanning timed out.")
        with mock.patch.object(server.subprocess, "run", side_effect=FileNotFoundError):
            with self.assertRaises(server.WifiError) as e:
                self.real().scan()
        self.assertEqual(e.exception.status, 503)

    def test_connect_error_is_cleaned(self):
        ws = server.WifiSetup(lambda: {"wifi_pin": "4321"}, demo=False)
        bad = mock.Mock(returncode=4, stdout="", stderr="Error: Connection activation failed: Secrets were required\n")
        with mock.patch.object(server.subprocess, "run", return_value=bad):
            with self.assertRaises(server.WifiError) as e:
                ws.connect("Home", "wrongpass1")
        self.assertEqual(e.exception.message, "Connection activation failed: Secrets were required")


class LocalHttpBase(unittest.TestCase):
    """A demo server on a free port, and a helper that POSTs JSON to it."""

    def post(self, base, path, body, headers=None, raw=None):
        import json
        import urllib.error
        import urllib.request
        data = raw if raw is not None else json.dumps(body).encode()
        req = urllib.request.Request(base + path, data=data, method="POST",
                                     headers={"Content-Type": "application/json", **(headers or {})})
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            with e:
                return e.code, json.loads(e.read())

    def setUp(self):
        import threading
        self.collector = server.Collector(cfg(wifi_pin="4321"), demo=True)
        self.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.make_handler(self.collector))
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class WifiHttp(LocalHttpBase):
    def test_scan_and_connect_with_pin(self):
        status, body = self.post(self.base, "/api/wifi/scan", {"pin": "4321"})
        self.assertEqual(status, 200)
        self.assertEqual(body["networks"][0]["ssid"], "HomeNet")
        status, body = self.post(self.base, "/api/wifi/connect", {"pin": "4321", "ssid": "HomeNet", "password": "password123"})
        self.assertEqual((status, body), (200, {"ok": True}))

    def test_wrong_pin_and_bad_input(self):
        self.assertEqual(self.post(self.base, "/api/wifi/scan", {"pin": "0000"})[0], 403)
        self.assertEqual(self.post(self.base, "/api/wifi/scan", {})[0], 403)
        self.assertEqual(self.post(self.base, "/api/wifi/connect", {"pin": "4321", "ssid": "-x", "password": ""})[0], 400)
        self.assertEqual(self.post(self.base, "/api/wifi/scan", None, raw=b"not json")[0], 400)

    def test_rejects_foreign_host_and_origin(self):
        evil_host = self.post(self.base, "/api/wifi/scan", {"pin": "4321"}, headers={"Host": "attacker.example"})
        self.assertEqual(evil_host[0], 403)
        evil_origin = self.post(self.base, "/api/wifi/scan", {"pin": "4321"}, headers={"Origin": "http://attacker.example"})
        self.assertEqual(evil_origin[0], 403)

    def test_requires_json_content_type(self):
        import urllib.error
        import urllib.request
        req = urllib.request.Request(self.base + "/api/wifi/scan", data=b'{"pin":"4321"}', method="POST",
                                     headers={"Content-Type": "text/plain"})
        with self.assertRaises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(req)
        e.exception.close()
        self.assertEqual(e.exception.code, 400)

    def test_pi_endpoint_reports_setup_state(self):
        import json
        import urllib.request
        with urllib.request.urlopen(self.base + "/api/pi") as r:
            data = json.loads(r.read())
        self.assertEqual(data["wifi_setup"], "ready")
        self.assertIn("network", data)

    def test_unknown_post_route(self):
        self.assertEqual(self.post(self.base, "/api/state", {})[0], 404)


class PinKey(unittest.TestCase):
    def test_pin_and_the_older_wifi_pin_name(self):
        for cfgd, expected in (({"pin": "4321"}, "4321"), ({"wifi_pin": "5555"}, "5555"),
                               ({"pin": "1111", "wifi_pin": "2222"}, "1111"), ({"pin": "12"}, ""), ({}, "")):
            self.assertEqual(server.PinGate(lambda: cfgd).configured_pin(), expected, cfgd)

    def test_one_lockout_covers_wifi_and_power(self):
        gate = server.PinGate(lambda: {"pin": "4321"})
        wifi = server.WifiSetup(lambda: {"pin": "4321"}, demo=True, gate=gate)
        power = server.PowerControl(gate, demo=True)
        for _ in range(gate.MAX_FAILS - 1):
            with self.assertRaises(server.ActionError):
                wifi.authorise("0000")
        with self.assertRaises(server.ActionError) as e:
            power.run("0000", "check")          # the fifth wrong guess, through the other feature
        self.assertEqual(e.exception.status, 403)
        for guess in (lambda: wifi.authorise("4321"), lambda: power.run("4321", "reboot")):
            with self.assertRaises(server.ActionError) as e:
                guess()                          # even the right PIN is refused while locked
            self.assertEqual(e.exception.status, 429)


class PowerTests(unittest.TestCase):
    def make(self, demo=False, pin="4321"):
        gate = server.PinGate(lambda: {"pin": pin}, demo=demo)
        return server.PowerControl(gate, demo=demo)

    def run_action(self, power, action, result=None):
        done = result or mock.Mock(returncode=0, stdout="", stderr="")
        with mock.patch.object(server.subprocess, "run", return_value=done) as run, \
                mock.patch.object(server.shutil, "which", return_value="/usr/bin/systemctl"):
            power.run("4321", action)
        return run

    def test_fixed_commands(self):
        p = self.make()
        self.assertEqual(self.run_action(p, "reboot").call_args.args[0], ["systemctl", "reboot"])
        self.assertEqual(self.run_action(p, "shutdown").call_args.args[0], ["systemctl", "poweroff"])
        self.assertEqual(self.run_action(p, "restart").call_args.args[0],
                         ["systemctl", "restart", "--no-block", "homelab-dashboard.service"])

    def test_check_verifies_the_pin_without_running_anything(self):
        run = self.run_action(self.make(), "check")
        run.assert_not_called()

    def test_demo_mode_never_runs_a_command(self):
        p = self.make(demo=True, pin="")     # demo PIN is 1234
        with mock.patch.object(server.subprocess, "run") as run:
            p.gate.check("1234")
            for action in ("reboot", "shutdown", "restart"):
                p.run("1234", action)
        run.assert_not_called()

    def test_wrong_pin_runs_nothing(self):
        p = self.make()
        with mock.patch.object(server.subprocess, "run") as run, \
                mock.patch.object(server.shutil, "which", return_value="/usr/bin/systemctl"):
            with self.assertRaises(server.ActionError) as e:
                p.run("0000", "reboot")
        self.assertEqual(e.exception.status, 403)
        run.assert_not_called()

    def test_unknown_or_hostile_actions_are_refused(self):
        p = self.make()
        for action in ("halt", "reboot; rm -rf /", "../reboot", "", None, ["reboot"], {"a": 1}, 7):
            with mock.patch.object(server.subprocess, "run") as run, \
                    mock.patch.object(server.shutil, "which", return_value="/usr/bin/systemctl"):
                with self.assertRaises(server.ActionError) as e:
                    p.run("4321", action)
            self.assertEqual(e.exception.status, 400, repr(action))
            run.assert_not_called()

    def test_disabled_without_pin_or_systemctl(self):
        self.assertEqual(self.make(pin="").status(), "no_pin")
        with self.assertRaises(server.ActionError) as e:
            self.make(pin="").run("1234", "reboot")
        self.assertEqual(e.exception.status, 503)
        with mock.patch.object(server.shutil, "which", return_value=None):
            self.assertEqual(self.make().status(), "no_systemctl")

    def test_polkit_refusal_gets_a_helpful_message(self):
        denied = mock.Mock(returncode=1, stdout="", stderr="Failed to reboot system via logind: Interactive authentication required.\n")
        with self.assertRaises(server.ActionError) as e:
            self.run_action(self.make(), "reboot", denied)
        self.assertEqual(e.exception.status, 502)
        self.assertIn("--power", e.exception.message)

    def test_timeout_and_missing_systemctl(self):
        import subprocess
        p = self.make()
        with mock.patch.object(server.shutil, "which", return_value="/usr/bin/systemctl"):
            with mock.patch.object(server.subprocess, "run", side_effect=subprocess.TimeoutExpired("systemctl", 15)):
                with self.assertRaises(server.ActionError) as e:
                    p.run("4321", "reboot")
            self.assertEqual(e.exception.status, 504)
            with mock.patch.object(server.subprocess, "run", side_effect=FileNotFoundError):
                with self.assertRaises(server.ActionError) as e:
                    p.run("4321", "reboot")
            self.assertEqual(e.exception.status, 503)


class PowerHttp(LocalHttpBase):
    """The same loopback-only rules as Wi-Fi setup, plus the power routes."""

    def test_power_menu_flow_in_demo(self):
        self.assertEqual(self.post(self.base, "/api/power", {"pin": "4321", "action": "check"}), (200, {"ok": True}))
        self.assertEqual(self.post(self.base, "/api/power", {"pin": "4321", "action": "reboot"}), (200, {"ok": True}))

    def test_power_refuses_wrong_pin_bad_action_and_strangers(self):
        self.assertEqual(self.post(self.base, "/api/power", {"pin": "0000", "action": "reboot"})[0], 403)
        self.assertEqual(self.post(self.base, "/api/power", {"pin": "4321", "action": "format"})[0], 400)
        self.assertEqual(self.post(self.base, "/api/power", {"pin": "4321", "action": ["reboot"]})[0], 400)
        self.assertEqual(self.post(self.base, "/api/power", {"action": "reboot"})[0], 403)
        self.assertEqual(self.post(self.base, "/api/power", {"pin": "4321", "action": "reboot"},
                                   headers={"Host": "attacker.example"})[0], 403)
        self.assertEqual(self.post(self.base, "/api/power", {"pin": "4321", "action": "reboot"},
                                   headers={"Origin": "http://attacker.example"})[0], 403)

    def test_pi_endpoint_reports_power_setup(self):
        import json
        import urllib.request
        with urllib.request.urlopen(self.base + "/api/pi") as r:
            self.assertEqual(json.loads(r.read())["power_setup"], "ready")


class MergeHosts(unittest.TestCase):
    A, B, C = ({"name": n, "address": f"10.0.0.{i}"} for i, n in enumerate("abc", 1))

    def test_saved_list_wins_until_config_changes(self):
        saved = {"base": [self.A, self.B], "hosts": [self.A, self.C]}   # b removed, c added on the screen
        self.assertEqual(server.merge_hosts([self.A, self.B], saved), [self.A, self.C])
        self.assertEqual(server.merge_hosts([self.A], None), [self.A])

    def test_later_config_edits_are_added_to_the_saved_list(self):
        saved = {"base": [self.A, self.B], "hosts": [self.A, self.B, self.C]}
        moved, d = {**self.A, "address": "10.0.0.99"}, {"name": "d", "address": "10.0.0.4"}
        self.assertEqual(server.merge_hosts([moved, d], saved), [moved, self.C, d])

    def test_never_ends_up_empty(self):
        saved = {"base": [self.A, self.B], "hosts": [self.B]}
        self.assertEqual(server.merge_hosts([self.A], saved), [self.A])


class ServersHttp(LocalHttpBase):
    def setUp(self):
        import json, tempfile
        super().setUp()
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.config, self.saved = os.path.join(d.name, "config.json"), os.path.join(d.name, "servers.json")
        with open(self.config, "w") as f:
            json.dump({"pin": "4321", "hosts": [{"name": "a", "address": "10.0.0.1", "disk_mounts": ["/"]}]}, f)
        self.collector.cfg = server.load_config(self.config, self.saved)
        self.collector.servers_path = self.saved

    def call(self, action, **body):
        return self.post(self.base, "/api/servers", {"pin": "4321", "action": action, **body})

    def test_add_change_remove_and_survive_a_restart(self):
        status, body = self.call("add", name=" nas ", address="10.0.0.2", port=61208)
        self.assertEqual((status, body["servers"][1]), (200, {"name": "nas", "address": "10.0.0.2", "port": 61208, "paused": False}))
        self.assertTrue(self.collector.kick.is_set())
        self.assertEqual(self.call("update", target="a", name="a2", address="host.lan", port=8000)[0], 200)
        hosts = server.load_config(self.config, self.saved)["hosts"]
        self.assertEqual(hosts, [{"name": "a2", "address": "host.lan", "port": 8000, "disk_mounts": ["/"]},
                                 {"name": "nas", "address": "10.0.0.2"}])
        self.assertEqual(self.call("remove", target="a2")[0], 200)
        self.assertEqual(self.call("remove", target="nas")[0], 400)   # the last one stays
        self.assertEqual(self.call("remove", target="gone")[0], 404)

    def test_pause_and_resume(self):
        status, body = self.call("pause", target="a", paused=True)
        self.assertEqual((status, body["servers"][0]["paused"]), (200, True))
        self.call("update", target="a", name="a", address="10.0.0.9", port=61208)   # an edit keeps the pause
        self.assertIs(server.load_config(self.config, self.saved)["hosts"][0]["paused"], True)
        self.assertFalse(self.call("pause", target="a", paused=False)[1]["servers"][0]["paused"])
        self.assertNotIn("paused", self.collector.cfg["hosts"][0])
        self.assertEqual(self.call("pause", target="a", paused="yes")[0], 400)
        self.assertEqual(self.call("pause", target="gone", paused=True)[0], 404)

    def test_bad_input_is_refused(self):
        good = {"name": "x", "address": "10.0.0.2", "port": 61208}
        for over in ({"name": ""}, {"name": "x" * 33}, {"name": 5}, {"address": ""}, {"address": "10.0.0"},
                     {"address": "10.0.0.256"}, {"address": "h/../x"}, {"address": "u@h"}, {"address": "h:1"},
                     {"port": 0}, {"port": 65536}, {"port": "80"}, {"port": True}, {"port": None}):
            self.assertEqual(self.call("add", **{**good, **over})[0], 400, over)
        self.assertEqual(self.call("add", **{**good, "name": "A"})[0], 409)
        self.assertEqual(self.call("add", **{**good, "address": "10.0.0.1"})[0], 409)
        self.assertEqual(self.call("explode")[0], 400)
        self.assertFalse(os.path.exists(self.saved))

    def test_needs_the_pin_and_the_pi_itself(self):
        self.assertEqual(self.post(self.base, "/api/servers", {"pin": "0000", "action": "list"})[0], 403)
        self.assertEqual(self.post(self.base, "/api/servers", {"pin": "4321", "action": "list"},
                                   headers={"Host": "attacker.example"})[0], 403)

    def test_failed_save_changes_nothing(self):
        with mock.patch.object(server, "save_servers", side_effect=PermissionError("read-only")), \
                self.assertLogs("homelab", "ERROR"):
            self.assertEqual(self.call("add", name="x", address="10.0.0.2")[0], 500)
        self.assertEqual(len(self.collector.cfg["hosts"]), 1)

    def test_damaged_file_falls_back_to_config(self):
        with open(self.saved, "w") as f:
            f.write('{"hosts": ')
        with self.assertLogs("homelab", "ERROR"):
            self.assertEqual(len(server.load_config(self.config, self.saved)["hosts"]), 1)

    def test_connection_test(self):
        import urllib.error
        self.collector.demo = False
        for result, code in (({"percent": 5}, 200), ({"x": 1}, 502), (urllib.error.URLError("refused"), 502), (ValueError(), 502)):
            with mock.patch.object(server, "fetch_json", side_effect=[result]):
                self.assertEqual(self.call("test", address="10.0.0.2", port=61208)[0], code)


class ScreenConfig(unittest.TestCase):
    def screen(self, **over):
        s = dict(server.DEFAULTS["screen"])
        s.update(over)
        return s

    def test_defaults_and_good_values_pass(self):
        server.check_screen(self.screen())
        server.check_screen(self.screen(idle_minutes=10, off_at="23:00", on_at="07:30", wake_seconds=120,
                                        wake_on_alert=True, method="wlr-randr"))
        server.check_screen(self.screen(off_at="7:05", on_at="21:00"))

    def test_bad_values_are_refused(self):
        for over in ({"idle_minutes": -1}, {"idle_minutes": "5"}, {"idle_minutes": True},
                     {"wake_seconds": 1}, {"wake_seconds": 99999},
                     {"off_at": "25:00", "on_at": "07:00"}, {"off_at": "23:00", "on_at": "7am"},
                     {"off_at": "23:00"}, {"on_at": "07:00"},
                     {"method": "rm -rf /"}, {"wake_on_alert": "yes"}):
            with self.assertRaises(SystemExit, msg=str(over)):
                server.check_screen(self.screen(**over))

    def test_load_config_applies_the_check_and_merges_partial_blocks(self):
        import json, tempfile
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump({"hosts": [{"name": "a", "address": "1"}], "screen": {"off_at": "23:00", "on_at": "07:00"}}, f)
        try:
            c = server.load_config(f.name)
        finally:
            os.unlink(f.name)
        self.assertEqual((c["screen"]["off_at"], c["screen"]["wake_seconds"], c["screen"]["method"]), ("23:00", 60, "auto"))
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump({"hosts": [{"name": "a", "address": "1"}], "screen": {"method": "bogus"}}, f)
        try:
            with self.assertRaises(SystemExit):
                server.load_config(f.name)
        finally:
            os.unlink(f.name)


class ScreenStateTests(unittest.TestCase):
    def test_on_by_default_and_follows_reports(self):
        st = server.ScreenState()
        self.assertEqual(st.current(), "on")
        st.report("off")
        self.assertEqual(st.current(), "off")
        st.report("on")
        self.assertEqual(st.current(), "on")

    def test_stale_off_falls_back_to_on(self):
        st = server.ScreenState()
        st.report("off")
        st.stamp -= st.STALE_S + 1   # the page stopped reporting
        self.assertEqual(st.current(), "on")


    def test_age_counts_since_the_last_report(self):
        st = server.ScreenState()
        st.report("on")
        self.assertEqual(st.age(), 0)
        st.stamp -= 200
        self.assertGreaterEqual(st.age(), 200)

    def test_wake_turns_on_and_blocks_a_stale_off_report(self):
        st = server.ScreenState()
        st.report("off", 0)
        st.wake()
        self.assertEqual(st.current(), "on")
        st.report("off", 0)          # the page has not seen the wake yet
        self.assertEqual(st.current(), "on")
        st.report("off", st.wake_id)  # it has: a later sleep is honoured
        self.assertEqual(st.current(), "off")


class ScreenHttp(unittest.TestCase):
    def setUp(self):
        import threading
        self.collector = server.Collector(cfg(screen={**server.DEFAULTS["screen"], "method": "backlight"}), demo=True)
        self.collector.poll_once()
        self.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.make_handler(self.collector))
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()

    def request(self, method, path, body=None, headers=None):
        import json
        import urllib.error
        import urllib.request
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method,
                                     headers={"Content-Type": "application/json", **(headers or {})})
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            with e:
                return e.code, json.loads(e.read())

    def test_page_reports_and_watcher_reads(self):
        code, body = self.request("GET", "/api/screen")
        self.assertEqual((code, body["state"], body["method"]), (200, "on", "backlight"))
        self.assertIsInstance(body["age"], int)
        self.assertEqual(self.request("POST", "/api/screen", {"state": "off"}), (200, {"ok": True}))
        self.assertEqual(self.request("GET", "/api/screen")[1]["state"], "off")
        self.request("POST", "/api/screen", {"state": "on"})
        self.assertEqual(self.request("GET", "/api/screen")[1]["state"], "on")

    def test_rejects_bad_state_and_foreign_callers(self):
        self.assertEqual(self.request("POST", "/api/screen", {"state": "dim"})[0], 400)
        self.assertEqual(self.request("POST", "/api/screen", {})[0], 400)
        self.assertEqual(self.request("POST", "/api/screen", {"state": "off"}, {"Host": "attacker.example"})[0], 403)
        self.assertEqual(self.request("POST", "/api/screen", {"state": "off"}, {"Origin": "http://attacker.example"})[0], 403)
        self.assertEqual(self.request("GET", "/api/screen")[1]["state"], "on")

    def test_state_carries_the_screen_settings_to_the_page(self):
        status, state = self.request("GET", "/api/state")
        self.assertEqual(status, 200)
        self.assertEqual(state["screen"]["method"], "backlight")
        self.assertIn("idle_minutes", state["screen"])


class PollOnce(unittest.TestCase):
    def test_offline_since_and_alert_kind(self):
        c = server.Collector(cfg(alert_confirm_samples=1))
        up = {**host(), "running": 0, "total": 0}
        down = {"name": "a", "address": "10.0.0.1", "online": False}
        def poll(result, now):
            with mock.patch.object(server, "collect_host", return_value=copy.deepcopy(result)), \
                    mock.patch.object(server.time, "time", return_value=now):
                c.poll_once()
            return c.snapshot()["hosts"][0]
        self.assertNotIn("since", poll(down, 100))   # never seen online: we don't know since when
        poll(up, 200)
        self.assertEqual(poll(down, 300)["since"], 300)
        again = poll(down, 400)
        self.assertEqual((again["since"], again["alerts"][0]["kind"]), (300, "down"))
        self.assertNotIn("since", poll(up, 500))

    def test_paused_server_is_not_contacted_and_never_alerts(self):
        c = server.Collector(cfg(alert_confirm_samples=1, hosts=[
            {"name": "a", "address": "10.0.0.1"}, {"name": "b", "address": "10.0.0.2", "paused": True}]))
        with mock.patch.object(server, "fetch_json", side_effect=OSError("down")) as fetch:
            c.poll_once()
        self.assertFalse([u for u in (call.args[0] for call in fetch.call_args_list) if "10.0.0.2" in u])
        state = c.snapshot()
        self.assertEqual([h["status"] for h in state["hosts"]], ["down", "paused"])
        self.assertEqual([a["host"] for a in state["alerts"]], ["a"])
        self.assertEqual((state["summary"]["hosts"], state["summary"]["paused"]), (1, 1))

    def test_demo_poll_strips_internal_keys_and_debounces(self):
        c = server.Collector(cfg(hosts=[{"name": "n", "address": "x"}] * 3), demo=True)
        c.poll_once()
        first = c.snapshot()
        self.assertEqual(first["alerts"], [])  # demo problems are not yet confirmed
        c.poll_once()
        second = c.snapshot()
        self.assertTrue(second["alerts"])
        self.assertTrue(all("key" not in a for a in second["alerts"]))
        self.assertTrue(all("key" not in a for h in second["hosts"] for a in h["alerts"]))


class DiskWarnPerServer(unittest.TestCase):
    def test_own_level_wins(self):
        full = [{"mount": "/", "pct": 92.0}]
        self.assertTrue(server.evaluate(host(disks=full), cfg(), {})["alerts"])
        self.assertFalse(server.evaluate(host(disks=full), cfg(), {"disk_warn": 95})["alerts"])

    def test_saved_from_the_screen(self):
        setup = server.ServerSetup(None, None)
        hosts = [{"name": "a", "address": "10.0.0.1"}]
        body = {"target": "a", "name": "a", "address": "10.0.0.1", "port": 61208}
        hosts = setup.edit(hosts, "update", {**body, "disk_warn": 95})
        self.assertEqual(hosts[0]["disk_warn"], 95)
        self.assertEqual(setup.edit(hosts, "update", body)[0]["disk_warn"], 95)   # not sent: kept
        self.assertNotIn("disk_warn", setup.edit(hosts, "update", {**body, "disk_warn": None})[0])
        for bad in (0, 101, "90", True):
            with self.assertRaises(server.ActionError):
                setup.edit(hosts, "update", {**body, "disk_warn": bad})


if __name__ == "__main__":
    unittest.main()
