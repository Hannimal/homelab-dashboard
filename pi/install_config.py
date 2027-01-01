"""Install settings once. Run as root from install-pi.sh, never at service startup."""

import getpass
import grp
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import warnings

sys.path.insert(0, str(Path(__file__).resolve().parent))
import recovery


def configure(source, live, gid, controls):
    if live.is_symlink() or (live.exists() and not live.is_file()):
        raise ValueError("unsafe destination")
    existing = live.exists()
    seed = source / "config.json"
    if existing:
        path = live
        print("   Keeping live config.json. Any checkout copy is ignored.")
    elif seed.is_file() and not seed.is_symlink():
        path = seed
        print("   Using local config.json for the first install.")
    else:
        path = source / "config.example.json"
        print(f"   Using the example. Edit {live} with your server settings.")

    if existing:
        # Keep accepting hand-written settings supported by the installed app,
        # even when they predate the stricter checks for new backups.
        original = path.read_bytes()
        cfg = json.loads(original.decode())
        if not isinstance(cfg, dict) or not cfg.get("hosts"):
            raise ValueError("invalid existing configuration")
    else:
        cfg = recovery.validate_files(path.read_bytes(), None)
    needs_pin = controls and len(str(cfg.get("pin") or cfg.get("wifi_pin") or "")) < 4
    if existing:
        os.chown(live, 0, gid)
        os.chmod(live, 0o640)
        if not needs_pin:
            return

    if needs_pin:
        # Do not let getpass fall back to echoing input on a non-interactive tty.
        warnings.simplefilter("error", getpass.GetPassWarning)
        while True:
            pin = getpass.getpass("   Choose a PIN for on-screen controls (4-8 digits): ")
            if re.fullmatch(r"[0-9]{4,8}", pin):
                cfg["pin"] = pin
                break
            print("   Use 4 to 8 digits.")

    # Stage beside the destination. A first install must never clobber a file
    # created while the user was answering the prompt.
    with tempfile.NamedTemporaryFile(dir=live.parent, mode="w", delete=False) as out:
        staged = Path(out.name)
        try:
            json.dump(cfg, out, indent=2)
            out.write("\n")
            out.flush()
            os.fchown(out.fileno(), 0, gid)
            os.fchmod(out.fileno(), 0o640)
            os.fsync(out.fileno())
            if existing:
                if live.is_symlink() or live.read_bytes() != original:
                    raise ValueError("configuration changed during PIN prompt")
                os.replace(staged, live)
            else:
                os.link(staged, live)
        finally:
            staged.unlink(missing_ok=True)


if __name__ == "__main__":
    try:
        configure(Path(__file__).resolve().parent, Path("/opt/homelab-dashboard/config.json"),
                  grp.getgrnam("homelab-config").gr_gid, "--controls" in sys.argv)
    except (ValueError, KeyError, OSError, TypeError, EOFError, getpass.GetPassWarning, SystemExit):
        sys.exit("Could not install settings. Check the live config, first-install seed and permissions.")
