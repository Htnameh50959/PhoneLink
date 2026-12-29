"""The error log people can open, copy and send: connection problems and crashes.

The receiver's full log is in the journal, and has the notifications' text in it. This one
never does: the receiver marks such lines private. Bluetooth addresses keep only their end.
"""
import datetime
import os
import platform
import re
import subprocess
import sys
import threading
import traceback

PATH = os.path.expanduser("~/.local/share/phone-notify/errors.log")
MOST = 500
PROBLEM = re.compile(r"error|fail|couldn.t|could not|cannot|reject|refus|unavailable|not reachable|"
                     r"timed out|crash", re.I)
# What happened around a problem
AROUND = re.compile(r"^(Connected|Disconnected|Phone says hello|Session key|Asked |Trusted first|"
                    r"Waiting for your phone|Stopped)")
_lock = threading.Lock()


def clean(text):
    """No web addresses (the relay's is private) and no whole Bluetooth addresses."""
    text = re.sub(r"(?:https?|wss?)://[^\s'\"]+|[\w.-]+\.workers\.dev", "(link)", str(text))
    text = re.sub(r"((?:resolve host|host=)\s*['\"]?)[\w.-]+", r"\1(link)", text)
    return re.sub(r"(?:[0-9A-Fa-f]{2}[:_]){5}([0-9A-Fa-f]{2})", r"…\1", text).rstrip()


def add(text, path=None):
    path = path or PATH
    line = f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S} {'⚠' if PROBLEM.search(text) else '·'} {clean(text)}\n"
    try:
        with _lock:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600), "a", encoding="utf-8") as out:
                out.write(line)
            if os.path.getsize(path) > 200_000:
                with open(path, encoding="utf-8") as whole:
                    last = whole.readlines()[-MOST:]
                temporary = path + ".tmp"
                with open(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as out:
                    out.writelines(last)
                os.replace(temporary, path)
    except OSError:
        pass        # a full disk must not stop the link too


def note(text):
    """One line of the receiver's log: kept when it is about a problem or the connection."""
    if PROBLEM.search(text) or AROUND.match(text):
        add(text)


def read(path=None):
    try:
        with open(path or PATH, encoding="utf-8", errors="replace") as lines:
            return "".join(lines.readlines()[-MOST:])
    except OSError:
        return ""


def clear(path=None):
    try:
        os.remove(path or PATH)
    except OSError:
        pass


def catch_crashes(who):
    """Unexpected errors go in the log too, and are still printed as before."""
    def crashed(kind, error, trace):
        if not issubclass(kind, KeyboardInterrupt):
            add(f"{who} crash: " + "".join(traceback.format_exception(kind, error, trace)))

    before = sys.excepthook
    sys.excepthook = lambda *a: (crashed(*a), before(*a))
    before_thread = threading.excepthook
    threading.excepthook = lambda a: (a.exc_type is not SystemExit and crashed(a.exc_type, a.exc_value, a.exc_traceback),
                                      before_thread(a))


def report(version=""):
    """What to send: this computer, then the log."""
    def ask(*command):
        try:
            return subprocess.run(command, capture_output=True, text=True, timeout=5, check=False).stdout
        except (OSError, subprocess.SubprocessError):
            return ""

    try:
        system = platform.freedesktop_os_release().get("PRETTY_NAME", "Linux")
    except OSError:
        system = "Linux"
    bluetooth = re.search(r"Powered: (\w+)", ask("bluetoothctl", "show"))
    service = ask("systemctl", "--user", "is-active", "phone-notify.service").strip()
    return "\n".join([
        f"PhoneLink {version} on {system}, {os.environ.get('XDG_CURRENT_DESKTOP', '?')} "
        f"({os.environ.get('XDG_SESSION_TYPE', '?')}), kernel {platform.release()}",
        f"Bluetooth on: {bluetooth[1] if bluetooth else 'no adapter found'} · receiver: {service or 'unknown'}",
        "", read() or "No problems recorded.\n"])
