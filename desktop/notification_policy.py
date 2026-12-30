"""Local notification filtering and delivery preferences."""

import datetime
import copy
import json
import logging
import os
import re
import tempfile

SETTINGS_PATH = os.path.expanduser("~/.config/phone-notify/settings.json")
DEFAULTS = {
    "allowed_apps": [],
    "blocked_apps": [],
    "blocked_keywords": [],
    "quiet_start": "",
    "quiet_end": "",
    "mute_until": 0,
    "lock_on_disconnect": False,
    # Opt-in: keep GNOME from suspending an idle computer while a phone is connected,
    # so the phone stays connected (and can unlock it) when the screen locks. Off: the
    # computer sleeps as usual and the phone reconnects when it wakes.
    "stay_awake_with_phone": False,
    # Say it here when the phone's battery is low or full.
    "battery_alerts": True,
    # PhoneLink's icon in the top bar or tray, on desktops other than GNOME (top_bar.py).
    "top_bar_icon": True,
    # Opt-in: the phone may wake this computer from sleep over Wi-Fi or cable (wake.py).
    "wake_from_phone": False,
    # Opt-in: reach this computer over the internet through a Cloudflare Worker
    # (remote_access.py), and don't idle-sleep meanwhile (only on mains power).
    "remote_access": False,
    "remote_access_awake": False,
    "clipboard_image_sync": True,
    "canned_replies": ["On my way", "I'll call you later", "Thanks!"],
    # Desktop popups: "full", "hide_text" (title only) or "app_only".
    "notification_privacy": "full",
    # Screen mirroring defaults for new sessions (Phase 5).
    "mirror": {"preset": "balanced", "max_short": 1080, "fps": 60, "bitrate": 8000000,
               "adaptive": True},
    # Super Clipboard (Phase 7): send the PC clipboard to the phone automatically.
    "clipboard_auto_sync": False,
    "clipboard_filter_sensitive": True,
    # Each kind and direction on its own. Pictures from the phone: null follows
    # clipboard_image_sync, which covered both directions up to 1.2.7.
    "clipboard_from_phone": True,
    "clipboard_image_from_phone": None,
    # One-time codes and copies marked private leave the history after this long (0: never).
    "clipboard_expire_minutes": 10,
    # The phone may show this computer's clipboard history.
    "clipboard_history_on_phone": True,
    "copy_codes": True,                 # sign-in codes found on the phone go on this clipboard for a minute
    # Devices (hub.device_key) whose pictures and PDFs open by themselves when asked to. Opt-in.
    "open_on_arrival": [],
    # Webcam (Phase 8).
    "camera": {"mode": "both", "facing": "back", "width": 1280, "height": 720, "fps": 30, "mic": True,
               "rotate": 0, "mirror": False},
    # Sync (Phase 9).
    "photo_backup": {"enabled": False, "videos": False, "folder": "~/Pictures/PhoneLink Backup"},
    "calendar_reminders": True,
    # Screen extension and shared mouse (Phase 10).
    "extension": {"width": 0, "height": 0, "fps": 30, "portrait": False},
    "collab": {"side": "right", "edge": False},
    # Remote PC (Part 11): what the phone may do here.
    "remote": {"pointer": True, "keyboard": True, "screen": True, "media": True, "power": True,
               "commands": True, "terminal": True, "files": True, "privacy": False,
               "timeout_s": 180, "confirm_power": False},
    # Testing: File EasyShare / Gallery over Bluetooth even on a shared Wi-Fi.
    "phone_api_force_tunnel": False,
    # File transfer (Phase 6).
    "duplicates": "rename",
    # Caller-ID apps (Truecaller…) post "Call from Mom" as a plain notification
    # while the phone rings; PhoneLink's own call notification already says it,
    # with Answer / Decline, so the duplicate is hidden. Missed-call notes still show.
    "hide_caller_id": True,
    # A ringing call opens the call window (Answer / Decline / Silence / Reply).
    "call_window": True,
    # Ask GitHub once a day whether there is a newer PhoneLink (updates.py).
    "check_updates": True,
}

