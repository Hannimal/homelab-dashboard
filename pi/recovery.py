"""Encrypted Pi settings backups. The archive never supplies filesystem paths."""
import argparse
import fcntl
import grp
import http.client
import json
import os
from pathlib import Path
import re
import secrets
import stat
import subprocess
import sys
import tempfile
import time

# The wrappers use isolated Python. Import only the sibling dashboard module.
if __package__:
    from . import server
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import server

CONFIG = Path("/opt/homelab-dashboard/config.json")
STATE = Path("/var/lib/homelab-dashboard")
PRIVATE = Path("/var/lib/private/homelab-dashboard")
SETUP = Path("/etc/homelab-dashboard/backup")
SAFETY = Path("/var/backups/homelab-dashboard")
PORT = Path("/run/homelab-dashboard/port")
LIMIT = 1024 * 1024  # per settings file
UNIT = "homelab-dashboard.service"


class RecoveryError(Exception):
    """Only these fixed messages (never parsed values or command errors) reach logs."""


def require(condition):
    if not condition:
        raise ValueError("Invalid dashboard data")


def validate_lists(data, *keys):
    for key in keys:
        values = data.get(key, [])
        require(isinstance(values, list) and all(isinstance(s, str) for s in values))


def validate_hosts(hosts):
    require(isinstance(hosts, list) and hosts)
    names = set()
    for host in hosts:
        require(isinstance(host, dict))
        try:
            name, address, _ = server.ServerSetup.validate(host)
        except server.ActionError:
            raise ValueError("Invalid host") from None
        require(name == host["name"] and address == host["address"] and name not in names)
        names.add(name)
        require(isinstance(host.get("paused", False), bool))
        validate_lists(host, "disk_mounts", "expected_stopped")
        if "disk_warn" in host:
            server.check_disk_warn(host["disk_warn"])
        if "snmp" in host:
            server.qnap.check_settings(host["snmp"])


def validate_config(cfg):
    """Validate a parsed config, including settings the server only uses at poll time."""
    require(isinstance(cfg, dict))
    validate_hosts(cfg.get("hosts"))
    # Both the kiosk and post-restore checks connect to IPv4 loopback.
    require(cfg.get("listen", "127.0.0.1") in ("127.0.0.1", "localhost", "0.0.0.0", ""))
    port = cfg.get("port", 8080)
    require(type(port) is int and 1 <= port <= 65535)
    for key in ("pin", "wifi_pin"):
        require(type(cfg.get(key, "")) in (str, int))
    for key in ("poll_seconds", "timeout_seconds"):
        value = cfg.get(key, 1)
        require(type(value) in (float, int) and value > 0)
    samples = cfg.get("alert_confirm_samples", 2)
    require(type(samples) is int and samples > 0)
    levels = cfg.get("thresholds", {})
    require(isinstance(levels, dict) and all(type(v) in (float, int) for v in levels.values()))
    validate_lists(cfg, "hide_containers", "expected_stopped")
    require(isinstance(cfg.get("screen", {}), dict))
    try:
        server.check_screen({**server.DEFAULTS["screen"], **cfg.get("screen", {})})
    except SystemExit:
        raise ValueError("Invalid screen settings") from None
    json.dumps(cfg, allow_nan=False, ensure_ascii=False).encode("utf-8")


def unique_keys(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs))
    return obj


def validate_files(config, servers, settings=None):
    cfg = json.loads(config.decode(), object_pairs_hook=unique_keys)
    validate_config(cfg)
    if servers is not None:
        saved = json.loads(servers.decode(), object_pairs_hook=unique_keys)
        require(isinstance(saved, dict) and set(saved) == {"base", "hosts"})
        validate_hosts(saved["base"])
        validate_hosts(saved["hosts"])
        json.dumps(saved, allow_nan=False, ensure_ascii=False).encode("utf-8")
    if settings is not None:
        server.check_overrides(json.loads(settings.decode(), object_pairs_hook=unique_keys))
    return cfg


NAMES = ("config.json", "servers.json", "settings.json")


def pack(config, servers, settings=None):
    # Store the original UTF-8 text, including formatting. null means no screen edits.
    validate_files(config, servers, settings)
    obj = {"version": 2, **{name: data.decode() if data is not None else None
                            for name, data in zip(NAMES, (config, servers, settings))}}
    return json.dumps(obj, ensure_ascii=False).encode()


