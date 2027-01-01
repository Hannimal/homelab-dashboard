"""Installer checks with isolated files and no root privileges."""

import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

PI = Path(__file__).resolve().parents[1] / "pi"
sys.path.insert(0, str(PI))
import install_config


class InstallSettings(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.src = Path(temp.name)
        self.live = self.src / "installed" / "config.json"
        self.live.parent.mkdir()
        self.seed = self.src / "config.json"
        self.sample = (PI / "config.example.json").read_text()
        (self.src / "config.example.json").write_text(self.sample)

    def install(self, controls=False):
        with patch.object(os, "chown"), patch.object(os, "fchown"):
            install_config.configure(self.src, self.live, os.getgid(), controls)

    def test_seed_only_once_and_keep_live_pin_and_formatting(self):
        self.seed.write_text(self.sample)
        self.install()
        self.assertEqual(self.live.stat().st_mode & 0o777, 0o640)
        cfg = json.loads(self.sample)
        cfg["pin"] = "0000"
        original = json.dumps(cfg, indent=4) + "\n"
        self.live.write_text(original)
        self.seed.write_text("invalid")
        with patch("getpass.getpass", side_effect=AssertionError):
            self.install(controls=True)
        self.assertEqual(self.live.read_text(), original)

    def test_preserve_legacy_pin(self):
        self.live.write_text(json.dumps({**json.loads(self.sample), "wifi_pin": "0011"}))
        with patch("getpass.getpass", side_effect=AssertionError):
            self.install(controls=True)
        self.assertEqual(json.loads(self.live.read_text())["wifi_pin"], "0011")

    def test_new_pin_saved_without_resetting_settings(self):
        self.install()
        with patch("getpass.getpass", return_value="0123"):
            self.install(controls=True)
        self.assertEqual(json.loads(self.live.read_text()), {**json.loads(self.sample), "pin": "0123"})

    def test_invalid_settings_are_never_replaced_by_the_example(self):
        self.seed.write_text('{"hosts":[]}')
        with self.assertRaises(ValueError):
            self.install()
        self.assertFalse(self.live.exists())
        self.live.write_text("broken")
        self.seed.write_text(self.sample)
        with self.assertRaises(ValueError):
            self.install()
        self.assertEqual(self.live.read_text(), "broken")

    def test_edit_during_pin_prompt_is_preserved(self):
        self.install()
        def edit(*args):
            self.live.write_text("changed by another editor")
            return "4321"
        with patch("getpass.getpass", side_effect=edit), self.assertRaises(ValueError):
            self.install(controls=True)
        self.assertEqual(self.live.read_text(), "changed by another editor")

    def test_refuse_symlink(self):
        self.live.symlink_to(self.seed)
        with self.assertRaises(ValueError):
            self.install()
        self.assertFalse(self.seed.exists())
