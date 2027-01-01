# Back up the Pi to a NAS or another server

The installer puts the tools in `/opt/homelab-dashboard` and installs a **disabled** timer on first install. Updates keep its current state. Configure this **before** an SD card fails. For a replacement card, see [Rebuild the Pi](rebuild.md).

Each run checks and encrypts up to three files together.

- `/opt/homelab-dashboard/config.json` contains the PIN, hosts, thresholds and screen settings.
- `/var/lib/homelab-dashboard/servers.json` records on-screen changes, pauses and order. A missing file means no saved edits. An invalid file fails the backup.
- `/var/lib/homelab-dashboard/settings.json` holds the values saved on the Dashboard settings page. It may be missing too. The fan temperature lives in the OS's `config.txt`, so it is not included.

The versioned snapshot preserves the JSON text. Each file must be UTF-8, at most 1 MiB each, with unique keys, valid host lists and supported settings. The kiosk and restore checks require IPv4 loopback access. Use `127.0.0.1` (default) or `localhost`. The wildcard `0.0.0.0` or empty string also works but exposes the dashboard on the network. The server list needs both `base` and `hosts`. Backups exclude OS configuration, Wi-Fi credentials, polkit rules, SSH keys and the recovery key. Record your installation flags and network setup separately.

## 1. Keep the decryption key off the Pi

On a trusted Linux computer with [age](https://github.com/FiloSottile/age) installed, create the key **once**, outside the checkout. Use a private directory on encrypted storage.

```bash
umask 077
mkdir -m 700 ~/dashboard-recovery
cd ~/dashboard-recovery
age-keygen -o dashboard.agekey
age-keygen -y dashboard.agekey > recipient.txt
scp recipient.txt you@pi.example:recipient.txt
```

Keep a second offline copy of `dashboard.agekey`. Losing it makes the backups unusable. Only the public recipient goes to the running Pi. Anyone with the recipient can create a new encrypted file, so **only restore from your trusted backup store**. Protect its history with independent snapshots or immutable retention.

## 2. Set up a dedicated SFTP account

On the NAS, give the Pi an SFTP-only account confined to a private, writable starting directory. It needs to upload and rename files. Use a separate admin account for recovery and retention. Keep multiple generations, for example 30 daily and 12 monthly. The Pi never prunes remote files. Monitor free space and alert if no new completed snapshot arrives for 36 hours.

On the Pi, after installing this version of the dashboard, run the following once. Keep the upload key separate from the recovery key. Leave existing keys in place when updating.

```bash
sudo apt-get update
sudo apt-get install -y age openssh-client
d=/etc/homelab-dashboard/backup
sudo install -d -m 0700 "$d"
sudo install -m 0600 ~/recipient.txt "$d/recipient.txt"
sudo ssh-keygen -t ed25519 -N '' -f "$d/id_ed25519"
sudo cat "$d/id_ed25519.pub"
```

Authorize **only the public key** printed by the last command on the NAS. Create the files below as root with mode 0600. Replace the example host, user and port. The backup service uses the dedicated SSH configuration as root, so keep it under root control.

```bash
sudoedit "$d/ssh_config"
```

```sshconfig
Host dashboard-backup
    HostName nas.example
    User dashboard-upload
    Port 22
    IdentityFile /etc/homelab-dashboard/backup/id_ed25519
    UserKnownHostsFile /etc/homelab-dashboard/backup/known_hosts
    IdentitiesOnly yes
    StrictHostKeyChecking yes
    BatchMode yes
```

Obtain the NAS SSH host public key from its console or administrator over a trusted channel. Put the verified host entry in `known_hosts`, in the form `nas.example ssh-ed25519 PUBLIC_KEY`. For a custom port, use `[nas.example]:2222` as the first field. Never accept an unverified scan.

```bash
sudoedit "$d/known_hosts"
sudo chmod 0600 "$d/ssh_config" "$d/known_hosts" "$d/id_ed25519" "$d/recipient.txt"
sudo systemctl start homelab-dashboard-backup.service
sudo journalctl -u homelab-dashboard-backup.service -n 10 --no-pager
```

The service runs `/opt/homelab-dashboard/backup.sh` as root without an interactive prompt. It uploads ciphertext under a temporary name and renames it to `dashboard-YYYYmmddTHHMMSSZ-<random>.age` on success. Ignore leftover `.part` files. If the run fails, check the file modes, recipient, host key, SFTP directory permissions, free space and local JSON. There is no plaintext fallback.

## 3. Prove you can recover, then enable the timer

Download one completed file from the NAS to the trusted Linux computer. The check uses Python 3.8 or later, Linux `/proc` and `age`. The identity must belong to the user running the check and have mode 0600. With the matching checkout, run this from its root, substituting the downloaded filename. This verifies decryption and the payload without installing anything, printing settings or stopping the dashboard.

```bash
./pi/restore.sh --check -i ~/dashboard-recovery/dashboard.agekey ~/dashboard-recovery/snapshot.age
```

On the Pi, turn on automatic backups. The timer runs daily between 03:00 and 03:15 local time and catches up after downtime.

```bash
sudo systemctl enable --now homelab-dashboard-backup.timer
systemctl list-timers homelab-dashboard-backup.timer
```

Repeat the check periodically and rehearse a full [restore on a spare card](rebuild.md). To take a snapshot after changing the list or PIN, run `sudo systemctl start homelab-dashboard-backup.service`. To pause the schedule, run `sudo systemctl disable --now homelab-dashboard-backup.timer`.
