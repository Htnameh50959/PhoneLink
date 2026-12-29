#!/usr/bin/env python3
"""
Send files to the phone over Wi-Fi Direct, or text to its clipboard.

  phone_send.py FILE...           send files (they land in Download/PhoneLink)
  phone_send.py --clipboard TEXT  put text on the phone's clipboard
  phone_send.py --continue        the selected text, else what is copied (link, text,
                                  picture or files), continues on the phone
  phone_send.py --status          is the phone connected? is Wi-Fi Direct up?

Talks to the running receiver (phone_notify_receiver.py), which brings up
Wi-Fi Direct and invites the phone over Bluetooth.
"""

import argparse
import json
import os
import socket
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
from fastlink import control_socket_path  # noqa: E402


def ask(req):
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(60)
    try:
        s.connect(control_socket_path())
    except OSError:
        return {"ok": False, "error": "The PhoneLink receiver isn't running. Turn it on in the PhoneLink app."}
    with s:
        s.sendall((json.dumps(req) + "\n").encode())
        line = s.makefile("rb").readline()
    return json.loads(line or b'{"ok": false, "error": "no reply"}')


def selection():
    """The text that is selected right now, or None."""
    for command in (["wl-paste", "--primary", "--no-newline"] if os.environ.get("WAYLAND_DISPLAY") else None,
                    ["xclip", "-selection", "primary", "-o"] if os.environ.get("DISPLAY") else None):
        try:
            done = command and subprocess.run(command, capture_output=True, text=True, timeout=2)
        except (OSError, ValueError, subprocess.TimeoutExpired):
            continue
        if done and done.returncode == 0 and done.stdout.strip():
            return done.stdout
    return None


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("files", nargs="*")
    p.add_argument("--clipboard", metavar="TEXT")
    p.add_argument("--continue", dest="carry_on", action="store_true")
    p.add_argument("--status", action="store_true")
    p.add_argument("--phone", metavar="ID", help="send to a specific connected phone")
    p.add_argument("--notify", action="store_true", help="report the result as a desktop notification")
    a = p.parse_args()

    if a.status:
        resp = ask({"cmd": "status"})
    elif a.clipboard is not None:
        resp = ask({"cmd": "clipboard", "text": a.clipboard, "phone": a.phone})
    elif a.carry_on:
        resp = ask({"cmd": "continue", "text": selection(), "phone": a.phone})
    elif a.files:
        resp = ask({"cmd": "send_files", "paths": [os.path.abspath(f) for f in a.files], "phone": a.phone})
    else:
        p.print_help()
        return 2

    if a.notify:
        if resp.get("ok"):
            n = resp.get("queued")
            if a.carry_on:
                subprocess.run(["notify-send", "--app-name", "PhoneLink", "--icon", "phone",
                                "Continued on the phone", str(resp.get("sent"))])
            if n:
                subprocess.run(["notify-send", "--app-name", "PhoneLink", "--icon", "phone",
                                "Sending to phone", f"{n} file{'s' if n != 1 else ''} over Wi-Fi Direct"])
        else:
            subprocess.run(["notify-send", "--app-name", "PhoneLink", "--icon", "dialog-warning",
                            "Couldn't send to phone", resp.get("error", "")])
    print(json.dumps(resp, indent=2))
    return 0 if resp.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
