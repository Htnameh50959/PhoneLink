"""What the desktop this runs in allows. GNOME is what PhoneLink was made on; GleamOS (the
Cutefish desktop) is the other one it is fitted to."""
import os
import shutil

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

    On GNOME xclip comes first: every wl-paste there flashes a window in the dock. On Cutefish
    wl-paste works without taking the focus (tried on GleamOS 1.2.7), and its apps are native
    Wayland. It can't watch there, though: ordinary programs get no data-control protocol."""
    if not (os.environ.get("WAYLAND_DISPLAY") and shutil.which("wl-copy") and shutil.which("wl-paste")):
        return False
    return is_cutefish() or not (os.environ.get("DISPLAY") and shutil.which("xclip"))


def x11_clipboard():
    return bool(os.environ.get("DISPLAY") and shutil.which("xclip")) and not wayland_clipboard()


def perform(bus, action):
    """Run one of Cutefish's own shortcut actions, such as "lock-screen". GLib.Error elsewhere."""
    bus.call_sync(*SHORTCUTS, "performAction", GLib.Variant("(s)", (action,)), None,
                  Gio.DBusCallFlags.NO_AUTO_START, 3000, None)
