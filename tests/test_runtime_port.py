import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pi"))
import server  # noqa: E402


class RuntimePort(unittest.TestCase):
    def test_published_port_is_readable_under_private_umask(self):
        with tempfile.TemporaryDirectory() as runtime_dir:
            path = Path(runtime_dir) / "port"
            mask = os.umask(0o077)
            try:
                server.publish_port(runtime_dir, 49152)
                server.publish_port(runtime_dir, 49153)
            finally:
                os.umask(mask)
            self.assertEqual(path.read_text(encoding="ascii"), "49153\n")
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o644)
            self.assertEqual(list(path.parent.iterdir()), [path])

    def test_main_publishes_actual_bound_port_before_serving(self):
        cfg = {**server.DEFAULTS, "port": 0, "hosts": [{"name": "NAS", "address": "nas.lan"}]}
        with mock.patch.dict(os.environ, {"RUNTIME_DIRECTORY": "/mock/runtime"}), \
                mock.patch.object(sys, "argv", ["server.py", "--demo"]), \
                mock.patch.object(server, "load_config", return_value=cfg), \
                mock.patch.object(server, "Collector"), \
                mock.patch.object(server.logging, "basicConfig"), \
                mock.patch.object(server.threading, "Thread"), \
                mock.patch.object(server, "ThreadingHTTPServer") as http, \
                mock.patch.object(server, "publish_port") as publish, \
                self.assertLogs("homelab", "INFO") as logs:
            httpd = http.return_value.__enter__.return_value
            httpd.server_address = ("127.0.0.1", 49152)
            httpd.serve_forever.side_effect = lambda: publish.assert_called_once_with("/mock/runtime", 49152)
            server.main()
            httpd.serve_forever.assert_called_once_with()
        self.assertIn("49152", logs.output[0])
        self.assertNotIn("nas.lan", logs.output[0])
