import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pi"))
import server  # noqa: E402


class ServerOrder(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.config = Path(directory.name) / "config.json"
        self.saved = str(Path(directory.name) / "servers.json")
        self.hosts = [
            {"name": "NAS", "address": "nas.lan", "disk_mounts": ["/data"]},
            {"name": "Media", "address": "media.lan", "port": 61209, "paused": True,
             "expected_stopped": ["backup"]},
            {"name": "Router", "address": "router.lan"},
        ]
        self.write_config(self.hosts)
        self.collector = server.Collector(server.load_config(self.config, self.saved),
                                          demo=True, servers_path=self.saved)

    def write_config(self, hosts):
        self.config.write_text(json.dumps({"pin": "4321", "hosts": hosts}), encoding="utf-8")

    def move(self, before, after, pin="4321"):
        return self.collector.servers.run({"action": "reorder", "pin": pin, "before": before, "after": after})

    def test_move_preserves_server_details_and_sets_overview_order(self):
        result = self.move("Media", "NAS")
        self.assertEqual([h["name"] for h in result], ["Media", "NAS", "Router"])
        self.assertEqual(result[0], {"name": "Media", "address": "media.lan", "port": 61209, "paused": True})
        self.assertTrue(self.collector.kick.is_set())
        self.collector.poll_once()
        self.assertEqual([h["name"] for h in self.collector.snapshot()["hosts"]], ["Media", "NAS", "Router"])
        self.assertEqual(server.load_config(self.config, self.saved)["hosts"],
                         [self.hosts[1], self.hosts[0], self.hosts[2]])

    def test_repeated_move_does_not_save_or_move_again(self):
        expected = self.move("Media", "NAS")
        self.collector.kick.clear()
        with mock.patch.object(server, "save_servers") as save:
            self.assertEqual(self.move("Media", "NAS"), expected)
        save.assert_not_called()
        self.assertFalse(self.collector.kick.is_set())

    def test_order_survives_later_host_changes_in_config(self):
        self.move("Media", "NAS")
        nas = {**self.hosts[0], "address": "new-nas.lan"}
        new = {"name": "Office", "address": "office.lan"}
        self.write_config([nas, self.hosts[1], new])
        self.assertEqual(server.load_config(self.config, self.saved)["hosts"], [self.hosts[1], nas, new])

    def test_rejects_bad_pin_invalid_names_and_stale_pairs(self):
        for before, after, pin, status in (
            ("Media", "NAS", "0000", 403),
            ("Media", "Media", "4321", 400),
            (None, "Media", "4321", 400),
            ("NAS", "Router", "4321", 409),
            ("Unknown", "NAS", "4321", 409),
        ):
            with self.subTest(before=before, after=after, status=status):
                with self.assertRaises(server.ActionError) as error:
                    self.move(before, after, pin=pin)
                self.assertEqual(error.exception.status, status)
        self.assertEqual(self.collector.cfg["hosts"], self.hosts)
        self.assertFalse(Path(self.saved).exists())

    def test_failed_save_keeps_current_order(self):
        with mock.patch.object(server, "save_servers", side_effect=PermissionError), self.assertLogs("homelab", "ERROR"):
            with self.assertRaises(server.ActionError) as error:
                self.move("Media", "NAS")
        self.assertEqual(error.exception.status, 500)
        self.assertEqual(self.collector.cfg["hosts"], self.hosts)
        self.assertFalse(self.collector.kick.is_set())
