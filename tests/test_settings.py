"""The Settings page (screen sleep, alert levels, poll rate) and the root fan helper."""
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pi"))
import fan  # noqa: E402
import server  # noqa: E402
from test_server import LocalHttpBase  # noqa: E402

BOOT = "[all]\n# dtoverlay=gpio-fan,gpiopin=2\ndtoverlay=gpio-fan,gpiopin=14,temp=45000\nenable_uart=0\n"


class SettingsHttp(LocalHttpBase):
    def setUp(self):
        super().setUp()
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = d.name
        self.config = os.path.join(d.name, "config.json")
        self.saved = os.path.join(d.name, "settings.json")
        self.write_config()
        self.collector.cfg = server.load_config(self.config, None, self.saved)
        self.collector.settings_path = self.saved

    def write_config(self, **extra):
        with open(self.config, "w") as f:
            json.dump({"pin": "4321", "hosts": [{"name": "a", "address": "10.0.0.1"}], **extra}, f)

    def reload(self):
        return server.load_config(self.config, None, self.saved)

    def call(self, action="save", **body):
        return self.post(self.base, "/api/settings", {"pin": "4321", "action": action, **body})

    def test_save_applies_at_once_and_survives_a_restart(self):
        status, body = self.call(values={"screen.off_at": "23:00", "screen.on_at": "09:00", "thresholds.temp_warn": 70})
        self.assertEqual((status, body["values"]["screen.off_at"]), (200, "23:00"))
        self.assertTrue(self.collector.kick.is_set())
        for cfg in (self.collector.cfg, self.reload()):
            self.assertEqual((cfg["screen"]["on_at"], cfg["thresholds"]["temp_warn"]), ("09:00", 70))
        self.assertEqual(self.call("get")[1]["values"]["thresholds.temp_warn"], 70)

    def test_a_later_edit_in_config_json_wins_for_that_key(self):
        self.call(values={"thresholds.cpu_warn": 70, "thresholds.mem_warn": 70})
        self.write_config(thresholds={"cpu_warn": 95})
        levels = self.reload()["thresholds"]
        self.assertEqual((levels["cpu_warn"], levels["mem_warn"]), (95, 70))

    def test_setting_the_config_value_again_forgets_the_override(self):
        self.call(values={"poll_seconds": 10})
        self.call(values={"poll_seconds": 5})
        self.assertEqual(Path(self.saved).read_text().strip(), "{}")

    def test_bad_values_change_nothing(self):
        for values in ({"pin": "9999"}, {"poll_seconds": 0}, {"poll_seconds": True}, {"screen.off_at": "25:00"},
                       {"screen.method": "rm -rf"}, {"screen.off_at": "23:00"}, [1]):
            self.assertEqual(self.call(values=values)[0], 400, values)
        self.assertFalse(os.path.exists(self.saved))

    def test_needs_the_pin_and_the_pi_itself(self):
        self.assertEqual(self.post(self.base, "/api/settings", {"pin": "0000", "action": "get"})[0], 403)
        self.assertEqual(self.post(self.base, "/api/settings", {"pin": "4321", "action": "get"},
                                   headers={"Host": "attacker.example"})[0], 403)

    def test_failed_save_and_damaged_file(self):
        with mock.patch.object(server, "save_json", side_effect=PermissionError), self.assertLogs("homelab", "ERROR"):
            self.assertEqual(self.call(values={"poll_seconds": 10})[0], 500)
        self.assertEqual(self.collector.cfg["poll_seconds"], 5)
        Path(self.saved).write_text('{"poll_seconds": ')
        with self.assertLogs("homelab", "ERROR"):
            self.assertEqual(self.reload()["poll_seconds"], 5)

    def test_fan(self):
        settings = self.collector.settings
        settings.demo = False
        settings.fan_path = os.path.join(self.dir, "fan.json")
        boot = Path(self.dir) / "config.txt"
        boot.write_text(BOOT)
        with mock.patch.object(fan, "BOOT_CONFIGS", (str(boot),)):
            with mock.patch.object(fan, "HELPER_UNIT", str(boot) + ".missing"):
                self.assertEqual(self.call(fan_temp=60)[0], 503)
            with mock.patch.object(fan, "HELPER_UNIT", str(boot)):
                self.assertEqual(self.call(fan_temp=90)[0], 400)
                # no helper running: the request is written but never applied
                settings.FAN_WAIT_S = 0
                self.assertEqual(self.call(fan_temp=60)[0], 502)
                settings.FAN_WAIT_S = 3
                helper = threading.Timer(0.3, fan.apply, [settings.fan_path])
                helper.start()
                self.addCleanup(helper.join)
                status, body = self.call(fan_temp=60)
                self.assertEqual((status, body["fan"]["temp"]), (200, 60))


class FanHelper(unittest.TestCase):
    def test_reads_and_changes_only_the_temperature(self):
        self.assertEqual(fan.read_temp(BOOT), 45)
        self.assertEqual(fan.with_temp(BOOT, 60), BOOT.replace("temp=45000", "temp=60000"))
        self.assertEqual(fan.read_temp("dtoverlay=gpio-fan\n"), fan.DEFAULT_C)
        self.assertEqual(fan.with_temp("dtoverlay=gpio-fan # case fan\r\nx=1\r\n", 50),
                         "dtoverlay=gpio-fan,temp=50000 # case fan\r\nx=1\r\n")
        self.assertIsNone(fan.read_temp("dtoverlay=gpio-fanatic\n#dtoverlay=gpio-fan\n"))

    def test_refuses_bad_requests(self):
        with tempfile.TemporaryDirectory() as d:
            request, boot = Path(d) / "fan.json", Path(d) / "config.txt"
            boot.write_text(BOOT)
            with mock.patch.object(fan, "BOOT_CONFIGS", (str(boot),)):
                for text in ('{"temp": 90}', '{"temp": "60"}', '{"temp": true}', '[60]', 'x', ' ' * 300):
                    request.write_text(text)
                    with self.assertRaises(ValueError):
                        fan.apply(str(request))
                target = Path(d) / "elsewhere"
                target.write_text('{"temp": 60}')
                request.unlink()
                request.symlink_to(target)
                with self.assertRaises(OSError):
                    fan.apply(str(request))
                self.assertEqual(boot.read_text(), BOOT)
                boot.write_text("enable_uart=0\n")
                with self.assertRaisesRegex(ValueError, "gpio-fan"):
                    fan.apply(str(target))


if __name__ == "__main__":
    unittest.main()
