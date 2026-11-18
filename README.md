# PhoneLink

Your Android phone's notifications on your Linux PC, over Bluetooth. No internet, Wi-Fi or account needed.

- **`android/`**: the **PhoneLink** phone app. It reads your notifications and sends them to the PC.
- **`desktop/`**: the **PhoneLink** receiver for the PC. It shows each notification as a desktop pop-up, and has a small window showing the connection and recent notifications.
- **`NotifyBridge.apk`**: the ready-built phone app.

## What you need

- An Android phone (Android 8 or newer) and a Linux PC with Bluetooth.
- On the PC: BlueZ, Python 3 with `dbus` and GObject, and `notify-send`. On Ubuntu:

  ```sh
  sudo apt install bluez python3-dbus python3-gi gir1.2-gtk-3.0 gir1.2-ayatanaappindicator3-0.1 libnotify-bin
  ```

  The PhoneLink window also needs GTK 4 and libadwaita (`gir1.2-gtk-4.0 gir1.2-adw-1`), already installed on Ubuntu 24.04 and newer.

## Install

### 1. Pair the phone and the PC

In Bluetooth settings on both, pair them once. Skip this if they're already paired.

### 2. Install the receiver on the PC

```sh
git clone https://github.com/Htnameh50959/PhoneLink.git
cd notify-bridge
desktop/install.sh
```

This adds **PhoneLink** to your app menu and runs the receiver in the background, starting at every login. No `sudo` needed.

### 3. Install the app on the phone

Copy `NotifyBridge.apk` to the phone and open it, or with USB debugging on:

```sh
adb install -r NotifyBridge.apk
```

### 4. Set up the app

Open **PhoneLink** and go through the steps:

1. Allow notification access. If Android calls it a "restricted setting", go to **Settings → Apps → PhoneLink → ⋮ → Allow restricted settings**, then try again.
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
| Phone → PC | Share any files or photos to **PhoneLink** ("Send to computer"). They arrive in `~/Downloads/Phone`. |
| PC → phone | **Send files** in the PhoneLink window, right-click → **Scripts → Send to phone** in Files, or `desktop/phone_send.py FILE...`. They arrive in **Download/PhoneLink** on the phone. |
| Clipboard | Copy on one, paste on the other. Phone → PC needs the Island app (it sees copies; Android hides the clipboard from background apps) and the Custom Island extension on the PC. Share text to PhoneLink to send it to the PC's clipboard by hand. Switch it off in the phone app. |

Like LocalSend, every file travels on a connection of its own, three at a time, so several files share the link's full speed and notifications never wait behind a big file.

## Calls on the computer

When the phone rings, the computer shows who's calling with **Answer** and **Decline**, and pauses any music or video playing on it; once you answer, the notification turns into **Hang up**, and playback resumes when the call is over. It works for phone calls and for calling apps like WhatsApp. The conversation itself stays on the phone. Turn it off with **Calls on computer** in the app; allow it to answer and end calls when asked, so the buttons work even when the dialer's notification has none.

## Notification actions and rules

When the phone and computer are connected, desktop notifications can open the original notification on the phone, dismiss it on both devices, and show canned replies or a reply box when the messaging app supports Android's inline-reply action. If a notification contains a web link, the desktop notification can open it in the computer's browser.

In the PhoneLink desktop window, **Notification rules** lets you:

- Allow only selected Android app package names (leave empty to allow all).
- Suppress notifications containing comma-separated keywords.
- Set quiet-hour start and end times in `HH:MM` using the computer's local clock; ranges that cross midnight work.
- Mute desktop notifications for one hour.
- Edit the comma-separated canned replies shown on actionable notifications.
- Optionally lock the computer five seconds after its Bluetooth link to the phone drops. This is off by default because a temporary radio interruption can also trigger it.

Settings are stored in `~/.config/phone-notify/settings.json`. Verification codes labelled as an OTP, 2FA, or verification/authentication code are copied to the computer clipboard for 60 seconds. PhoneLink clears the clipboard only if the code is still there, and redacts the detected code in its notification history. Automatic expiry requires `wl-copy` and `wl-paste` on Wayland or `xclip` on X11; if neither is available, PhoneLink logs that the code could not be copied safely.

The desktop's notification history can be searched and filtered by Android app. The **Phone** section also shows battery, charging, and signal status, can ring the phone, controls the active phone media session, and opens an `http`/`https` link on the phone. Active file transfers can be cancelled from the desktop or the phone's Transfers screen.

