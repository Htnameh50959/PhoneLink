# Notify Bridge

Your Android phone's notifications on your Linux PC, over Bluetooth. No internet, Wi-Fi or account needed.

- **`android/`**: the **Notify Bridge** phone app. It reads your notifications and sends them to the PC.
- **`desktop/`**: the **Phone Notify** receiver for the PC. It shows each notification as a desktop pop-up, and has a small window showing the connection and recent notifications.
- **`NotifyBridge.apk`**: the ready-built phone app.

## What you need

- An Android phone (Android 8 or newer) and a Linux PC with Bluetooth.
- On the PC: BlueZ, Python 3 with `dbus` and GObject, and `notify-send`. On Ubuntu:

  ```sh
  sudo apt install bluez python3-dbus python3-gi libnotify-bin
  ```

  The Phone Notify window also needs GTK 4 and libadwaita (`gir1.2-gtk-4.0 gir1.2-adw-1`), already installed on Ubuntu 24.04 and newer.

## Install

### 1. Pair the phone and the PC

In Bluetooth settings on both, pair them once. Skip this if they're already paired.

### 2. Install the receiver on the PC

```sh
git clone https://github.com/GITHUB_USER/notify-bridge.git
cd notify-bridge
desktop/install.sh
```

This adds **Phone Notify** to your app menu and runs the receiver in the background, starting at every login. No `sudo` needed.

### 3. Install the app on the phone

Copy `NotifyBridge.apk` to the phone and open it, or with USB debugging on:

```sh
adb install -r NotifyBridge.apk
```

### 4. Set up the app

Open **Notify Bridge** and go through the steps:

1. Allow notification access. If Android calls it a "restricted setting", go to **Settings → Apps → Notify Bridge → ⋮ → Allow restricted settings**, then try again.
2. Allow Bluetooth.
3. Choose your computer from the list of paired devices.
4. Allow **Fast transfers** (Nearby devices), for sending files over Wi-Fi Direct.
5. Tap **Send test message**. A pop-up should appear on the PC.

### 5. Fast transfers: set up Wi-Fi Direct on the PC (once)

Files travel over Wi-Fi Direct: the phone and the PC link directly, with no router and no shared network, at Wi-Fi speed (typically 50–200 Mbit/s, against 1–2 Mbit/s for Bluetooth). Your PC stays on its normal Wi-Fi and the phone keeps its own Wi-Fi and data.

Starting Wi-Fi Direct needs admin rights, so a small helper is installed once:

```sh
sudo desktop/install-wifi-direct.sh
```

It only switches Wi-Fi Direct on while files are moving, and closes it after two idle minutes.

## Sending files and the clipboard

| From | How |
|---|---|
| Phone → PC | Share any files or photos to **Notify Bridge** ("Send to computer"). They arrive in `~/Downloads/Phone`. |
| PC → phone | **Send files** in the Phone Notify window, right-click → **Scripts → Send to phone** in Files, or `desktop/phone_send.py FILE...`. They arrive in **Download/Notify Bridge** on the phone. |
| Clipboard | Copy on one, paste on the other. Phone → PC needs the Island app (it sees copies; Android hides the clipboard from background apps) and the Custom Island extension on the PC. Share text to Notify Bridge to send it to the PC's clipboard by hand. Switch it off in the phone app. |

Like LocalSend, every file travels on a connection of its own, three at a time, so several files share the link's full speed and notifications never wait behind a big file.

## How it works

1. The PC receiver registers a Bluetooth service (RFCOMM) with BlueZ, so the phone can find it by its ID.
2. The phone app listens for notifications and sends each one to the PC over that connection.
3. The PC shows it with `notify-send`, so it looks like any other desktop notification. With [Custom Island](https://github.com/GITHUB_USER/custom-island) it pops out of the island.
4. If the PC is off or out of range, the phone keeps up to 200 notifications and retries every 30 seconds.
5. The phone keeps the Bluetooth link open (reconnecting with a growing pause while the PC is away) so the PC can reach it too.
6. For files, the PC starts a private Wi-Fi Direct group through the helper (`desktop/p2p_helper.py`, run as root by `notifybridge-p2p.service`) and sends its name, password and a one-time token to the phone over Bluetooth. The phone joins without a prompt (Android 10+) and connects to `192.168.49.1`. The PC closes the group after two idle minutes.

Every notification is also saved on the PC in `~/.local/share/phone-notify/notifications.jsonl`.

## Options

- Ongoing notifications (music, downloads) are skipped by default. A switch in the app turns them on.
- Run the receiver by hand, without the background service:

  ```sh
  python3 desktop/phone_notify_receiver.py
  ```

  `--no-popup` only prints and logs notifications. `--channel N` listens on a different Bluetooth channel (default 22).

## If it isn't working

**The test message doesn't arrive.**
- Check the receiver is running: `systemctl --user status phone-notify.service`. Start it with `systemctl --user start phone-notify.service`, or open **Phone Notify** and turn it on.
- Check that Bluetooth is on on both and that they're paired.
- In the app, choose the PC again from the list of paired devices.

**"Phone Notify" isn't in the app menu.** The receiver isn't installed. Run `desktop/install.sh` from the cloned folder.

**See what the receiver is doing:**

```sh
journalctl --user -u phone-notify.service -f
```

**It stops after a while (vivo, Xiaomi, Oppo, Samsung…).** The phone is closing the app to save battery. Go to **Settings → Battery → Notify Bridge** and allow background activity, with no restrictions.

**Notifications from one app are missing.** Ongoing ones (music, downloads, navigation) are skipped unless you turn them on in the app.

## Uninstall

On the PC:

```sh
desktop/uninstall.sh
```

Your saved notifications in `~/.local/share/phone-notify` are kept; delete that folder to remove them. On the phone, uninstall **Notify Bridge** like any app.

To remove the Wi-Fi Direct helper:

```sh
sudo systemctl disable --now notifybridge-p2p.service
sudo rm -r /etc/systemd/system/notifybridge-p2p.service /usr/local/lib/notifybridge
```

## Privacy

Notifications, files and the clipboard go straight between your phone and your PC, over Bluetooth or a private Wi-Fi Direct link. Nothing goes over the internet, and nothing is sent anywhere else. The Wi-Fi Direct link uses WPA2 with a fresh password each time, and the PC only accepts connections carrying the one-time token it sent over Bluetooth.

## Rebuild the phone app

Needs the Android SDK and JDK 17 or newer.

```sh
cd android
./gradlew assembleDebug
```

## License

GPL-2.0-or-later. See [LICENSE](LICENSE).
