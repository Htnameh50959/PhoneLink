# Phone Notify over Bluetooth

Shows your Android phone's notifications on this Linux PC over Bluetooth. No internet or Wi-Fi needed.

- `android/` — **Notify Bridge** phone app. It reads notifications and sends them to the PC.
- `desktop/phone_notify_receiver.py` — runs on the PC and shows each one as a desktop pop-up.
- `NotifyBridge.apk` — ready-built app to install.

## Setup

Run the commands below from inside this folder (after `git clone`, `cd` into it).

1. **Pair** the phone and PC in Bluetooth settings (skip this if they're already paired).
2. **Start the receiver on the PC:**
   ```
   python3 desktop/phone_notify_receiver.py
   ```
3. **Install the app** on the phone. Either copy `NotifyBridge.apk` to the phone and open it, or use USB debugging:
   `adb install NotifyBridge.apk`
4. Open **Notify Bridge** and go through the steps:
   1. Allow notification access. If Android calls it a "restricted setting", go to App info → ⋮ → *Allow restricted settings*, then try again.
   2. Allow Bluetooth.
   3. Choose your computer from the list of paired devices.
   4. Tap **Send test message**. A pop-up should appear on the PC.

Every notification is also saved to `~/.local/share/phone-notify/notifications.jsonl`.

## Tips
- vivo/Funtouch: set Settings → Battery → Notify Bridge to *Allow background activity* (no restrictions). Otherwise the phone may stop the app.
- `--no-popup` prints and logs notifications without showing pop-ups.
- Ongoing notifications (music, downloads) are skipped by default. A switch in the app turns them on.
- If the PC is off or the receiver isn't running, the phone holds up to 200 notifications and retries every 30 seconds.

## Rebuild the app
```
cd android && ./gradlew assembleDebug
```

## Install as an app on the PC (recommended)

```
desktop/install.sh
```
This adds **Phone Notify** to your app menu and runs the receiver in the background, starting it at every login. You don't need sudo or a terminal afterwards. Open Phone Notify to see the connection status and recent notifications, or to turn the receiver on and off.
To remove it, run `desktop/uninstall.sh`.

## Works with Custom Island

If you use the [Custom Island](../CustomIsland) GNOME extension, phone notifications appear in the island like any other notification.

## License

GPL-2.0-or-later. See [LICENSE](LICENSE).
