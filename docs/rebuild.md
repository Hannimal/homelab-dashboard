# Rebuild the Pi after a dead SD card

The December 31 SD card failure left the server agents intact. Rebuild only the Pi. A [verified off-device backup](backups.md) restores both the live config and the on-screen server list, including its order. Without a previous backup, use the manual steps below.

## Prepare a fresh card

1. In Raspberry Pi Imager choose your Pi model, then **Raspberry Pi OS Lite (64-bit)**. Writing erases the card.
2. In customisation set the hostname, your user, Wi-Fi if needed, and turn on SSH with your computer's public key.
3. Boot the Pi and give it a few minutes. Give it the same IP address as before (a DHCP reservation helps): the servers' firewalls allow only that address.
4. Verify the new Pi's SSH host key fingerprint at the console before trusting it. If the address was reused, remove the old entry with `ssh-keygen -R pi.example` on your computer. Replace `pi.example` and `you` throughout with your own host and user.
5. From a trusted checkout containing the recovery tools, run the following on your computer. Keep the same control flags you used before. Omit `--wifi` or `--power` if unused. The installer seeds the example and may prompt for a temporary PIN. A restore replaces that PIN.

   ```bash
   ./deploy.sh pi you@pi.example --console --wifi --power
   ```

## Restore a verified backup

Use the NAS admin account to download a known-good, completed `.age` file. Copy the encrypted file to the Pi as `~/snapshot.age`. Bring the matching private age identity on removable media. The following commands run **on the Pi**. Substitute the actual mount path. The identity must contain a single native age key. The temporary root-only copy goes in `/run`, which is cleared on reboot.

```bash
sudo apt-get update
sudo apt-get install -y age
sudo install -m 0600 /media/recovery/dashboard.agekey /run/dashboard.agekey
sudo /opt/homelab-dashboard/restore.sh --check -i /run/dashboard.agekey ~/snapshot.age
```

Only after the check succeeds, explicitly replace the newly installed settings. On an existing Pi, pause its backup timer first and check the timestamp of the selected snapshot. Avoid concurrent installs or manual edits.

```bash
sudo /opt/homelab-dashboard/restore.sh --replace -i /run/dashboard.agekey ~/snapshot.age
sudo rm -f /run/dashboard.agekey
```

Remove the temporary key even if a command fails, then unmount and disconnect the recovery media. The default restore refuses to overwrite either file. With `--replace`, the script stops the service, saves existing files in a private directory under `/var/backups/homelab-dashboard/`, replaces the files and starts the service. A snapshot without screen edits **removes** any existing `servers.json`. A failed write, restart or health check triggers a rollback attempt.

If interrupted or rollback fails, rerun the restore from a known-good snapshot. Keep the printed safety directory until verified. It contains sensitive plaintext on the Pi. Remove only that specific directory once it is no longer needed.

## If you have no backup

On the Pi, edit `sudo nano /opt/homelab-dashboard/config.json` and reconstruct the hosts, thresholds, PIN and schedule from your own records. Restart with `sudo systemctl restart homelab-dashboard`. Add, pause or reorder any remaining servers under **Settings → Servers**. Changes made only on the failed card cannot be recovered by the installer.

## Finish either rebuild

Run `sudo reboot` on the Pi so the kiosk picks up any restored port. Check the screen, server order, paused hosts, PIN, and sleep schedule. Recreate the [backup setup](backups.md) with the original public recipient and a new upload key. Revoke the old Pi upload key on the NAS. Verify a fresh snapshot and re-enable the timer.

## Fan control

If you have a fan with a control wire on GPIO14, it can run flat out on a new card: the serial console uses the same pin and holds it high. A two-wire fan on 5V and ground can't be controlled by software.

To switch the fan on only from 60 °C, run this on the Pi. It turns off the serial console, sets up the fan and reboots:

```bash
sudo raspi-config nonint do_serial_cons 1 && sudo raspi-config nonint do_serial_hw 1 && sudo raspi-config nonint do_fan 0 14 60 && sudo reboot
```

To change the temperature later from the screen (Settings > Dashboard > Fan), add `--fan` to the install command once.

Leave the serial console on if you use it, and put the fan's control wire on another pin instead.

## Check it

- `/opt/homelab-dashboard/diagnose.sh` on the Pi checks each piece and prints the fix.
- **Reboot says it is not allowed:** the dashboard was installed without `--power`. Deploy again with it.
- **Panel stays lit while asleep:** some DSI panels keep the backlight on at zero brightness. Set `screen.method` to `wlr-randr`.
- **Screen after a long sleep:** check the morning after that it came back on. If not, look at `~/.cache/homelab-screen.log`.

For the settings themselves, see the [README](../README.md).
