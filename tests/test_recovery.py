"""No root, systemd, network, age keys or live Pi files needed."""
import contextlib
import fcntl
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pi"))
import recovery as r  # noqa: E402


HOST = {"name": "sample", "address": "192.0.2.1"}
ADDED = {"name": "added", "address": "other.example", "paused": True}
CFG = {"hosts": [HOST], "pin": "synthetic-pin", "port": 8765, "screen": {"method": "none"}}
CONFIG = json.dumps(CFG, indent=2).encode() + b"\n"
SERVERS = json.dumps({"base": [HOST], "hosts": [ADDED, HOST]}).encode()
SETTINGS = json.dumps({"screen.off_at": ["22:00", ""], "screen.on_at": ["08:00", ""]}).encode()


class Archive(unittest.TestCase):
    @mock.patch.object(r, "service")
    @mock.patch.object(r.http.client, "HTTPConnection")
    def test_health_requires_port_and_merged_list_on_loopback(self, connection, service):
        with mock.patch.object(r, "read_file", return_value=b"8765\n"):
            ok = mock.Mock(status=200)
            ok.read.return_value = b"ok"
            state = mock.Mock(status=200)
            connection.return_value.getresponse.side_effect = [ok, state, ok, state]
            state.read.return_value = SERVERS
            r.check_health({**CFG, "listen": "0.0.0.0"}, SERVERS)
            connection.assert_called_once_with("127.0.0.1", 8765, timeout=1)
            service.assert_called_once_with("is-active")
            state.read.return_value = CONFIG
            with self.assertRaisesRegex(r.RecoveryError, "server list"):
                r.check_health(CFG, SERVERS)
        with mock.patch.object(r, "read_file", return_value=b"8080\n"):
            with self.assertRaisesRegex(r.RecoveryError, "port"):
                r.check_health(CFG, SERVERS)

    @unittest.skipUnless(hasattr(os, "memfd_create"), "needs Linux")
    def test_decrypt_passes_private_identity_by_fd_and_rejects_plugins(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "sample.age"
            archive.write_bytes(b"synthetic ciphertext")
            key = Path(tmp) / "key"
            key.touch(mode=0o600)
            identity = b"AGE-SECRET-KEY-1" + b"A" * 58 + b"\n"
            key.write_bytes(b"# comment\n" + identity)
            run = r.run

            def check(cmd, *, data, **kwargs):
                self.assertEqual(data, archive.read_bytes())
                self.assertEqual(cmd[:3], ["age", "-d", "-i"])
                self.assertEqual(run(["cat", cmd[-1]], **kwargs), identity)
                return r.pack(CONFIG, SERVERS)

            with mock.patch.object(r, "run", side_effect=check):
                self.assertEqual(r.decrypt(archive, key), ((CONFIG, SERVERS, None), CFG))
                key.write_bytes(b"AGE-PLUGIN-EXAMPLE-1ABC\n")
                with self.assertRaises(ValueError):
                    r.decrypt(archive, key)

    def test_round_trip_preserves_bytes_and_absence(self):
        for state in (None, SERVERS):
            files, cfg = r.unpack(r.pack(CONFIG, state))
            self.assertEqual(files, (CONFIG, state, None))
            self.assertEqual(cfg, CFG)

    def test_invalid_or_ambiguous_envelopes(self):
        obj = json.loads(r.pack(CONFIG, SERVERS))
        for change in ({"version": True}, {"version": 3}, {"version": 1}, {"../../file": 1},
                       {"servers.json": {}}, {"config.json": "[]"}):
            with self.assertRaises(ValueError):
                r.unpack(json.dumps({**obj, **change}).encode())
        for data in (b"{}", b'{"a":1,"a":2}', b"incomplete"):
            with self.assertRaises(ValueError):
                r.unpack(data)

    def test_settings_saved_on_the_screen(self):
        files, _ = r.unpack(r.pack(CONFIG, None, SETTINGS))
        self.assertEqual(files, (CONFIG, None, SETTINGS))
        for bad in (b"[]", b'{"pin": ["1", ""]}', b'{"poll_seconds": [0, 5]}', b'{"poll_seconds": 5}'):
            with self.assertRaises(ValueError):
                r.pack(CONFIG, None, bad)

    def test_version_1_backups_still_restore(self):
        old = {"version": 1, "config.json": CONFIG.decode(), "servers.json": SERVERS.decode()}
        self.assertEqual(r.unpack(json.dumps(old).encode())[0], (CONFIG, SERVERS, None))

    def test_reject_byte_order_mark(self):
        for config, saved in ((b"\xef\xbb\xbf" + CONFIG, None), (CONFIG, b"\xef\xbb\xbf" + SERVERS)):
            with self.assertRaises(ValueError):
                r.pack(config, saved)

    def test_invalid_documents(self):
        for change in ({"hosts": []}, {"hosts": [HOST, HOST]}, {"port": True},
                       {"listen": "127.0.0.1:bad"}, {"listen": "::1"},
                       {"timeout_seconds": 0}, {"screen": {"on_at": "08:00"}},
                       {"thresholds": {"cpu_warn": float("nan")}}, {"pin": []}):
            with self.assertRaises(ValueError):
                r.pack(json.dumps({**CFG, **change}).encode(), None)
        for state in ({}, {"base": [HOST], "hosts": []}, {"base": {}, "hosts": [HOST]},
                      {"base": [HOST], "hosts": [{**HOST, "paused": 1}]},
                      {"base": [HOST], "hosts": [{**HOST, "address": "host/path"}]}):
            with self.assertRaises(ValueError):
                r.pack(CONFIG, json.dumps(state).encode())


class Recovery(unittest.TestCase):
    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        paths = {name: self.root / name for name in ("CONFIG", "STATE", "PRIVATE", "SAFETY", "SETUP", "PORT")}
        stack.enter_context(mock.patch.multiple(r, **paths))
        self.output = stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
        self.service = stack.enter_context(mock.patch.object(r, "service"))
        self.health = stack.enter_context(mock.patch.object(r, "check_health"))
        self.chown = stack.enter_context(mock.patch("os.fchown"))
        stack.enter_context(mock.patch("grp.getgrnam", return_value=mock.Mock(gr_gid=123)))
        r.STATE.mkdir()
        r.CONFIG.write_bytes(CONFIG)
        self.saved = r.STATE / "servers.json"
        self.saved.write_bytes(SERVERS)
        r.SETUP.mkdir(mode=0o700)
        for name in ("recipient.txt", "ssh_config", "id_ed25519", "known_hosts"):
            path = r.SETUP / name
            path.write_bytes(b"age1" + b"a" * 58 + b"\n")
            path.chmod(0o600)

    def test_absence_removes_stale_edits_and_saves_previous(self):
        r.restore((CONFIG, None, None), CFG, True)
        self.assertFalse(self.saved.exists())
        folder, = r.SAFETY.iterdir()
        self.assertEqual(stat.S_IMODE(folder.stat().st_mode), 0o700)
        self.assertEqual((folder / "servers.json").read_bytes(), SERVERS)
        self.assertEqual((folder / "config.json").read_bytes(), CONFIG)
        self.assertEqual(stat.S_IMODE((folder / "config.json").stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(r.CONFIG.stat().st_mode), 0o640)
        self.chown.assert_any_call(mock.ANY, 0, 123)
        self.assertEqual(self.service.call_args_list, [mock.call("stop"), mock.call("start")])
        self.health.assert_called_once_with(CFG, None)
        self.assertNotIn(CFG["pin"], self.output.getvalue())

    def test_fresh_dynamic_user(self):
        self.saved.unlink()
        r.CONFIG.unlink()
        r.STATE.rename(r.PRIVATE)
        r.STATE.symlink_to(r.PRIVATE)
        r.restore((CONFIG, SERVERS, SETTINGS), CFG, False)
        self.assertEqual(r.snapshot(), (CONFIG, SERVERS, SETTINGS))
        self.assertEqual(stat.S_IMODE(self.saved.stat().st_mode), 0o600)
        self.chown.assert_called_with(mock.ANY, r.PRIVATE.stat().st_uid, r.PRIVATE.stat().st_gid)
        self.assertFalse(r.SAFETY.exists())

    def test_refuse_either_existing_file_before_stop(self):
        r.CONFIG.unlink()
        with self.assertRaisesRegex(r.RecoveryError, "--replace"):
            r.restore((CONFIG, None, None), CFG, False)
        self.service.assert_not_called()
        self.assertEqual(self.saved.read_bytes(), SERVERS)

    def test_rollback_on_health_failure(self):
        self.health.side_effect = OSError("unhealthy")
        new = {**CFG, "port": 8181}
        with self.assertRaisesRegex(r.RecoveryError, "reinstated"):
            r.restore((json.dumps(new).encode(), None, None), new, True)
        self.assertEqual(r.snapshot(), (CONFIG, SERVERS, None))
        self.assertEqual(self.service.call_args_list, [mock.call("stop"), mock.call("start")] * 2)

    def test_rollback_on_second_file_failure(self):
        original = os.replace

        def fail_once(src, dst):
            if dst == self.saved and r.CONFIG.read_bytes() != CONFIG:
                raise OSError("write failed")
            original(src, dst)

        with mock.patch("os.replace", side_effect=fail_once):
            with self.assertRaisesRegex(r.RecoveryError, "reinstated"):
                r.restore((CONFIG.strip(), SERVERS, None), CFG, True)
        self.assertEqual(r.snapshot(), (CONFIG, SERVERS, None))

    def test_reject_foreign_symlinks_hardlinks_and_oversize(self):
        self.saved.unlink()
        self.saved.symlink_to(r.CONFIG)
        with self.assertRaises(OSError):
            r.snapshot()
        self.saved.unlink()
        os.link(r.CONFIG, self.saved)
        with self.assertRaises(ValueError):
            r.snapshot()
        self.saved.unlink()
        self.saved.write_bytes(b"x" * (r.LIMIT + 1))
        with self.assertRaises(ValueError):
            r.snapshot()
        r.STATE.rename(r.PRIVATE)
        r.STATE.symlink_to(self.root)
        with self.assertRaises(ValueError):
            r.state_directory()

    @mock.patch.object(r, "run")
    def test_backup_stages_only_ciphertext_and_propagates_upload_failure(self, run):
        encrypted = b"age-encryption.org/v1\nsynthetic-ciphertext"
        def transport(cmd, *, data, **kwargs):
            if cmd[0] == "age":
                self.assertEqual(r.unpack(data)[0], (CONFIG, SERVERS, None))
                return encrypted
            self.assertIn("-oBatchMode=yes", cmd)
            self.assertIn("-oStrictHostKeyChecking=yes", cmd)
            self.assertEqual(cmd[-1], "dashboard-backup")
            put, rename = data.decode().splitlines()
            verb, local, partial = put.split()
            self.assertEqual(verb, "put")
            self.assertEqual(Path(local).read_bytes(), encrypted)
            self.assertEqual(rename, f"rename {partial} {Path(local).name}")
            self.assertTrue(partial.endswith(".part"))
            self.local = Path(local)
            raise subprocess.CalledProcessError(1, cmd)
        run.side_effect = transport
        with self.assertRaisesRegex(r.RecoveryError, "SFTP failed"):
            r.backup()
        self.assertFalse(self.local.exists())
        self.assertEqual(self.output.getvalue(), "")

    @mock.patch.object(r, "run")
    def test_no_upload_on_encryption_failure_or_open_permissions(self, run):
        run.side_effect = subprocess.CalledProcessError(1, ["age"])
        with self.assertRaisesRegex(r.RecoveryError, "Encryption failed"):
            r.backup()
        (r.SETUP / "ssh_config").chmod(0o644)
        with self.assertRaises(ValueError):
            r.backup()
        self.assertEqual(run.call_count, 1)

    @mock.patch("os.umask")
    def test_check_only_and_lock(self, umask):
        argv = ["recovery.py", "restore", "-i", "id", "sample.age"]
        with mock.patch.object(r, "decrypt", return_value=((CONFIG, None, None), CFG)), \
                mock.patch.object(sys, "argv", argv + ["--check"]):
            r.main()
        lock = os.open(r.CONFIG.parent, os.O_DIRECTORY | os.O_RDONLY)
        self.addCleanup(os.close, lock)
        with mock.patch.object(sys, "argv", ["recovery.py", "backup"]), \
                mock.patch("os.geteuid", return_value=0):
            fcntl.flock(lock, fcntl.LOCK_EX)
            with self.assertRaisesRegex(r.RecoveryError, "running"):
                r.main()
        self.service.assert_not_called()
        self.assertEqual(r.snapshot(), (CONFIG, SERVERS, None))