PhoneLink can keep multiple phones connected; choose a phone in the desktop window before sending files or device commands. Image clipboard sync supports PNG, JPEG, and WebP images up to 1 MB and can be switched off under **Device safety**. Interrupted file uploads resume from the received byte offset while both apps remain running and the active transfer session is still valid. A tray menu is available when the Ayatana AppIndicator extension is installed in the desktop environment.

## Controlling the computer from the phone

Open **PhoneLink → Remote control**. Like KDE Connect and Chrome Remote Desktop, with nothing extra to install on the PC:

| Tab | What it does |
|---|---|
| **Touchpad** | Move with one finger, tap to click, two-finger tap for right-click, two fingers to scroll, long-press (or tap then hold) to drag. **⌨ Keyboard** types on the PC; the key row has Esc, Tab, arrows, Ctrl/Alt/Shift/Super (tap once to hold for the next key, e.g. Ctrl then C) and more. |
| **Screen** | The PC's screen, live (over your Wi-Fi, or Wi-Fi Direct when there isn't one). Tap to click there, two-finger tap to right-click, long-press to drag, two fingers to scroll, pinch to zoom. **Fast / Balanced / Sharp** trades detail for delay; the overlay shows frames per second, bandwidth and how far behind the picture is. **⛶** goes full screen. |
| **Media** | Play/pause, next, previous and ±10 s for whatever is playing (browser, Spotify, VLC…), volume and mute, screen brightness. |
| **Slides** | A presentation clicker: Next, Previous, Start (F5), From here (Shift+F5), Black, End. The phone's volume buttons change slides too. |
| **Power** | Screen off / on in one button (only the display; music keeps playing, and the next touch or key from the phone also wakes it), lock, sleep, restart, shut down, sign out, and your own commands. |

**Your own commands** live in `~/.config/phone-notify/commands.json` (made with two examples the first time):

```json
[
  {"name": "Open home folder", "command": "xdg-open ~"},
  {"name": "Mute microphone", "command": "wpctl set-mute @DEFAULT_AUDIO_SOURCE@ toggle"}
]
```

Only commands written in that file can run. While the phone is in control, GNOME shows its screen-sharing indicator in the top bar; it closes three minutes after the last touch. Control uses GNOME's own remote-desktop interface (Mutter), so it needs GNOME on Wayland or X11. The screen view shows the main monitor.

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
- Check the receiver is running: `systemctl --user status phone-notify.service`. Start it with `systemctl --user start phone-notify.service`, or open **PhoneLink** and turn it on.
- Check that Bluetooth is on on both and that they're paired.
- In the app, choose the PC again from the list of paired devices.

**"PhoneLink" isn't in the app menu.** The receiver isn't installed. Run `desktop/install.sh` from the cloned folder.

**See what the receiver is doing:**

```sh
journalctl --user -u phone-notify.service -f
```

**It stops after a while (vivo, Xiaomi, Oppo, Samsung…).** The phone is closing the app to save battery. Go to **Settings → Battery → PhoneLink** and allow background activity, with no restrictions.

**Notifications from one app are missing.** Ongoing ones (music, downloads, navigation) are skipped unless you turn them on in the app.

## Uninstall

On the PC:

```sh
desktop/uninstall.sh
```

Your saved notifications in `~/.local/share/phone-notify` are kept; delete that folder to remove them. On the phone, uninstall **PhoneLink** like any app.

To remove the Wi-Fi Direct helper:

```sh
sudo systemctl disable --now notifybridge-p2p.service
sudo rm -r /etc/systemd/system/notifybridge-p2p.service /usr/local/lib/notifybridge
```

## Privacy

Notifications, files, the clipboard and remote control go straight between your phone and your PC, over Bluetooth or a private Wi-Fi Direct link. Nothing goes over the internet, and nothing is sent anywhere else. Pointer, keys and commands only come over the paired Bluetooth link. The screen is only sent to a request carrying a one-time token the phone sent over that link first. The Wi-Fi Direct link uses WPA2 with a fresh password each time, and the PC only accepts connections carrying the one-time token it sent over Bluetooth.

## Rebuild the phone app

Needs the Android SDK and JDK 17 or newer.

```sh
cd android
./gradlew assembleDebug
```

## License

GPL-2.0-or-later. See [LICENSE](LICENSE).
