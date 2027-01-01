"""What the desktop this runs in allows. GNOME is what PhoneLink was made on; GleamOS (the
Cutefish desktop) is the other one it is fitted to."""
import os
import shutil
import subprocess
import time

from gi.repository import Gio, GLib

SHORTCUTS = ("org.cutefish.Shortcuts1", "/org/cutefish/Shortcuts1", "org.cutefish.Shortcuts1")


def name():
    return os.environ.get("XDG_CURRENT_DESKTOP") or ""


def is_cutefish():
    return "cutefish" in name().lower() or (os.environ.get("WAYLAND_DISPLAY") or "").startswith("cutefish")


def pretty():
    if is_cutefish():
        return "GleamOS's Cutefish desktop"
    return f"the {name().split(':')[-1]} desktop" if name() else "this desktop"


def system():
    """What the phone fits itself to, for pc_hello: "gleamos", "gnome" or "linux", and its name."""
    try:
        with open("/etc/os-release", encoding="utf-8") as f:
            release = dict(line.rstrip("\n").split("=", 1) for line in f if "=" in line)
    except (OSError, UnicodeDecodeError):
        release = {}
    kind = "gleamos" if is_cutefish() else "gnome" if "gnome" in name().lower() else "linux"
    return {"os": kind, "os_name": release.get("PRETTY_NAME", "Linux").strip('"')[:60]}


def wayland_clipboard():
    """Read and write the clipboard with wl-copy/wl-paste rather than xclip?

    Only without xclip. On GNOME and Cutefish every wl-paste opens a small window: it flashes in
    GNOME's dock, and on GleamOS 1.2.4 it closed whatever menu was open. xclip opens none, and
    both desktops share the clipboard with X11 programs, both ways."""
    return bool(os.environ.get("WAYLAND_DISPLAY") and shutil.which("wl-copy")
                and shutil.which("wl-paste")) and not x11_clipboard()


_renewed = -60.0


def renew_display():
    """After logging out and in, a receiver that kept running still has the last session's key to
    the X11 screen, and nothing it starts can open a window. systemd knows the new one."""
    global _renewed
    key = os.environ.get("XAUTHORITY")
    if not key or os.path.exists(key) or time.monotonic() - _renewed < 10:
        return
    _renewed = time.monotonic()
    try:
        said = subprocess.run(["systemctl", "--user", "show-environment"], capture_output=True,
                              text=True, timeout=5, check=True).stdout
    except (OSError, subprocess.SubprocessError):
        return
    now = dict(line.split("=", 1) for line in said.splitlines() if "=" in line)
    if os.path.exists(now.get("XAUTHORITY", "")):
        os.environ.update({k: now[k] for k in ("DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY") if now.get(k)})


def x11_clipboard():
    renew_display()
    return bool(os.environ.get("DISPLAY") and shutil.which("xclip"))


def quiet_clipboard():
    """Can the clipboard be read over and over without opening a window? With xclip, or where
    wl-paste has the data-control protocol (KDE, Sway): there --watch keeps running."""
    if x11_clipboard():
        return True
    if not wayland_clipboard():
        return False
    try:
        subprocess.run(["wl-paste", "--watch", "true"], stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=1)
    except subprocess.TimeoutExpired:
        return True
    except OSError:
        pass
    return False


def perform(bus, action):
    """Run one of Cutefish's own shortcut actions, such as "lock-screen". GLib.Error elsewhere."""
    bus.call_sync(*SHORTCUTS, "performAction", GLib.Variant("(s)", (action,)), None,
                  Gio.DBusCallFlags.NO_AUTO_START, 3000, None)
