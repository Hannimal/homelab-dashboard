# Rebuild the Pi after a dead SD card

The servers keep their agents, so only the Pi needs setting up again. What lived only on the card is `/opt/homelab-dashboard/config.json` (servers, thresholds, PIN, sleep schedule) and the servers added on the screen. Keep a private note of those.

Below, `you` is your user on the Pi and `192.168.1.50` is the Pi's address.

## Steps

1. In Raspberry Pi Imager choose your Pi model, then **Raspberry Pi OS Lite (64-bit)**. Writing erases the card.
2. In customisation set the hostname, your user, Wi-Fi if needed, and turn on SSH with your computer's public key.
3. Boot the Pi and give it a few minutes. Give it the same IP address as before (a DHCP reservation helps): the servers' firewalls allow only that address.
4. On your computer, forget the old card's SSH host key:

   ```bash
   ssh-keygen -R 192.168.1.50
   ```

5. Copy `pi/config.example.json` to `pi/config.json` and fill in your servers and screen settings.
6. From the repo folder, install. Leave out `--wifi` or `--power` if you don't use them. It asks you to choose a PIN:

   ```bash
   ./deploy.sh pi you@192.168.1.50 --console --wifi --power
   ```

7. Delete both config copies. Running the installer again while they exist would overwrite the PIN and live settings:

   ```bash
   rm pi/config.json && ssh you@192.168.1.50 'rm ~/homelab-dashboard/config.json'
   ```

8. Reboot:

   ```bash
   ssh -t you@192.168.1.50 sudo reboot
   ```

9. On the screen, add any remaining servers under **Settings → Servers**.

## Check it

- `/opt/homelab-dashboard/diagnose.sh` on the Pi checks each piece and prints the fix.
- **Reboot says it is not allowed:** the dashboard was installed without `--power`. Deploy again with it.
- **Panel stays lit while asleep:** some DSI panels keep the backlight on at zero brightness. Set `screen.method` to `wlr-randr`.
- **Screen after a long sleep:** check the morning after that it came back on. If not, look at `~/.cache/homelab-screen.log`.

For the settings themselves, see the [README](../README.md).
