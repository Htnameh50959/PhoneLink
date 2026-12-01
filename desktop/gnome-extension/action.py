#!/usr/bin/env python3
"""Handle actions selected from the PhoneLink GNOME Shell menu."""

import datetime
import json
import os
import socket
import subprocess
import sys

from notification_policy import load_settings, save_settings


def request(payload):
    run_dir = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        connection.settimeout(60)
        connection.connect(os.path.join(run_dir, "phone-notify.sock"))
        connection.sendall((json.dumps(payload) + "\n").encode())
        response = json.loads(connection.makefile("rb").readline() or b"{}")
    if not response.get("ok"):
        raise RuntimeError(response.get("error") or "PhoneLink receiver rejected the request")
    return response


def select_files():
    result = subprocess.run(
        ["zenity", "--file-selection", "--multiple", "--separator=\n", "--title=Send files to phone"],
        capture_output=True, text=True, check=False, timeout=300,
    )
    if result.returncode:
        return []
    return [path for path in result.stdout.splitlines() if path]


def open_link():
    result = subprocess.run(
        ["zenity", "--entry", "--title=Open a link on phone", "--text=Enter an http or https link",
         "--entry-text=https://"],
        capture_output=True, text=True, check=False, timeout=300,
    )
    if result.returncode:
        return
    request({"cmd": "open_url", "url": result.stdout.strip()})


DESKTOP_FILE = os.path.expanduser("~/.local/share/applications/com.notifybridge.PhoneNotify.desktop")


def open_page(page):
    """Open the suite on one page (or switch the open window to it)."""
    command = None
    try:
        with open(DESKTOP_FILE, encoding="utf-8") as f:
            for line in f:
                if line.startswith("Exec="):
                    command = [part for part in line[5:].split() if not part.startswith("%")]
                    break
    except OSError:
        pass
    if not command:
        subprocess.Popen(["gtk-launch", "com.notifybridge.PhoneNotify"])
        return
    subprocess.Popen(command + ["--page", page], start_new_session=True,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def status():
    try:
        response = request({"cmd": "status"})
    except (OSError, RuntimeError, ValueError):
        print("PhoneLink receiver unavailable")
        return
    phones = response.get("phones") or []
    if phones:
        print("Connected: " + ", ".join(phone.get("name") or "Phone" for phone in phones))
    else:
        print("Receiver ready · waiting for phone")


def run(action):
    if action == "status":
        status()
    elif action == "open-app":
        subprocess.Popen(["gtk-launch", "com.notifybridge.PhoneNotify"])
    elif action == "open-received":
        path = os.path.expanduser("~/Downloads/Phone")
        os.makedirs(path, exist_ok=True)
        subprocess.Popen(["xdg-open", path])
    elif action == "send-files":
        paths = select_files()
        if paths:
            request({"cmd": "send_files", "paths": paths})
    elif action == "open-link":
        open_link()
    elif action == "mute":
        settings = load_settings()
        settings["mute_until"] = datetime.datetime.now().timestamp() + 3600
        save_settings(settings)
    elif action == "unmute":
        settings = load_settings()
        settings["mute_until"] = 0
        save_settings(settings)
    elif action.startswith("page:"):
        open_page(action.removeprefix("page:") or "home")
    elif action == "ring":
        request({"cmd": "ring"})
    elif action == "stop-ring":
        request({"cmd": "stop_ring"})
    elif action == "phone-screen":
        request({"cmd": "phone_screen"})
    elif action == "cancel-transfer":
        request({"cmd": "cancel_transfer"})
    elif action.startswith("phone-"):
        action_name = action.removeprefix("phone-").replace("-", "_")
        request({"cmd": "phone_media", "action": action_name})
    elif action in ("notification-settings", "clipboard-settings", "feature-settings"):
        open_page({"notification-settings": "notifications", "clipboard-settings": "clipboard",
                   "feature-settings": "settings"}[action])
    else:
        raise ValueError(f"Unknown PhoneLink action: {action}")


if __name__ == "__main__":
    try:
        if len(sys.argv) != 2:
            raise ValueError("Expected one PhoneLink action")
        run(sys.argv[1])
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
        print(f"PhoneLink top-bar action failed: {error}", file=sys.stderr, flush=True)
        try:
            subprocess.run(
                ["notify-send", "--app-name=PhoneLink", "--icon=dialog-warning",
                 "PhoneLink action failed", str(error)[:300]],
                check=False, timeout=5,
            )
        except (OSError, subprocess.SubprocessError):
            pass
        sys.exit(1)
