"""
The computer's lock screen and sleep, for the phone.

  is_locked()        whether the screen is locked now (on_change: when that changes)
  in_use()           whether this session is in front and unlocked
  lock()             this user's own graphical session, through logind. logind
                     lets a session's owner lock it without a password
                     prompt, and GNOME Shell drops its lock screen on Unlock.
  StayAwake          while a phone is connected, keep GNOME from suspending the
                     computer when it's idle (screen still blanks and locks), so
                     the phone stays connected and can unlock it. Closing the lid
                     still suspends.
"""
import os
import threading

from gi.repository import Gio, GLib

import desktop_session

LOGIN1 = "org.freedesktop.login1"
PROPS = "org.freedesktop.DBus.Properties"
GSM_INHIBIT_SUSPEND = 4  # GsmInhibitorFlag: blocks GNOME's automatic (idle) suspend
GSM_INHIBIT_IDLE = 8      # no idle screen-off, so no automatic lock either


def _system():
    return Gio.bus_get_sync(Gio.BusType.SYSTEM)


def _session_bus():
    return Gio.bus_get_sync(Gio.BusType.SESSION)


def _session_path():
    """This user's graphical session in logind (the service itself runs outside it)."""
    bus = _system()
    session_id = os.environ.get("XDG_SESSION_ID")
    if session_id:
        try:
            (path,) = bus.call_sync(LOGIN1, "/org/freedesktop/login1", f"{LOGIN1}.Manager", "GetSession",
                                    GLib.Variant("(s)", (session_id,)), GLib.VariantType("(o)"),
                                    0, 3000, None).unpack()
            return path
        except GLib.Error:
            pass
    (user,) = bus.call_sync(LOGIN1, "/org/freedesktop/login1", f"{LOGIN1}.Manager", "GetUser",
                            GLib.Variant("(u)", (os.getuid(),)), GLib.VariantType("(o)"),
                            0, 3000, None).unpack()
    (display,) = bus.call_sync(LOGIN1, user, PROPS, "Get",
                               GLib.Variant("(ss)", (f"{LOGIN1}.User", "Display")),
                               GLib.VariantType("(v)"), 0, 3000, None).unpack()
    _session_id, path = display
    if not path or path == "/":
        raise RuntimeError("No graphical session to lock")
    return path


def _session_call(method):
    _system().call_sync(LOGIN1, _session_path(), f"{LOGIN1}.Session", method, None, None, 0, 5000, None)


def lock():
    try:
        _session_bus().call_sync("org.gnome.ScreenSaver", "/org/gnome/ScreenSaver", "org.gnome.ScreenSaver",
                                 "Lock", None, None, 0, 3000, None)
    except GLib.Error:
        if desktop_session.is_cutefish():
            try:
                desktop_session.perform(_session_bus(), "lock-screen")
                return
            except GLib.Error:
                pass
        _session_call("Lock")


def is_locked():
    """True or False, or None when neither GNOME nor logind can say."""
    try:
        (active,) = _session_bus().call_sync("org.gnome.ScreenSaver", "/org/gnome/ScreenSaver",
                                             "org.gnome.ScreenSaver", "GetActive", None,
                                             GLib.VariantType("(b)"), 0, 1500, None).unpack()
        return bool(active)
    except GLib.Error:
        pass
    try:
        (hint,) = _system().call_sync(LOGIN1, _session_path(), PROPS, "Get",
                                      GLib.Variant("(ss)", (f"{LOGIN1}.Session", "LockedHint")),
                                      GLib.VariantType("(v)"), 0, 1500, None).unpack()
        return bool(hint)
    except (GLib.Error, RuntimeError):
        return None


def in_use():
    """Is somebody at this session: in front (not switched to another user) and not locked?
    What the desktop doesn't tell counts as yes."""
    try:
        (active,) = _system().call_sync(LOGIN1, _session_path(), PROPS, "Get",
                                        GLib.Variant("(ss)", (f"{LOGIN1}.Session", "Active")),
                                        GLib.VariantType("(v)"), 0, 1500, None).unpack()
        if not active:
            return False
    except (GLib.Error, RuntimeError):
        pass
    return not is_locked()


def on_change(callback):
    """Call ``callback(locked)`` (on the GLib main loop) each time the screen locks or unlocks."""
    def changed(_conn, _sender, _path, _iface, _signal, params):
        (active,) = params.unpack()
        callback(bool(active))
    try:
        _session_bus().signal_subscribe("org.gnome.ScreenSaver", "org.gnome.ScreenSaver", "ActiveChanged",
                                        "/org/gnome/ScreenSaver", None, Gio.DBusSignalFlags.NONE, changed)
    except GLib.Error:
        pass


def _logind_inhibit(what, why):
    """logind's own "don't sleep": an open file, and closing it ends it."""
    reply, files = _system().call_with_unix_fd_list_sync(
        LOGIN1, "/org/freedesktop/login1", LOGIN1 + ".Manager", "Inhibit",
        GLib.Variant("(ssss)", (what, "PhoneLink", why, "block")), GLib.VariantType("(h)"), 0, 3000, None, None)
    return os.fdopen(files.get(reply.unpack()[0]), "rb")


class StayAwake:
    """Holds a "don't suspend" inhibitor (GNOME's, else logind's) while wanted."""

    def __init__(self, log, flags=GSM_INHIBIT_SUSPEND, what="Keeping the computer awake while the phone is connected"):
        self.log = log
        self.flags = flags
        self.what = what
        self.cookie = None
        self.lock = threading.Lock()

    def update(self, wanted_now, reason="A phone is connected to PhoneLink"):
        """``wanted_now()`` is asked under the lock, so two updates can't apply out of order."""
        with self.lock:
            wanted = wanted_now()
            if wanted and self.cookie is None:
                try:
                    (self.cookie,) = _session_bus().call_sync(
                        "org.gnome.SessionManager", "/org/gnome/SessionManager", "org.gnome.SessionManager",
                        "Inhibit", GLib.Variant("(susu)", ("phone-notify", 0, reason, self.flags)),
                        GLib.VariantType("(u)"), 0, 3000, None).unpack()
                    self.log(self.what)
                except GLib.Error as error:
                    try:        # no GNOME session, as on GleamOS: logind holds it as long as this file is open
                        self.cookie = _logind_inhibit("idle:sleep" if self.flags & GSM_INHIBIT_IDLE else "sleep", reason)
                        self.log(self.what)
                    except GLib.Error:
                        self.log(f"Couldn't keep the computer awake: {error.message}")
            elif not wanted and self.cookie is not None:
                cookie, self.cookie = self.cookie, None
                if not isinstance(cookie, int):
                    cookie.close()
                    return
                try:
                    _session_bus().call_sync("org.gnome.SessionManager", "/org/gnome/SessionManager",
                                             "org.gnome.SessionManager", "Uninhibit",
                                             GLib.Variant("(u)", (cookie,)), None, 0, 3000, None)
                except GLib.Error:
                    pass
