"""
The setup guide shown in both apps: laptop Settings › Setup guide, and the
phone's Setup guide screen (android/app/src/main/assets/setup_guide.json, made
from the lists here; tests/test_setup_guide.py keeps the two the same). The phone
shows the guide for the system its computer runs: "linux", "gleamos" or "windows".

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
        "SMS chats: the Messages page reads and answers them. It needs NotifyBridge-messages.apk from the releases page, "
        "installed over the normal phone app, and Computer access › Messages.",
        "When the phone rings, the computer shows the caller with Answer and Decline, and pauses "
        "music. The call itself stays on the phone.",
        "Choose which apps and keywords pass, and set quiet hours, on the computer's Notifications page.",
        "Ongoing notifications (music, downloads) are off until you turn them on in the phone app's Settings.",
        "A one-time code goes to the computer's clipboard and leaves it after a minute. Android 15 and "
        "newer hide codes from apps until you allow it over USB (see Clipboard).",
    ], [("Notification rules", "pc:page:notifications"), ("Calls", "pc:page:calls")]),
    ("Clipboard", "edit-paste-symbolic", [
        "Copy on one device and paste on the other. Turn it on or off in the phone app's Settings.",
        "The text in a picture: share the picture to Text from picture.",
        "Phone → computer by itself (Android 10+ hides copies from apps in the background) needs "
        "a one-time setup over USB with the phone connected (USB debugging on):",
        "adb shell pm grant com.notifybridge android.permission.READ_LOGS",
        "adb shell appops set com.notifybridge SYSTEM_ALERT_WINDOW allow",
        "adb shell pm grant com.notifybridge android.permission.WRITE_SECURE_SETTINGS",
        "Android 15 and newer, for one-time codes: adb shell cmd appops set com.notifybridge RECEIVE_SENSITIVE_NOTIFICATIONS allow",
        "Then open PhoneLink once. On Android 13+ answer Allow when it asks for log access.",
        "Copied on the phone while the computer is locked: it's on the computer's clipboard when you unlock.",
        "Pictures sync too, up to 1 MB; the phone makes larger ones smaller first.",
        "Continue on phone (Super+Alt+C) opens the copied link, picture or file there. On the phone: "
        "Share, or select text, then Continue on computer.",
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
        "Speak (over the keys): what you say is typed on the computer.",
        "Media › Listen here: the computer's sound on the phone or its headphones, on the same Wi-Fi.",
        "Wake from sleep: turn it on once in the computer's Remote PC page. The button is on the phone's home page "
        "while the computer isn't connected.",
        "Power: screen off, lock, sleep, restart, shut down, sign out, and your own commands "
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
    ("Lock", "system-lock-screen-symbolic", [
        "Phone app home: Lock laptop locks the computer. Also in Remote control › Power.",
        "PhoneLink doesn't unlock it: use the computer's own password, fingerprint or face.",
        "Computer Settings › Lock: lock when the phone disconnects, keep the computer awake while "
        "the phone is connected (uses more battery).",
    ], [("Lock settings", "pc:lock_settings")]),
    ("Without Bluetooth", "network-wireless-signal-good-symbolic", [
        "When Bluetooth isn't connected, the phone goes straight to the same Wi-Fi, and else to the internet "
        "if you set that up (below).",
        "Connect once over Bluetooth first: that is how the phone gets its key. Nothing else to set up for Wi-Fi.",
        "Everything on the Wi-Fi link is encrypted. A guest Wi-Fi often keeps devices apart: use another one, "
        "or the phone's hotspot.",
    ], []),
    ("Reach the computer from anywhere", "network-wireless-symbolic", [
        "PhoneLink stays connected over the internet when the phone is out of Bluetooth range, even "
        "with the app closed. Phone notifications and Wi-Fi Direct wait until it's nearby again.",
        "One-time setup in a terminal on the computer: ./setup.sh remote. Cloudflare's page "
        "opens in the browser: log in (a free account, no domain needed) and press Allow",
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
        "Restart in the other system from the phone: Remote control › Power. Set it up once in each: in Linux with "
        "Set up here, in Windows on PhoneLink's Remote PC page.",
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


# What is different on GleamOS: whole sections, by title.
GLEAMOS = {
    "Control the computer from the phone": [
        "Phone app › Remote control. Touchpad, Keyboard, Screen, Media, Slides, Power and Terminal all work on GleamOS.",
        "Screen, the first time: GleamOS asks on the computer whether PhoneLink may see the screen. Click Share "
        "there once; it is remembered.",
        "⌘ Cmd and Option on the phone are GleamOS's own keys: Cmd+C copies, Cmd+Tab switches windows, Cmd+Q quits.",
        "The Shortcuts row has GleamOS's own: Overview, snap left and right, full screen, screenshot, clipboard history.",
        "PhoneLink's icon is in the top bar: click it for the quick panel (battery, find phone, send files, media), right-click for its menu.",
        "Not on GleamOS: the phone as a second screen, and turning only the display off.",
        "Nothing moves? Log out and back in once after installing PhoneLink.",
        "Choose what the phone may do on the computer's Remote PC page.",
    ],
}

WINDOWS = [
    ("Getting started", [
        "On the computer, install PhoneLink-Setup.exe and open PhoneLink. It starts with Windows; click its icon next to the clock for the quick panel.",
        "On the computer choose Pair a phone: a QR code appears. On the phone: Choose computer › Add by QR code.",
        "Accept the Bluetooth pairing on both.",
        "Allow notification access. If Android calls it a \"restricted setting\": Settings › Apps › PhoneLink › ⋮ › "
        "Allow restricted settings, then try again.",
        "Tap Send test: a notification appears on the computer.",
        "vivo, Xiaomi, Oppo, Samsung: Settings › Battery › PhoneLink › allow background activity, so Android "
        "doesn't close it.",
    ], [("Notification access", "notification_access"), ("Allow Bluetooth", "bluetooth"),
        ("Choose computer", "choose_computer"), ("Send test", "send_test"),
        ("Battery: no limits", "app_settings")]),
    ("Notifications and calls", [
        "Phone notifications appear as Windows notifications (or in Custom Island). Open, Dismiss and Reply act on the phone.",
        "Nothing appears? Turn off Do not disturb in Windows, and check the Notifications page in PhoneLink.",
        "SMS chats: the Messages page reads and answers them. It needs NotifyBridge-messages.apk from the releases page, "
        "installed over the normal phone app, and Computer access › Messages.",
        "When the phone rings, the computer shows the caller with Answer and Decline. The call itself stays on the phone.",
        "Ongoing notifications (music, downloads) are off until you turn them on in the phone app's Settings.",
    ], []),
    ("Clipboard", [
        "Copy on one device and paste on the other. Win+V on the computer shows what came.",
        "The text in a picture: share the picture to Text from picture.",
        "Phone → computer by itself (Android 10+ hides copies from apps in the background) needs a one-time setup "
        "over USB, with USB debugging on:",
        "adb shell pm grant com.notifybridge android.permission.READ_LOGS",
        "adb shell appops set com.notifybridge SYSTEM_ALERT_WINDOW allow",
        "adb shell pm grant com.notifybridge android.permission.WRITE_SECURE_SETTINGS",
        "Then open PhoneLink once. On Android 13+ answer Allow when it asks for log access.",
    ], [("Allow without a tap", "overlay")]),
    ("Files and photos", [
        "Phone → computer: share any file or photo to PhoneLink. It lands in Downloads\\Phone.",
        "Computer → phone: Send files in PhoneLink. It lands in Download/PhoneLink on the phone.",
        "Files don't arrive? Allow PhoneLink through Windows Firewall: Computer page › Allow files from the phone.",
    ], [("Transfers", "transfers"), ("Computer access", "access")]),
    ("Control the computer from the phone", [
        "Phone app › Remote control. The Win key and the Shortcuts row are Windows' own: Task view, Show desktop, "
        "Explorer, snipping, emoji.",
        "Touchpad: one finger moves, tap clicks, two-finger tap right-clicks, two fingers scroll, pinch zooms.",
        "Screen: the computer's screen, live, with touch control.",
        "Speak (over the keys): what you say is typed on the computer.",
        "Media › Listen here: the computer's sound on the phone or its headphones, on the same Wi-Fi.",
        "Wake from sleep: turn it on once in PhoneLink's Remote PC page on the computer. The button is on the phone's "
        "home page while the computer isn't connected.",
        "Terminal is Windows' Command Prompt: dir, cd, ipconfig. Type powershell for PowerShell.",
        "Your own commands: %LOCALAPPDATA%\\PhoneLink\\commands.json.",
        "Windows doesn't let any app control its administrator questions and its lock screen: do those at the computer.",
    ], [("Open Remote control", "remote")]),
    ("Phone screen on the computer", [
        "Show this screen on computer (phone) or Mirror (computer). Android asks once to allow screen sharing.",
        "Control the phone from the computer needs PhoneLink in Settings › Accessibility.",
    ], [("Accessibility settings", "accessibility")]),
    ("Lock", [
        "Phone app home: Lock laptop locks the computer. Unlock it there with your PIN, face or fingerprint.",
    ], []),
]
# These read the same whatever the computer runs.
SHARED = ("Without Bluetooth", "Linux and Windows on the same computer")
WINDOWS_END = [
    ("Reach the computer from anywhere", [
        "In PhoneLink on the computer: Computer page › Internet access › Set up. It needs a free Cloudflare "
        "account and Node.js.",
        "Open PhoneLink on the phone once near the computer: it gets its key over Bluetooth.",
        "The computer must be on, awake and online. Everything is encrypted between the phone and the computer.",
    ], [("Open Remote control", "remote")]),
    ("If something isn't working", [
        "Is PhoneLink running? Look for its icon in the tray, next to the clock.",
        "Won't connect after pairing? On the phone and in Windows, remove each other in Bluetooth settings, then "
        "pair again and scan a new QR code.",
        "Allow PhoneLink on private networks in Windows Security › Firewall.",
        "Error log below shows what went wrong on this phone. The computer's is %LOCALAPPDATA%\\PhoneLink\\log.txt.",
    ], [("Error log", "error_log"), ("App settings", "app_settings")]),
]


def _phone_actions(actions):
    return [(label, action[len("phone:"):]) for label, action in actions if action.startswith("phone:")]


def for_phone(system):
    """[(title, steps, [(label, action)])] for a computer running "linux", "gleamos" or "windows"."""
    linux = [(title, steps, _phone_actions(actions)) for title, _icon, steps, actions in SECTIONS]
    if system == "windows":
        shared = {title: section for section in linux for title in section[:1]}
        return WINDOWS + [shared[title] for title in SHARED] + WINDOWS_END
    if system == "gleamos":
        return [(title, GLEAMOS.get(title, steps), actions) for title, steps, actions in linux]
    return linux


def as_json():
    """The phone app's copy (assets/setup_guide.json)."""
    return json.dumps({system: [{"title": title, "steps": steps,
                                 "actions": [{"label": label, "action": action} for label, action in actions]}
                                for title, steps, actions in for_phone(system)]
                       for system in ("linux", "gleamos", "windows")}, indent=1, ensure_ascii=False) + "\n"


if __name__ == "__main__":
    print(as_json(), end="")
