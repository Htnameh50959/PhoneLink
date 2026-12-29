"""
The setup guide shown in both apps: laptop Settings › Setup guide, and the
phone's Setup guide screen (android/app/src/main/assets/setup_guide.json, a copy
of SECTIONS; tests/test_setup_guide.py keeps the two the same).

Each section: (title, GNOME icon name, [steps], [(button label, action)]).
Actions starting "phone:" are buttons in the phone app, "pc:" in the laptop app;
each app shows only its own (GuideActivity.run / SettingsPage._guide_action).
"""
import json

SECTIONS = [
    ("Getting started", "phone-symbolic", [
        "Easiest: in the PhoneLink folder run ./setup.sh. It does every step below for the computer and "
        "the phone (over USB), asking before each.",
        "Pair the phone and this computer once in Bluetooth settings on both.",
        "On the computer, run desktop/install.sh from the PhoneLink folder. It adds PhoneLink to the "
        "app menu and starts the receiver at every login (no sudo).",
        "Install the PhoneLink app on the phone and open it.",
        "Allow notification access. If Android calls it a \"restricted setting\": Settings › Apps › "
        "PhoneLink › ⋮ › Allow restricted settings, then try again.",
        "Allow Bluetooth and Nearby devices, then choose this computer from the paired devices.",
        "Tap Send test: a pop-up appears on the computer.",
        "vivo, Xiaomi, Oppo, Samsung: Settings › Battery › PhoneLink › allow background activity, "
        "so Android doesn't close it.",
    ], [("Notification access", "phone:notification_access"), ("Allow Bluetooth", "phone:bluetooth"),
      ("Choose computer", "phone:choose_computer"), ("Send test", "phone:send_test"),
      ("Battery: no limits", "phone:app_settings"), ("Pair a phone", "pc:pair")]),
    ("Notifications and calls", "preferences-system-notifications-symbolic", [
        "Phone notifications appear on the computer. Open, Dismiss and Reply act on the phone.",
        "When the phone rings, the computer shows the caller with Answer and Decline, and pauses "
        "music. The call itself stays on the phone.",
        "Choose which apps and keywords pass, and set quiet hours, on the computer's Notifications page.",
        "Ongoing notifications (music, downloads) and verification codes are off until you turn "
        "them on in the phone app's Features.",
    ], [("Notification rules", "pc:page:notifications"), ("Calls", "pc:page:calls")]),
    ("Clipboard", "edit-paste-symbolic", [
        "Copy on one device and paste on the other. Turn it on or off in the phone app's Features.",
        "Phone → computer by itself (Android 10+ hides copies from apps in the background) needs "
        "a one-time setup over USB with the phone connected (USB debugging on):",
        "adb shell pm grant com.notifybridge android.permission.READ_LOGS",
        "adb shell appops set com.notifybridge SYSTEM_ALERT_WINDOW allow",
        "adb shell pm grant com.notifybridge android.permission.WRITE_SECURE_SETTINGS",
        "Then open PhoneLink once. On Android 13+ answer Allow when it asks for log access.",
        "Copied on the phone while the computer is locked: it's on the computer's clipboard when you unlock.",
        "Images (PNG, JPEG, WebP up to 1 MB) sync too.",
    ], [("Allow without a tap", "phone:overlay"),
      ("Grant over USB (phone plugged in)", "pc:adb_clipboard"), ("Clipboard history", "pc:page:clipboard")]),
    ("Files and photos", "folder-download-symbolic", [
        "Phone → computer: share any file or photo to PhoneLink. It lands in ~/Downloads/Phone.",
        "Computer → phone: Send files on the computer, or right-click › Scripts › Send to phone in "
        "Files. It lands in Download/PhoneLink on the phone.",
        "Fast transfers use Wi-Fi Direct. Install its helper once: sudo desktop/install-wifi-direct.sh",
        "Both sides can pause, resume or cancel a transfer. Transfers shows live progress and history.",
        "Computer files on the phone browses this computer's folders.",
    ], [("Transfers", "phone:transfers"), ("Computer access", "phone:access"),
      ("Install Wi-Fi Direct helper", "pc:wifi_direct"), ("Open received files", "pc:received")]),
    ("Control the computer from the phone", "input-mouse-symbolic", [
        "Phone app › Remote control.",
        "Touchpad: one finger moves, tap clicks, two-finger tap right-clicks, two fingers scroll, pinch zooms. "
        "With Laptop Gestures on this computer, its edge, corner and 3–5 finger gestures work there too. "
        "Keyboard types on the computer.",
        "Screen: the computer's screen, live, with touch control (same Wi-Fi or Wi-Fi Direct).",
        "Media: play/pause, skip, volume, brightness. Slides: a presentation clicker.",
        "Power: screen off, lock / unlock, sleep, restart, shut down, sign out, and your own commands "
        "from ~/.config/phone-notify/commands.json.",
        "The phone's screen stays on only on the Screen and Slides tabs. Elsewhere it locks as usual.",
        "Choose what the phone may do on the computer's Remote PC page.",
    ], [("Open Remote control", "phone:remote"), ("Remote PC permissions", "pc:page:remote")]),
    ("Phone screen on the computer", "video-display-symbolic", [
        "Show this screen on computer (phone) or Mirror (computer). Android asks once to allow screen sharing.",
        "Control the phone from the computer needs PhoneLink in Settings › Accessibility. With the "
        "WRITE_SECURE_SETTINGS grant (see Clipboard), PhoneLink turns Accessibility on only while "
        "you control it, so payment apps don't flag PhoneLink as a risky app.",
    ], [("Accessibility settings", "phone:accessibility"), ("Mirror", "pc:page:mirror")]),
    ("Lock and unlock", "system-lock-screen-symbolic", [
        "Phone app home: Lock laptop locks the computer. While it's locked, the button says "
        "Unlock laptop: confirm with your fingerprint or PIN and it unlocks.",
        "Also in Remote control › Power, the Quick Settings tile \"Unlock laptop\", and the "
        "notification that appears when the computer locks.",
        "Computer Settings › Lock & unlock: allow unlocking from the phone, lock when the phone "
        "disconnects, keep the computer awake while the phone is connected (uses more battery).",
        "Unlocking from the phone needs a screen lock (PIN, pattern or fingerprint) on the phone.",
    ], [("Add Unlock tile", "phone:add_tile"), ("Lock & unlock settings", "pc:lock_settings")]),
    ("Unlock at the login screen", "dialog-password-symbolic", [
        "After a reboot or sign-out, log in from the phone. One-time setup in a terminal on the computer:",
        "sudo bash desktop/login/install.sh",
        "sudo phonelink-login enroll   — then within 2 minutes, on the phone: Unlock laptop › Set up",
        "sudo bash desktop/login/install.sh --pam   — turns it on at the login screen",
        "Each time: tap Unlock laptop on the phone, confirm, then click your name on the computer "
        "within a minute.",
        "Saved passwords (Wi-Fi, browser) may ask for your password once after a phone login.",
        "If the login screen ever misbehaves: Ctrl+Alt+F3, log in with your password, and run "
        "sudo bash desktop/login/uninstall.sh",
    ], [("Set up on this phone", "phone:login_unlock"), ("1. Install", "pc:login_install"),
      ("2. Register the phone", "pc:login_enroll"), ("3. Turn on at login", "pc:login_pam")]),
    ("Reach the computer from anywhere", "network-wireless-symbolic", [
        "PhoneLink stays connected over the internet when the phone is out of Bluetooth range, even "
        "with the app closed. Phone notifications and Wi-Fi Direct wait until it's nearby again.",
        "One-time setup in a terminal on the computer: npx wrangler login (a free Cloudflare account, "
        "no domain needed), then ./setup.sh remote",
        "Open PhoneLink on the phone once near the computer: it gets its key over Bluetooth.",
        "The computer must be on, awake and online. Settings › Internet access can keep it awake "
        "while plugged in.",
        "Everything is encrypted between the phone and the computer. Cloudflare can't read it.",
        "Lost the phone? Turn Internet access off, or forget the phone on the computer's Devices page.",
    ], [("Open Remote control", "phone:remote"), ("Internet access settings", "pc:internet_settings")]),
    ("Linux and Windows on the same computer", "computer-symbolic", [
        "Both use the same Bluetooth ID, so the phone keeps only the newest pairing, and pairing in one "
        "breaks the other. PhoneLink can take over the pairing Windows made, by itself.",
        "In Linux: pair the phone in Bluetooth settings, then click Set up below. It asks for your password once.",
        "In Windows: on the phone, unpair this computer in Bluetooth settings and pair again. Then choose "
        "Restart, not Shut down.",
        "Start Linux. The phone connects in both from now on.",
        "Scan PhoneLink's QR code once in Linux and once in Windows.",
        "Windows encrypted with BitLocker? Open its drive in Files first, then click Set up.",
    ], [("Set up", "pc:dualboot")]),
    ("If something isn't working", "help-browser-symbolic", [
        "Check the receiver: systemctl --user status phone-notify.service (or turn it on in the "
        "computer's Notifications page).",
        "Bluetooth on and paired on both? In the phone app, choose the computer again.",
        "Nothing arrives while the phone app is closed? On its main screen, allow “Work with the app closed”. On vivo, Xiaomi, Oppo and similar phones also allow Autostart and background activity for PhoneLink in the phone's settings.",
        "Error log below shows what went wrong on this device. Copy it when you ask for help: your "
        "notifications' text is never in it.",
        "Watch the receiver: journalctl --user -u phone-notify.service -f",
        "Settings › Run connection diagnostics checks Bluetooth, the receiver and Wi-Fi Direct.",
    ], [("Error log", "phone:error_log"), ("App settings", "phone:app_settings"),
      ("Error log", "pc:error_log"), ("Run diagnostics", "pc:diagnostics"),
      ("Receiver log", "pc:log")]),
]


def as_json():
    """The phone app's copy (assets/setup_guide.json)."""
    return json.dumps([{"title": t, "steps": steps,
                        "actions": [{"label": label, "action": action[len("phone:"):]}
                                    for label, action in actions if action.startswith("phone:")]}
                       for t, _icon, steps, actions in SECTIONS],
                      indent=2, ensure_ascii=False) + "\n"


if __name__ == "__main__":
    print(as_json(), end="")