def unpack(data):
    obj = json.loads(data.decode(), object_pairs_hook=unique_keys)
    require(isinstance(obj, dict) and type(obj.get("version")) is int and obj["version"] in (1, 2))
    names = NAMES[:2] if obj["version"] == 1 else NAMES   # version 1 predates the Settings page
    require(set(obj) == {"version", *names})
    texts = [obj.get(name) for name in NAMES]
    require(isinstance(texts[0], str) and all(t is None or isinstance(t, str) for t in texts))
    files = tuple(t.encode() if t is not None else None for t in texts)
    require(all(len(data) <= LIMIT for data in files if data is not None))
    return files, validate_files(*files)


def private(info):
    require(info.st_uid == os.geteuid() and not info.st_mode & 0o077)


def read_file(path, *, optional=False, restricted=False, limit=LIMIT):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        if optional:
            return None
        raise
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1)
        if restricted:
            private(info)
        data = stream.read(limit + 1)
        require(len(data) <= limit)
        return data


def state_directory():
    # systemd's DynamicUser uses a symlink into /var/lib/private. A fixed
    # service user has a real directory. Never follow a link to another target.
    directory = STATE.resolve(strict=True)
    require(directory in (STATE, PRIVATE) and directory.is_dir())
    return directory


def run(cmd, *, data=None, timeout=60, **kwargs):
    return subprocess.run(cmd, input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          check=True, timeout=timeout, **kwargs).stdout


def backup():
    directory = state_directory()
    config = read_file(CONFIG)
    servers = read_file(directory / "servers.json", optional=True)
    settings = read_file(directory / "settings.json", optional=True)
    # servers.json changes by atomic rename. Catch a concurrent manual config edit.
    require(config == read_file(CONFIG))
    payload = pack(config, servers, settings)
    require(SETUP.resolve(strict=True) == SETUP)
    private(SETUP.stat())
    recipient = read_file(SETUP / "recipient.txt", restricted=True).strip()
    require(re.fullmatch(rb"age1[a-z0-9]{58}", recipient))
    ssh = SETUP / "ssh_config"  # root-trusted, including host, user and port
    for path in (ssh, SETUP / "id_ed25519", SETUP / "known_hosts"):
        require(read_file(path, restricted=True))
    try:
        encrypted = run(["age", "-r", recipient.decode()], data=payload)
    except (OSError, subprocess.SubprocessError):
        raise RecoveryError("Encryption failed. Check age and the public recipient.") from None
    require(encrypted.startswith(b"age-encryption.org/v1\n"))
    name = time.strftime("dashboard-%Y%m%dT%H%M%SZ-", time.gmtime()) + secrets.token_hex(8) + ".age"
    with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
        local = Path(tmp) / name
        local.write_bytes(encrypted)
        batch = f"put {local} .{name}.part\nrename .{name}.part {name}\n"
        try:
            run(["sftp", "-F", ssh, "-b", "-", "-i", SETUP / "id_ed25519",
                 f"-oUserKnownHostsFile={SETUP / 'known_hosts'}", "-oBatchMode=yes", "-oStrictHostKeyChecking=yes",
                 "-oIdentitiesOnly=yes", "-oIdentityAgent=none", "-oGlobalKnownHostsFile=/dev/null",
                 "-oUpdateHostKeys=no", "-oConnectTimeout=15", "dashboard-backup"],
                data=batch.encode(), timeout=120)
        except (OSError, subprocess.SubprocessError):
            raise RecoveryError("SFTP failed. Check the pinned host key, upload key and NAS permissions.") from None
    print(f"Uploaded {name}")


def decrypt(archive, identity):
    # Only a native identity. Pass it by anonymous memory file, never via argv.
    key = read_file(identity, restricted=True, limit=16384)
    keys = [line for line in key.splitlines() if line and not line.startswith(b"#")]
    require(len(keys) == 1 and re.fullmatch(rb"AGE-SECRET-KEY-1[A-Z0-9]{58}", keys[0]))
    ciphertext = read_file(archive, limit=5 * LIMIT)
    with os.fdopen(os.memfd_create("age-identity"), "wb") as fd:
        os.fchmod(fd.fileno(), 0o600)
        fd.write(keys[0] + b"\n")
        fd.flush()
        plaintext = run(["age", "-d", "-i", f"/proc/self/fd/{fd.fileno()}"],
                        data=ciphertext, pass_fds=(fd.fileno(),))
    return unpack(plaintext)


