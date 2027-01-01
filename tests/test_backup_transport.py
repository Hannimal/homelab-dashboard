"""Exercise age and the OpenSSH SFTP batch protocol without a network or root."""

from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

PI = Path(__file__).resolve().parents[1] / "pi"
sys.path.insert(0, str(PI))
import recovery

SFTP_SERVER = Path("/usr/lib/openssh/sftp-server")


@unittest.skipUnless(SFTP_SERVER.exists() and shutil.which("sftp"), "needs OpenSSH SFTP")
class BackupTransport(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.remote = self.root / "nas"
        self.remote.mkdir()
        self.key = self.root / "identity"
        self.config = self.root / "config.json"
        cfg = json.loads((PI / "config.example.json").read_bytes())
        cfg["pin"] = "synthetic-only"
        self.config.write_text(json.dumps(cfg))
        self.state = self.root / "servers.json"
        self.state.write_text(json.dumps({"base": cfg["hosts"], "hosts": cfg["hosts"][::-1]}))
        self.settings = self.root / "settings.json"
        self.settings.write_text(json.dumps({"poll_seconds": [10, 5]}))
        for filename in ("ssh_config", "id_ed25519", "known_hosts"):
            self.private_file(filename, "unused for local SFTP")

    def private_file(self, name, value):
        path = self.root / name
        path.write_text(value)
        path.chmod(0o600)

    def transfer(self, fake_age=False):
        run = recovery.run

        def local(cmd, **kwargs):
            if cmd[0] == "sftp":
                # Keep the upload commands intact, substituting a local SFTP transport.
                self.assertIn("-oStrictHostKeyChecking=yes", cmd)
                self.assertIn("-oBatchMode=yes", cmd)
                return run(["sftp", "-D", SFTP_SERVER, "-b", "-"], cwd=self.remote, **kwargs)
            if fake_age:
                return b"age-encryption.org/v1\nfixture"
            return run(cmd, **kwargs)

        with patch.multiple(recovery, SETUP=self.root, STATE=self.root, CONFIG=self.config, run=local), \
                redirect_stdout(StringIO()) as output:
            recovery.backup()
        self.assertNotIn("synthetic-only", output.getvalue())
        archive, = self.remote.iterdir()
        self.assertEqual(archive.suffix, ".age")
        self.assertNotIn(b"synthetic-only", archive.read_bytes())
        return archive

    def test_sftp_batch_and_rename(self):
        self.private_file("recipient.txt", "age1" + "a" * 58)
        self.transfer(fake_age=True)

    @unittest.skipUnless(shutil.which("age") and shutil.which("age-keygen"), "needs age")
    def test_real_encryption_upload_decrypt_and_tamper(self):
        subprocess.run(["age-keygen", "-o", self.key], stderr=subprocess.DEVNULL, check=True)
        self.private_file("recipient.txt", subprocess.check_output(["age-keygen", "-y", self.key]).decode())
        archive = self.transfer()
        files, _ = recovery.decrypt(archive, self.key)
        self.assertEqual(files, (self.config.read_bytes(), self.state.read_bytes(), self.settings.read_bytes()))
        check = [PI / "restore.sh", "--check", "-i", self.key, archive]
        subprocess.run(check, check=True, capture_output=True)
        archive.write_bytes(archive.read_bytes()[:-1])
        result = subprocess.run(check, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn(b"synthetic-only", result.stdout + result.stderr)