CALLER_ID_PACKAGES = {"com.truecaller", "com.eyecon.global", "com.callapp.contacts", "com.webascender.callerid",
                      "com.hiya.star", "app.showcaller", "com.syncme.syncmeapp"}
_LIVE_CALL = re.compile(r"^(incoming (voice |video )?call|call from|calling)\b|identified by truecaller")


def is_caller_id(note):
    """A caller-ID app's "Call from …" alert for a call that is ringing right now."""
    if str(note.get("package") or "") not in CALLER_ID_PACKAGES:
        return False
    title = str(note.get("title") or "").strip().casefold()
    text = str(note.get("text") or "").strip().casefold()
    if title.startswith("missed"):
        return False
    return bool(_LIVE_CALL.search(title) or _LIVE_CALL.search(text))


def load_settings(path=SETTINGS_PATH):
    settings = copy.deepcopy(DEFAULTS)
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return settings
    except (OSError, ValueError) as error:
        logging.warning("Couldn't read PhoneLink notification settings at %s: %s", path, error)
        return settings
    if not isinstance(data, dict):
        logging.warning("Ignoring invalid PhoneLink notification settings at %s", path)
        return settings
    for key in DEFAULTS:
        if key in data:
            settings[key] = data[key]
    return settings


def save_settings(settings, path=SETTINGS_PATH):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, temp_path = tempfile.mkstemp(prefix=".settings-", dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({key: settings.get(key, value) for key, value in DEFAULTS.items()},
                      f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(temp_path, path)
    finally:
        try:
            os.unlink(temp_path)
        except FileNotFoundError:
            pass


def set_lock_on_disconnect(enabled):
    if not isinstance(enabled, bool):
        raise ValueError("Lock-on-disconnect setting must be a boolean")
    settings = load_settings()
    settings["lock_on_disconnect"] = enabled
    save_settings(settings, SETTINGS_PATH)


def _minutes(value):
    try:
        hour, minute = value.split(":", 1)
        hour, minute = int(hour), int(minute)
    except (AttributeError, ValueError):
        return None
    if not 0 <= hour <= 23 or not 0 <= minute <= 59:
        return None
    return hour * 60 + minute


def should_forward(note, settings=None, now=None):
    """Return whether a notification should be shown on the desktop."""
    settings = load_settings() if settings is None else settings
    now = now or datetime.datetime.now()
    try:
        mute_until = float(settings.get("mute_until") or 0)
    except (TypeError, ValueError):
        logging.warning("Ignoring invalid PhoneLink mute expiration")
        mute_until = 0
    if now.timestamp() < mute_until:
        return False

    package = str(note.get("package") or "")
    allowed = settings.get("allowed_apps") or []
    if not isinstance(allowed, list):
        logging.warning("Ignoring invalid PhoneLink allowed-app setting")
        allowed = []
    if allowed and package not in allowed:
        return False
    blocked = settings.get("blocked_apps") or []
    if not isinstance(blocked, list):
        logging.warning("Ignoring invalid PhoneLink blocked-app setting")
        blocked = []
    if package in blocked:
        return False
    if settings.get("hide_caller_id", True) and is_caller_id(note):
        return False

    body = f"{note.get('title') or ''}\n{note.get('text') or ''}".casefold()
    keywords = settings.get("blocked_keywords") or []
    if not isinstance(keywords, list):
        logging.warning("Ignoring invalid PhoneLink keyword setting")
        keywords = []
    if any(str(word).strip().casefold() in body for word in keywords if str(word).strip()):
        return False

    start = _minutes(settings.get("quiet_start"))
    end = _minutes(settings.get("quiet_end"))
    if start is not None and end is not None and start != end:
        current = now.hour * 60 + now.minute
        quiet = start <= current < end if start < end else current >= start or current < end
        if quiet:
            return False
    return True