def write_file(path, data, owner, mode):
    if data is None:
        path.unlink(missing_ok=True)
    else:
        fd, tmp = tempfile.mkstemp(dir=path.parent)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fchown(fd, *owner)
                os.fchmod(fd, mode)
                os.fsync(fd)
            os.replace(tmp, path)
        finally:
            Path(tmp).unlink(missing_ok=True)
    fd = os.open(path.parent, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def install(files, gid):
    directory = state_directory()
    info = directory.stat()  # use the host mapping, also on id-mapped systemd mounts
    write_file(CONFIG, files[0], (0, gid), 0o640)
    for name, data in zip(NAMES[1:], files[1:]):
        write_file(directory / name, data, (info.st_uid, info.st_gid), 0o600)


def save_previous(files):
    SAFETY.mkdir(mode=0o700, exist_ok=True)
    require(SAFETY.resolve(strict=True) == SAFETY)
    private(SAFETY.stat())
    folder = Path(tempfile.mkdtemp(dir=SAFETY))
    for name, data in zip(NAMES, files):
        if data is not None:
            write_file(folder / name, data, (0, 0), 0o600)
    print(f"Previous settings saved in {folder}", flush=True)


def service(action):
    run(["systemctl", action, UNIT], timeout=120)


def check_health(cfg, servers):
    port = cfg.get("port", 8080)
    expected = server.merge_hosts(cfg["hosts"], json.loads(servers) if servers else None)

    def summary(hosts):
        return [(h["name"], h["address"], bool(h.get("paused"))) for h in hosts]

    for _ in range(20):
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=1)
        try:
            # The service only publishes its runtime port after binding the socket.
            if read_file(PORT, limit=8).strip() != str(port).encode():
                raise RecoveryError("Unexpected dashboard port.")
            connection.request("GET", "/healthz")
            response = connection.getresponse()
            if response.status == 200 and response.read(3) == b"ok":
                connection.request("GET", "/api/state")
                response = connection.getresponse()
                # server.py falls back to config.json if it can't read servers.json.
                actual = json.loads(response.read(8 * LIMIT))["hosts"]
                if response.status != 200 or summary(actual) != summary(expected):
                    raise RecoveryError("Dashboard did not load the expected server list.")
                service("is-active")
                return
        except (OSError, http.client.HTTPException):
            pass
        finally:
            connection.close()
        time.sleep(1)
    raise RecoveryError("Dashboard health check failed.")


def snapshot():
    directory = state_directory()
    return (read_file(CONFIG, optional=True),
            *(read_file(directory / name, optional=True) for name in NAMES[1:]))


def restore(files, cfg, replace):
    gid = grp.getgrnam("homelab-config").gr_gid
    if not replace and any(data is not None for data in snapshot()):
        raise RecoveryError("Settings exist. Use --replace to save a safety copy and overwrite.")
    service("stop")
    changed = False
    try:
        previous = snapshot()  # after stopping, so we keep any last on-screen edit
        if any(data is not None for data in previous):
            if not replace:
                raise RecoveryError("Settings appeared during restore. Retry with --replace.")
            save_previous(previous)
        changed = True
        install(files, gid)
        service("start")
        check_health(cfg, files[1])
    except BaseException:
        try:
            if changed:
                service("stop")
                install(previous, gid)
            service("start")
        except BaseException:
            raise RecoveryError("Rollback or restart failed. Check the service and safety copy.") from None
        raise RecoveryError("Restore failed. Previous settings reinstated and service started.") from None
    print("Settings restored. Dashboard health check passed.")


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False)
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("backup")
    restore_parser = commands.add_parser("restore", allow_abbrev=False)
    restore_parser.add_argument("-i", "--identity", type=Path, required=True)
    restore_parser.add_argument("archive", type=Path)
    mode = restore_parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="decrypt and validate only")
    mode.add_argument("--replace", action="store_true", help="save a safety copy and replace settings")
    args = parser.parse_args()
    os.umask(0o077)
    if args.action == "restore":
        try:
            files, cfg = decrypt(args.archive, args.identity)
        except (OSError, ValueError, TypeError, RecursionError, subprocess.SubprocessError):
            raise RecoveryError("Cannot validate backup. Check age, the archive, identity and permissions.") from None
        if args.check:
            print("Backup decrypted and validated. No changes made.")
            return
    if os.geteuid() != 0:
        raise RecoveryError("Run as root, or use restore --check.")
    lock = os.open(CONFIG.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RecoveryError("Another backup or restore is running.") from None
        if args.action == "backup":
            backup()
        else:
            restore(files, cfg, args.replace)
    finally:
        os.close(lock)


if __name__ == "__main__":
    try:
        main()
    except RecoveryError as exc:
        sys.exit(str(exc))
    except (OSError, ValueError, KeyError, TypeError, RecursionError, subprocess.SubprocessError):
        sys.exit("Recovery failed. Check file types, permissions, settings, age keys and SFTP setup.")
