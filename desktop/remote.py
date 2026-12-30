"""
Control this computer from the phone, the way KDE Connect and Chrome Remote
Desktop do.

  Bluetooth (always on)   "input"   touchpad, mouse buttons, scrolling, keys
                                    and typed text; "gesture", "window" and "zoom"
                                    are touchpad gestures. The Laptop Gestures
                                    extension runs them, with its own settings
                          "remote"  media (MPRIS), volume, brightness, screen off/on, lock,
                                    sleep, restart, shut down, sign out, the
                                    user's own commands, and a status reply
                                    ("remote_status") the phone shows
  Screen                  GET /api/notifybridge/v1/screen?token=… on the
                          transfer server (same Wi-Fi or Wi-Fi Direct): a
                          stream of frames, each [4-byte length][8-byte send
                          time, ms since 1970][JPEG], big-endian; a zero
                          length is a keep-alive. The phone uses the times to
                          show how far behind the picture is. The phone makes a
                          one-time token and sends it over Bluetooth first
                          ("screen" command), so only the paired phone can watch.

Input and capture go through Mutter's own remote-desktop API (the one GNOME's
Remote Desktop uses), so it works on Wayland with nothing extra installed, and
GNOME shows its "being controlled" indicator in the top bar while a session is
open. The session closes after IDLE_CLOSE_S without input or a viewer.
Other desktops (GleamOS) have no such API: see plain_session.py.
"""

import json
import os
import re
import secrets
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import gi
from gi.repository import Gio, GLib
import desktop_session
import pc_sound
import plain_session
from mirror_sessions import MirrorSessions
import screen_lock
from screen_quality import MAX_FPS, ScreenQuality
import switch_system
from url_utils import validate_http_url
import webcam

try:
    gi.require_version("Gst", "1.0")
    from gi.repository import Gst
    Gst.init(None)
except (ValueError, ImportError):
    Gst = None

RD = "org.gnome.Mutter.RemoteDesktop"
SC = "org.gnome.Mutter.ScreenCast"
SINK = "@DEFAULT_AUDIO_SINK@"
PROPS = "org.freedesktop.DBus.Properties"
# Laptop Gestures (GNOME extension): what each touchpad gesture does is set there
GESTURES = ("org.gnome.Shell", "/org/gnome/Shell/Extensions/LaptopGestures",
            "org.gnome.Shell.Extensions.LaptopGestures")
IDLE_CLOSE_S = 180
TOKEN_TTL_S = 15 * 60
COMMANDS_PATH = os.path.expanduser("~/.config/phone-notify/commands.json")

BUTTONS = {"left": 0x110, "right": 0x111, "middle": 0x112}  # evdev BTN_*
AXIS_FINISH, AXIS_FINGER = 1, 4

# X keysyms for the keys the phone's key row and keyboard send.
KEYSYMS = {
    "Return": 0xFF0D, "BackSpace": 0xFF08, "Tab": 0xFF09, "Escape": 0xFF1B, "Delete": 0xFFFF,
    "Home": 0xFF50, "Left": 0xFF51, "Up": 0xFF52, "Right": 0xFF53, "Down": 0xFF54,
    "Page_Up": 0xFF55, "Page_Down": 0xFF56, "End": 0xFF57, "Insert": 0xFF63,
    "Print": 0xFF61, "Menu": 0xFF67, "space": 0x20,
    "Shift": 0xFFE1, "Control": 0xFFE3, "Alt": 0xFFE9, "Super": 0xFFEB,
    **{f"F{i}": 0xFFBE + i - 1 for i in range(1, 13)},
}

EXAMPLE_COMMANDS = [
    {"name": "Open home folder", "command": "xdg-open ~"},
    {"name": "Mute microphone", "command": "wpctl set-mute @DEFAULT_AUDIO_SOURCE@ toggle"},
]


NO_SECOND_SCREEN = ("A second screen needs GNOME: other desktops, this one included, "
                    "don't let PhoneLink add a monitor.")


def _v(fmt, *args):
    return GLib.Variant(fmt, args)


QUALITY_PRESETS = ("smooth", "balanced", "sharp")
INPUT_PERMISSION = {"move": "pointer", "abs": "pointer", "button": "pointer", "scroll": "pointer",
                    "gesture": "pointer", "window": "pointer", "zoom": "pointer",
                    "key": "keyboard", "text": "keyboard"}
COMMAND_PERMISSION = {"media": "media", "volume": "media", "brightness": "media",
                      "power": "power", "run": "commands"}
CONFIRM_POWER = ("logout", "suspend", "poweroff", "reboot", "switch_system")
POWER_WORDS = {"logout": "Sign out", "suspend": "Sleep", "poweroff": "Shut down", "reboot": "Restart", "switch_system": "Restart in the other system",
               "lock": "Lock", "unlock": "Unlock",  # only older phone apps send that one
               "screen_off": "Screen off", "screen_on": "Screen on",
               "screen_toggle": "Screen off/on", "open-url": "Open link", "bluetooth": "Bluetooth"}


def _brief(error):
    """A short reason from a GLib / OS error, for the phone."""
    text = getattr(error, "message", None) or str(error)
    return text.split(": ", 1)[-1] if text.startswith("GDBus.Error") else text


def remote_policy(settings):
    """The phone's permissions on this computer, with safe defaults."""
    policy = {"pointer": True, "keyboard": True, "screen": True, "media": True, "power": True,
              "commands": True, "terminal": True, "files": True, "privacy": False,
              "timeout_s": 180, "confirm_power": False}
    saved = (settings or {}).get("remote") or {}
    policy.update(saved)
    # Links had no switch of their own up to 1.2.7: they came with Power.
    policy["links"] = bool(saved.get("links", policy["power"]))
    try:
        policy["timeout_s"] = min(max(int(policy["timeout_s"]), 30), 3600)
    except (TypeError, ValueError):
        policy["timeout_s"] = 180
    return policy


def open_url(value):
    """Open a web link here; anything but http and https is refused (ValueError)."""
    url = validate_http_url(value)
    subprocess.Popen(["xdg-open", url], cwd=os.path.expanduser("~"), stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    return url


def input_allowed(policy, event):
    kind = INPUT_PERMISSION.get(event)
    return kind is None or bool(policy.get(kind))


def command_allowed(policy, command, action=None):
    kind = "links" if (command, action) == ("power", "open-url") else COMMAND_PERMISSION.get(command)
    return kind is None or bool(policy.get(kind))


# Some desktops (GleamOS) describe their screen's pixels as anything but square. Only the width
# is asked for, so videoscale would make the picture a line one pixel high.
SQUARE_PIXELS = "capssetter caps=video/x-raw,pixel-aspect-ratio=1/1"


def extension_size(query):
    """(width, height) for a Screen Extension request, or None for ordinary viewing."""
    if str(query.get("virtual") or "") != "1":
        return None
    width = min(max(int(query.get("vw", 1920)), 640), 3840)
    height = min(max(int(query.get("vh", 1080)), 480), 2160)
    return width - width % 2, height - height % 2


def mirror_quality(request):
    """Normalise a quality request for the phone's encoder (MirrorService.configure).

    A preset alone selects the phone's preset values; any of max_short (short
    side in pixels, 0 = native), fps or bitrate makes it custom. Out-of-range
    values are clamped to what the phone accepts."""
    request = request if isinstance(request, dict) else {}
    out = {}
    preset = str(request.get("preset") or "")
    if preset in QUALITY_PRESETS:
        out["preset"] = preset
    custom = preset == "custom" or not preset
    if custom:
        for key, low, high in (("max_short", 0, 2160), ("fps", 10, 60), ("bitrate", 500_000, 40_000_000)):
            if key in request:
                try:
                    out[key] = min(max(int(request[key]), low), high)
                except (TypeError, ValueError):
                    pass
    if "adaptive" in request:
        out["adaptive"] = bool(request["adaptive"])
    return out


def _absent(error):
    """The desktop doesn't have the service that was asked."""
    return error.matches(Gio.dbus_error_quark(), Gio.DBusError.SERVICE_UNKNOWN) or \
        error.matches(Gio.dbus_error_quark(), Gio.DBusError.NAME_HAS_NO_OWNER)


class MutterSession:
    """One remote-desktop session, with a screen-cast stream of the main monitor
    (needed for absolute pointer moves and for watching the screen)."""

    def __init__(self, bus, log, virtual=None):
        """``virtual`` = (width, height) records a new virtual monitor instead of the
        main one: GNOME adds it to the desktop like a real display (Screen Extension)."""
        self.bus = bus
        self.log = log
        self.closed = False
        self.node = None
        self.virtual = virtual
        self.size = tuple(virtual) if virtual else (1920, 1080)
        added = threading.Event()

        (self.rd,) = self._call(RD, "/org/gnome/Mutter/RemoteDesktop", RD, "CreateSession", None, "(o)")
        sid = self._call(RD, self.rd, PROPS, "Get", _v("(ss)", RD + ".Session", "SessionId"))[0]
        (sc,) = self._call(SC, "/org/gnome/Mutter/ScreenCast", SC, "CreateSession",
                           GLib.Variant("(a{sv})", ({"remote-desktop-session-id": GLib.Variant("s", sid)},)), "(o)")
        if virtual:
            (self.stream,) = self._call(
                SC, sc, SC + ".Session", "RecordVirtual",
                GLib.Variant("(a{sv})", ({"cursor-mode": GLib.Variant("u", 1),
                                          "is-platform": GLib.Variant("b", True)},)), "(o)")
        else:
            (self.stream,) = self._call(SC, sc, SC + ".Session", "RecordMonitor",
                                        GLib.Variant("(sa{sv})", ("", {"cursor-mode": GLib.Variant("u", 1)})), "(o)")

        def on_added(_c, _s, _p, _i, _n, params):
            self.node = params.unpack()[0]
            added.set()

        def on_closed(*_):
            self.closed = True

        self._subs = [
            bus.signal_subscribe(None, SC + ".Stream", "PipeWireStreamAdded", self.stream, None, 0, on_added),
            bus.signal_subscribe(None, RD + ".Session", "Closed", self.rd, None, 0, on_closed),
        ]
        self._call(RD, self.rd, RD + ".Session", "Start")
        added.wait(5)
        if not virtual:   # a virtual monitor's size is set by the consumer's caps
            try:
                p = self._call(SC, self.stream, PROPS, "Get", _v("(ss)", SC + ".Stream", "Parameters"))[0]
                if "size" in p:
                    self.size = tuple(p["size"])
            except GLib.Error:
                pass
        kind = "virtual monitor" if virtual else "session"
        self.log(f"Remote control: {kind} open ({self.size[0]}×{self.size[1]})")

    def _call(self, dest, path, iface, method, args=None, rtype=None):
        return self.bus.call_sync(dest, path, iface, method, args,
                                  GLib.VariantType(rtype) if rtype else None, 0, 5000, None).unpack()

    def input(self, method, args):
        self.bus.call_sync(RD, self.rd, RD + ".Session", method, args, None, 0, 2000, None)

    @staticmethod
    def can_type(text):
        return all(c in "\n\t" or 0x20 <= ord(c) <= 0x7E for c in text)

    def watching(self):
        return not self.closed

    def settle(self):
        pass        # Mutter has done each call when it returns

    def nudge(self):
        pass        # Mutter sends the first picture by itself

    def source(self):
        return f"pipewiresrc path={self.node}"

    def stop(self):
        for s in self._subs:
            self.bus.signal_unsubscribe(s)
        if not self.closed:
            self.closed = True
            try:
                self._call(RD, self.rd, RD + ".Session", "Stop")
            except GLib.Error:
                pass
        self.log("Remote control: session closed")


class Remote:
    def __init__(self, log, send, touch, set_clipboard):
        self.log = log
        self.send = send                    # dict → phone over Bluetooth; False if not connected
        self.touch = touch                  # keeps Wi-Fi Direct up while the screen is watched
        self.set_clipboard = set_clipboard  # for typing text the keyboard layout can't
        self.bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        self.system = Gio.bus_get_sync(Gio.BusType.SYSTEM)
        self.lock = threading.Lock()
        self.session = None
        self.last_input = 0.0
        self.viewers = 0
        self.viewer_gen = 0
        self.listener_gen = 0               # who listens to this computer's sound
        self.tokens = {}                    # screen token → expiry
        self.tokens_changed = threading.Condition()
        self.screen_off = False             # we turned the display off ("Screen off" on the phone)
        self.work = ThreadPoolExecutor(max_workers=1, thread_name_prefix="remote-cmd")
        self.input_error_at = 0.0
        self.told_at = 0.0                  # when a phone was last told that control can't work here
        self._control = (0.0, True)         # (asked at, GNOME's remote-desktop API is there)
        self._portal = (0.0, False)         # (asked at, the desktop shares its screen with apps)
        self.phone_name = None              # fallback title for a phone-screen window
        self.name_for = lambda _phone: None # phone id -> display name (set by the bridge)
        self.token_phone = {}               # screen token -> phone id that sent it
        self.mirrors = MirrorSessions()     # one live phone-screen window per phone
        self.cameras = MirrorSessions()     # one webcam window per phone
        self.extension = None               # MutterSession on a virtual monitor (Screen Extension)
        self._policy = (0.0, remote_policy({}))  # (read at, permissions) — cached for 2 s
        self.extension_info = {}
        threading.Thread(target=self._idle_watch, name="remote-idle", daemon=True).start()

    def policy(self):
        at, cached = self._policy
        if time.time() - at > 2:
            from notification_policy import load_settings
            cached = remote_policy(load_settings())
            self._policy = (time.time(), cached)
        return cached

    def has_gnome(self):
        """Is GNOME's remote-desktop API here? It does pointer, keyboard, screen and extra monitors."""
        at, there = self._control
        if time.time() - at > 20:
            try:
                (there,) = self.bus.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
                                              "NameHasOwner", _v("(s)", RD), GLib.VariantType("(b)"),
                                              0, 2000, None).unpack()
            except GLib.Error:
                there = True      # not an answer: let the attempt itself say what is wrong
            self._control = (time.time(), there)
        return there

    def can_control(self):
        """Can the pointer and the keyboard be used here?"""
        return self.has_gnome() or plain_session.can_input()

    def can_screen(self):
        """Can the screen be shown on the phone here?"""
        if self.has_gnome():
            return True
        at, there = self._portal
        if time.time() - at > 20:
            there = plain_session.can_screen(self.bus)
            self._portal = (time.time(), there)
        return there

    @staticmethod
    def no_control():
        """Why the pointer and keyboard don't work here, for the phone and the window."""
        return (f"The pointer and keyboard can't be used from the phone on {desktop_session.pretty()} yet: "
                "run ./setup.sh control in the PhoneLink folder on the computer.")

    @staticmethod
    def no_screen():
        return f"The screen can't be shown on the phone: {desktop_session.pretty()} doesn't share it with apps."

    def _say_no_control(self, phone):
        if time.time() - self.told_at > 15:     # not once per finger movement
            self.told_at = time.time()
            self.log("Remote input: " + self.no_control())
            self.work.submit(self._tell, phone, error=self.no_control())

    def end_session(self):
        """Close the control session and drop every screen viewer (from the PC)."""
        with self.lock:
            session, self.session = self.session, None
            self.viewer_gen += 1        # viewers notice and hang up
        if session:
            session.stop()
        self.log("Remote control: session ended from this computer")

    def leave(self):
        """The phone closed Remote PC: stop using this computer now, not after the idle time.
        Not when it came straight back, or while another phone still watches the screen."""
        left = time.time()

        def close():
            for _ in range(40):     # its own picture takes a moment to hang up
                with self.lock:
                    if self.last_input > left:
                        return
                    if not self.viewers:
                        session, self.session = self.session, None
                        break
                time.sleep(0.25)
            else:
                return
            if session:
                session.stop()

        threading.Thread(target=close, name="remote-leave", daemon=True).start()

    def remote_status(self):
        with self.lock:
            session = self.session
            return {"session_open": bool(session and not session.closed), "viewers": self.viewers,
                    "idle_s": round(time.time() - self.last_input) if self.last_input else None,
                    "screen_off": self.screen_off}

    def shutdown(self):
        """The receiver is stopping: control session closed."""
        with self.lock:
            if self.session:
                self.session.stop()
                self.session = None

    # ------------------------------------------------------------ session --
    def _session(self):
        with self.lock:
            if self.session and self.session.closed:
                self.session.stop()
                self.session = None
            if not self.session:
                self.session = (MutterSession if self.has_gnome() else plain_session.PlainSession)(self.bus, self.log)
            self.last_input = time.time()
            return self.session

    def _idle_watch(self):
        while True:
            time.sleep(15)
            with self.lock:
                s = self.session
                timeout = self.policy()["timeout_s"]
                if s and (s.closed or (not self.viewers and time.time() - self.last_input > timeout)):
                    s.stop()
                    self.session = None

    # -------------------------------------------------------------- input --
    def on_input(self, msg, phone=None):
        """Pointer and keyboard from the phone (called on the Bluetooth thread: keep it quick)."""
        if self.screen_off:  # GNOME doesn't wake the screen for remote input: do it here
            self.screen_off = False
            try:
                self._display_power(0)
            except GLib.Error:
                pass
        if not input_allowed(self.policy(), msg.get("e")):
            return   # turned off in Remote PC on this computer
        try:
            if msg.get("e") in ("gesture", "window"):
                self._gesture(msg)
                return
            if not self.can_control():
                self._say_no_control(phone)
                return
            if msg.get("target") == "extension":
                s = self.extension
                if s is None or s.closed:
                    return
            else:
                s = self._session()
            e = msg.get("e")
            if e == "move":
                s.input("NotifyPointerMotionRelative", _v("(dd)", float(msg.get("dx", 0)), float(msg.get("dy", 0))))
            elif e == "abs":
                w, h = s.size
                x = min(max(float(msg.get("x", 0)), 0.0), 1.0) * (w - 1)
                y = min(max(float(msg.get("y", 0)), 0.0), 1.0) * (h - 1)
                s.input("NotifyPointerMotionAbsolute", _v("(sdd)", s.stream, x, y))
            elif e == "button":
                self._button(s, BUTTONS.get(msg.get("b"), BUTTONS["left"]), msg.get("a") or "click")
            elif e == "scroll":
                flags = AXIS_FINGER | (AXIS_FINISH if msg.get("end") else 0)
                s.input("NotifyPointerAxis", _v("(ddu)", float(msg.get("dx", 0)), float(msg.get("dy", 0)), flags))
            elif e == "zoom":
                self._zoom(s, int(msg.get("steps", 0)))
            elif e == "key":
                self._key(s, msg.get("key"), msg.get("mods") or [])
            elif e == "text":
                self._type(s, str(msg.get("text") or "")[:2000])
        except (GLib.Error, OSError, ValueError, TypeError) as err:
            if time.time() - self.input_error_at > 10:   # not once per finger movement
                self.input_error_at = time.time()
                self.log(f"Remote input: {err}")
                if isinstance(err, plain_session.NoAccess):
                    self.work.submit(self._tell, phone, error=str(err))
            with self.lock:
                if self.session and "not found" in str(err).lower():
                    self.session.closed = True  # recreate next time

    def _gesture(self, msg):
        """Hand a touchpad gesture to the Laptop Gestures extension, without waiting for it."""
        if msg["e"] == "window":     # three fingers dragging the window in front
            self.bus.call(*GESTURES, "DragWindow",
                          _v("(sdd)", str(msg.get("a")), float(msg.get("dx", 0)), float(msg.get("dy", 0))),
                          None, Gio.DBusCallFlags.NO_AUTO_START, 2000, None, None)
            return

        def done(bus, result):
            try:
                (action,) = bus.call_finish(result).unpack()
            except GLib.Error as err:
                if time.time() - self.input_error_at > 10:
                    self.input_error_at = time.time()
                    self.log(f"Touchpad gesture: {_brief(err)}")
                return
            if action == "display-sleep":
                # The extension waits for the finger to lift first; after that, the next touch wakes it
                timer = threading.Timer(1.0, lambda: setattr(self, "screen_off", True))
                timer.daemon = True
                timer.start()

        self.bus.call(*GESTURES, "Gesture", _v("(ss)", str(msg.get("id")), str(msg.get("detail") or "")),
                      GLib.VariantType("(s)"), Gio.DBusCallFlags.NO_AUTO_START, 2000, None, done)

    def _active_gestures(self):
        """The gestures Laptop Gestures has an action for; empty when it isn't running (or the PC is locked)."""
        try:
            return self.bus.call_sync(*GESTURES, "Active", None, GLib.VariantType("(as)"),
                                      Gio.DBusCallFlags.NO_AUTO_START, 1000, None).unpack()[0]
        except GLib.Error:
            return []

    def _zoom(self, s, steps):
        """Ctrl + wheel: Mutter's remote input has no pinch. Positive zooms in."""
        if not steps:
            return
        self._keysym(s, KEYSYMS["Control"], True)
        try:
            for _ in range(min(abs(steps), 10)):
                s.input("NotifyPointerAxisDiscrete", _v("(ui)", 0, -1 if steps > 0 else 1))
        finally:
            self._keysym(s, KEYSYMS["Control"], False)

    def _button(self, s, code, action):
        if action in ("down", "click", "double"):
            s.input("NotifyPointerButton", _v("(ib)", code, True))
        if action in ("up", "click", "double"):
            s.input("NotifyPointerButton", _v("(ib)", code, False))
        if action == "double":
            s.input("NotifyPointerButton", _v("(ib)", code, True))
            s.input("NotifyPointerButton", _v("(ib)", code, False))

    def _display_is_on(self):
        """True / False, or None if Mutter doesn't say."""
        try:
            mode = self._prop(self.bus, "org.gnome.Mutter.DisplayConfig", "/org/gnome/Mutter/DisplayConfig",
                              "org.gnome.Mutter.DisplayConfig", "PowerSaveMode")
        except GLib.Error:
            return None
        return None if mode < 0 else mode == 0

    def _display_power(self, mode):
        """Mutter's display power: 0 on, 3 off (only the screen; nothing else stops)."""
        self.bus.call_sync("org.gnome.Mutter.DisplayConfig", "/org/gnome/Mutter/DisplayConfig", PROPS, "Set",
                           _v("(ssv)", "org.gnome.Mutter.DisplayConfig", "PowerSaveMode", GLib.Variant("i", mode)),
                           None, 0, 2000, None)

    def _keysym(self, s, sym, down):
        s.input("NotifyKeyboardKeysym", _v("(ub)", sym, down))

    def _key(self, s, name, mods):
        sym = KEYSYMS.get(name)
        if sym is None and isinstance(name, str) and len(name) == 1:
            sym = ord(name)
        if sym is None:
            return
        held = [KEYSYMS[m] for m in mods if m in ("Shift", "Control", "Alt", "Super")]
        for m in held:
            self._keysym(s, m, True)
        self._keysym(s, sym, True)
        self._keysym(s, sym, False)
        for m in reversed(held):
            self._keysym(s, m, False)

    def _type(self, s, text):
        if s.can_type(text):
            for c in text:
                sym = KEYSYMS["Return"] if c == "\n" else KEYSYMS["Tab"] if c == "\t" else ord(c)
                self._keysym(s, sym, True)
                self._keysym(s, sym, False)
            return
        # Letters the keyboard layout can't type (accents, other scripts, emoji): paste them.
        s.settle()      # an earlier paste must not get this text
        self.set_clipboard(text)
        time.sleep(0.15)
        self._key(s, "v", ["Control"])

    # ----------------------------------------------------------- commands --
    def on_command(self, msg, phone=None):
        """Everything else from the phone, off the Bluetooth thread (some of it is slow).

        ``phone`` is the id of the phone that sent it, so screen tokens and status
        replies belong to that phone rather than to whichever one is active."""
        self.work.submit(self._command, msg, phone)

    def _command(self, msg, phone=None):
        cmd, action = msg.get("cmd"), msg.get("action")
        if cmd == "leave":
            self.leave()
            return
        policy = self.policy()
        if not command_allowed(policy, cmd, action):
            self.log(f"Remote control: {cmd} refused (turned off on this computer)")
            self.send({"type": "remote_status", "error": f"{'Opening links' if action == 'open-url' else cmd.capitalize()} is turned off on "
                                                          "the computer", **self.status()}, phone)
            return
        if cmd == "power" and action in CONFIRM_POWER and policy.get("confirm_power"):
            # The question can stay up for 30 s: ask on its own thread so the phone's
            # other commands (lock, media, status) don't queue up behind it.
            threading.Thread(target=self._power_after_yes, args=(action, msg.get("value"), phone),
                             name="remote-confirm", daemon=True).start()
            return
        try:
            if cmd == "screen":
                self._allow_screen(msg.get("token"), phone)
                return
            if cmd == "media":
                self._media(action, msg)
            elif cmd == "volume":
                self._volume(action, msg.get("value"))
            elif cmd == "brightness":
                self._brightness(action, msg.get("value"))
            elif cmd == "power":
                self._power(action, msg.get("value"))
                if action not in ("screen_toggle", "lock"):
                    return
            elif cmd == "run":
                self._run(msg.get("index"), msg.get("name"))
            elif cmd != "status":
                return
            if cmd == "power" and action == "lock":
                time.sleep(1.0)   # the lock screen takes a moment to come
            elif cmd in ("media", "volume", "brightness", "power"):
                time.sleep(0.25)  # let the player / mixer catch up before reporting
            self.send({"type": "remote_status", **self.status()}, phone)
        except (GLib.Error, OSError, ValueError, TypeError, RuntimeError, subprocess.SubprocessError) as e:
            self.log(f"Remote {cmd} {action or ''}: {e}")
            why = (f"{desktop_session.pretty()} doesn't offer it to other programs"
                   if isinstance(e, GLib.Error) and _absent(e) else _brief(e))
            self._tell(phone, error=f"{POWER_WORDS.get(action, cmd.capitalize())} didn't work: {why}")

    def _tell(self, phone, **message):
        """A note for the phone's Remote PC screen ("notice" or "error"), with the usual status."""
        try:
            status = self.status()
        except (GLib.Error, OSError, ValueError, TypeError):
            status = {}
        self.send({"type": "remote_status", **status, **message}, phone)

    def _power_after_yes(self, action, value, phone):
        name = POWER_WORDS.get(action, action)
        self._tell(phone, notice=f"{name}: waiting for a Yes on the computer (30 s)…")
        if not self._confirm_here(action):
            self.log(f"Remote control: {action} declined on this computer")
            self._tell(phone, error=f"{name} wasn't allowed on the computer (no Yes within 30 s). "
                                    "To skip the question, turn off “Confirm power actions here” "
                                    "in PhoneLink → Remote PC on the computer.")
            return
        try:
            self._power(action, value)
        except (GLib.Error, OSError, ValueError, RuntimeError, subprocess.SubprocessError) as e:
            self.log(f"Remote power {action}: {e}")
            self._tell(phone, error=f"{name} didn't work: {_brief(e)}")

    def status(self):
        vol, muted = self._get_volume()
        return {"volume": vol, "muted": muted, "brightness": self._get_brightness(),
                "battery": self._battery(), "player": self._player_status(),
                "commands": [c["name"] for c in self._commands()],
                "control": self.can_control(),
                "screen": Gst is not None and self.can_screen(), "display_on": self._display_is_on(),
                "sound": pc_sound.available(), "switch": switch_system.other(),
                "locked": screen_lock.is_locked(), "gestures": self._active_gestures()}

    # media ---------------------------------------------------------------
    def _players(self):
        (names,) = self.bus.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
                                      "ListNames", None, GLib.VariantType("(as)"), 0, 2000, None).unpack()
        return [n for n in names if n.startswith("org.mpris.MediaPlayer2.") and not n.endswith(".playerctld")]

    def _prop(self, bus, dest, path, iface, name, timeout=1500):
        return bus.call_sync(dest, path, PROPS, "Get", _v("(ss)", iface, name),
                             None, 0, timeout, None).unpack()[0]

    def _player(self):
        """The player that's playing, else a paused one, else any."""
        best, rank = None, -1
        for name in self._players():
            try:
                st = self._prop(self.bus, name, "/org/mpris/MediaPlayer2", "org.mpris.MediaPlayer2.Player",
                                "PlaybackStatus")
            except GLib.Error:
                continue
            r = {"Playing": 2, "Paused": 1}.get(st, 0)
            if r > rank:
                best, rank = name, r
        return best

    def _player_status(self):
        name = self._player()
        if not name:
            return None
        path, iface = "/org/mpris/MediaPlayer2", "org.mpris.MediaPlayer2.Player"
        try:
            meta = self._prop(self.bus, name, path, iface, "Metadata")
            st = self._prop(self.bus, name, path, iface, "PlaybackStatus")
        except GLib.Error:
            return None
        try:
            ident = self._prop(self.bus, name, path, "org.mpris.MediaPlayer2", "Identity")
        except GLib.Error:
            ident = name.split(".")[3].capitalize()
        artist = meta.get("xesam:artist") or []
        return {"app": ident, "title": meta.get("xesam:title") or "", "playing": st == "Playing",
                "artist": ", ".join(a for a in artist if a) if isinstance(artist, list) else str(artist)}

    def pause_media(self):
        """Pause whatever is playing (a call is coming in); returns the players to resume after."""
        paused = []
        for name in self._players():
            try:
                if self._prop(self.bus, name, "/org/mpris/MediaPlayer2", "org.mpris.MediaPlayer2.Player",
                              "PlaybackStatus") == "Playing":
                    self.bus.call_sync(name, "/org/mpris/MediaPlayer2", "org.mpris.MediaPlayer2.Player", "Pause",
                                       None, None, 0, 2000, None)
                    paused.append(name)
            except GLib.Error:
                pass
        if paused:
            self.log(f"Paused {len(paused)} player(s) for the call")
        return paused

    def resume_media(self, players):
        for name in players:
            try:
                self.bus.call_sync(name, "/org/mpris/MediaPlayer2", "org.mpris.MediaPlayer2.Player", "Play",
                                   None, None, 0, 2000, None)
            except GLib.Error:
                pass  # the player was closed meanwhile

    def _media(self, action, msg):
        name = self._player()
        if not name:
            return
        method = {"playpause": "PlayPause", "next": "Next", "previous": "Previous", "stop": "Stop"}.get(action)
        if method:
            self.bus.call_sync(name, "/org/mpris/MediaPlayer2", "org.mpris.MediaPlayer2.Player", method,
                               None, None, 0, 2000, None)
        elif action == "seek":
            us = int(float(msg.get("seconds", 10)) * 1_000_000)
            self.bus.call_sync(name, "/org/mpris/MediaPlayer2", "org.mpris.MediaPlayer2.Player", "Seek",
                               _v("(x)", us), None, 0, 2000, None)

    # volume --------------------------------------------------------------
    def _pactl(self, *args):
        return subprocess.run(["pactl", *args], capture_output=True, text=True, timeout=3)

    def _real_sink(self):
        """The speakers/headphones sound plays on."""
        return self._pactl("get-default-sink").stdout.strip()

    def _wpctl(self, *args):
        """PipeWire's own tool, for systems without pactl (GleamOS)."""
        return subprocess.run(["wpctl", *args], capture_output=True, text=True, timeout=3)

    def _get_volume(self):
        if not shutil.which("pactl"):
            if not shutil.which("wpctl"):
                return None, False
            out = self._wpctl("get-volume", SINK).stdout          # Volume: 0.45 [MUTED]
            vol = re.search(r"(\d+(?:\.\d+)?)", out)
            return (round(float(vol.group(1)), 2) if vol else None), "MUTED" in out
        sink = self._real_sink()
        vol = re.search(r"(\d+)%", self._pactl("get-sink-volume", sink).stdout)
        muted = "yes" in self._pactl("get-sink-mute", sink).stdout
        return (round(int(vol.group(1)) / 100, 2) if vol else None), muted

    def _volume(self, action, value):
        pulse = bool(shutil.which("pactl"))
        if not pulse and not shutil.which("wpctl"):
            raise OSError("neither pactl nor wpctl is installed")
        sink = self._real_sink() if pulse else SINK
        if action == "mute":
            if pulse:
                self._pactl("set-sink-mute", sink, "toggle")
            else:
                self._wpctl("set-mute", sink, "toggle")
            return
        current, _ = self._get_volume()
        current = current or 0.0
        if action == "up":
            target = current + 0.05
        elif action == "down":
            target = current - 0.05
        elif action == "set":
            target = float(value)
        else:
            return
        if not pulse:
            self._wpctl("set-volume", sink, f"{min(max(target, 0.0), 1.0):.2f}")
            if target > current or action == "set":
                self._wpctl("set-mute", sink, "0")
            return
        self._pactl("set-sink-volume", sink, f"{round(min(max(target, 0.0), 1.0) * 100)}%")
        if target > current or action == "set":
            self._pactl("set-sink-mute", sink, "0")

    # brightness ----------------------------------------------------------
    BRIGHT = ("org.gnome.SettingsDaemon.Power", "/org/gnome/SettingsDaemon/Power",
              "org.gnome.SettingsDaemon.Power.Screen")

    def _get_brightness(self):
        try:
            b = self._prop(self.bus, *self.BRIGHT, "Brightness")
            return b if b >= 0 else None
        except GLib.Error:
            return None

    def _brightness(self, action, value):
        dest, path, iface = self.BRIGHT
        if action in ("up", "down"):
            self.bus.call_sync(dest, path, iface, "StepUp" if action == "up" else "StepDown",
                               None, None, 0, 2000, None)
        elif action == "set":
            pct = int(min(max(float(value), 1), 100))
            self.bus.call_sync(dest, path, PROPS, "Set", _v("(ssv)", iface, "Brightness", GLib.Variant("i", pct)),
                               None, 0, 2000, None)

    # battery -------------------------------------------------------------
    def _battery(self):
        dest, path = "org.freedesktop.UPower", "/org/freedesktop/UPower/devices/DisplayDevice"
        iface = "org.freedesktop.UPower.Device"
        try:
            if not self._prop(self.system, dest, path, iface, "IsPresent"):
                return None
            pct = self._prop(self.system, dest, path, iface, "Percentage")
            state = self._prop(self.system, dest, path, iface, "State")
        except GLib.Error:
            return None
        return {"percent": round(pct), "charging": state in (1, 4)}  # 1 charging, 4 full

    def _confirm_here(self, action):
        """Ask on this computer before the phone shuts it down (Remote PC setting)."""
        words = {"logout": "sign you out", "suspend": "put this computer to sleep",
                 "poweroff": "shut down this computer", "reboot": "restart this computer",
                 "switch_system": "restart this computer in Windows"}[action]
        if not shutil.which("zenity"):
            try:
                answer = subprocess.run(["notify-send", "--app-name", "PhoneLink", "--urgency", "critical",
                                         "--expire-time", "30000", "-A", "no=No", "-A", "yes=Yes", "--wait",
                                         "PhoneLink", f"The phone wants to {words}. Allow it?"],
                                        capture_output=True, text=True, timeout=30, check=False)
                return answer.stdout.strip() == "yes"
            except (OSError, subprocess.TimeoutExpired):
                return False
        try:
            result = subprocess.run(["zenity", "--question", "--timeout=30", "--title=PhoneLink",
                                     f"--text=The phone wants to {words}. Allow it?"],
                                    timeout=40, check=False)
            return result.returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            return False

    # power ---------------------------------------------------------------
    def _power(self, action, value=None):
        self.log(f"Remote control: {action} (from the phone)")
        if action == "screen_off":
            self._display_power(3)  # off; the next touch or key from the phone turns it back on
            self.screen_off = True
        elif action == "screen_on":
            self._display_power(0)
            self.screen_off = False
        elif action == "screen_toggle":
            self._power("screen_on" if self._display_is_on() is False else "screen_off")
        elif action == "lock":
            screen_lock.lock()
        elif action == "unlock":
            raise RuntimeError("PhoneLink no longer unlocks the computer: do it there")
        elif action == "bluetooth":
            self._toggle_bluetooth()
        elif action == "open-url":
            open_url(value)
        elif action == "logout":
            self.bus.call_sync("org.gnome.SessionManager", "/org/gnome/SessionManager",
                               "org.gnome.SessionManager", "Logout", _v("(u)", 1), None, 0, 5000, None)
        elif action == "switch_system":
            switch_system.choose()
            try:
                self._power("reboot")
            except GLib.Error:
                switch_system.choose(cancel=True)       # or some later restart would end up there
                raise
        elif action in ("suspend", "poweroff", "reboot"):
            method = {"suspend": "Suspend", "poweroff": "PowerOff", "reboot": "Reboot"}[action]
            self.system.call_sync("org.freedesktop.login1", "/org/freedesktop/login1",
                                  "org.freedesktop.login1.Manager", method, _v("(b)", False), None, 0, 5000, None)

    def _toggle_bluetooth(self, adapter="/org/bluez/hci0"):
        """Turn the computer's Bluetooth adapter off if it's on, or on if it's off (BlueZ, system bus)."""
        try:
            powered = self._prop(self.system, "org.bluez", adapter, "org.bluez.Adapter1", "Powered")
            self.system.call_sync("org.bluez", adapter, PROPS, "Set",
                                  _v("(ssv)", "org.bluez.Adapter1", "Powered", GLib.Variant("b", not powered)),
                                  None, 0, 5000, None)
        except GLib.Error as e:
            self.log(f"Bluetooth toggle: {e.message}")

    # the user's own commands ------------------------------------------------
    def _commands(self):
        if not os.path.exists(COMMANDS_PATH):
            try:
                os.makedirs(os.path.dirname(COMMANDS_PATH), exist_ok=True)
                with open(COMMANDS_PATH, "w") as f:
                    json.dump(EXAMPLE_COMMANDS, f, indent=2)
                    f.write("\n")
            except OSError:
                return []
        try:
            with open(COMMANDS_PATH) as f:
                data = json.load(f)
        except (OSError, ValueError) as e:
            self.log(f"{COMMANDS_PATH}: {e}")
            return []
        return [c for c in data if isinstance(c, dict) and c.get("name") and c.get("command")][:50]

    def _run(self, index, name):
        cmds = self._commands()
        if not isinstance(index, int) or not 0 <= index < len(cmds) or cmds[index]["name"] != name:
            raise ValueError("that command changed on the computer; refresh and try again")
        self.log(f"Remote control: running '{name}'")
        subprocess.Popen(["sh", "-c", cmds[index]["command"]], cwd=os.path.expanduser("~"),
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)

    # ------------------------------------------------------------- screen --
    def _allow_screen(self, token, phone=None):
        if not isinstance(token, str) or len(token) < 32:
            return
        with self.tokens_changed:
            now = time.time()
            self.tokens = {t: exp for t, exp in self.tokens.items() if exp > now}
            self.token_phone = {t: p for t, p in self.token_phone.items() if t in self.tokens}
            self.tokens[token] = now + TOKEN_TTL_S
            if phone:
                self.token_phone[token] = str(phone)
            self.tokens_changed.notify_all()

    def _phone_for_token(self, token):
        with self.tokens_changed:
            return self.token_phone.get(token)

    def _token_ok(self, token):
        """True once the phone has sent this token over Bluetooth (it may still be on its way)."""
        if not token:
            return False
        deadline = time.time() + 5
        with self.tokens_changed:
            while True:
                if any(secrets.compare_digest(token, t) and exp > time.time() for t, exp in self.tokens.items()):
                    return True
                if time.time() >= deadline:
                    return False
                self.tokens_changed.wait(deadline - time.time())

    def serve_screen(self, h, q, ip):
        """GET /screen: stream JPEG frames of the main monitor to the phone until it hangs up."""
        if not self._token_ok(q.get("token")):
            return self._refuse(h, 403, "Not allowed")
        policy = self.policy()
        if policy.get("privacy"):
            return self._refuse(h, 403, "Privacy mode is on: the computer's screen isn't shared. "
                                        "Turn it off in PhoneLink → Remote PC on the computer.")
        if not policy.get("screen"):
            return self._refuse(h, 403, "Screen viewing is turned off on the computer "
                                        "(PhoneLink → Remote PC)")
        if not self.can_screen():
            return self._refuse(h, 503, self.no_screen())
        if Gst is None:
            return self._refuse(h, 503, "GStreamer isn't installed on the computer")
        try:
            width = int(q.get("w", 1280))   # 0: the screen's own width (no scaling)
            width = 0 if width <= 0 else min(max(width, 320), 3840)
            quality = min(max(int(q.get("q", 60)), 20), 95)
            # 4:4:4 keeps colour at full resolution: coloured text and thin lines stay sharp
            chroma = "Y444" if q.get("chroma") == "444" else "I420"
            fps = min(max(int(q.get("fps", 20)), 2), 30)
            virtual = extension_size(q)
        except ValueError:
            return self._refuse(h, 400, "Bad parameters")
        if virtual and not self.has_gnome():
            return self._refuse(h, 503, NO_SECOND_SCREEN)
        try:
            if virtual:
                s = self._open_extension(virtual)
                width = virtual[0]
                fps = min(max(int(q.get("vfps", 30)), 10), 60)
            else:
                s = self._session()
                if isinstance(s, plain_session.PlainSession):
                    if screen_lock.is_locked():
                        return self._refuse(h, 503, "The computer is locked. Unlock it there first.")
                    if not s.watch():       # the phone asks again by itself
                        return self._refuse(h, 503, "Click Share on the computer: "
                                                    "it asks whether PhoneLink may show its screen.")
            source = s.source()
        except (RuntimeError, OSError) as e:
            return self._refuse(h, 503, str(e))
        except GLib.Error as e:
            if screen_lock.is_locked():   # GNOME shares nothing while locked
                return self._refuse(h, 503, "The computer is locked. Unlock it there first.")
            return self._refuse(h, 503, f"Can't capture the screen: {e.message}")
        if s.node is None:
            return self._refuse(h, 503, "GNOME did not start the screen stream")
        # Over the internet (its relay reaches us from this computer itself) the picture
        # follows the speed of the link; the phone's request says only HD or Fast.
        adapt = None
        if ip.startswith("127.") and not virtual:
            adapt = ScreenQuality(fast=0 < width <= 960)
            fps = MAX_FPS

        def even(w):
            w = w or s.size[0] or 1920
            return w - w % 2

        def size_of(w):
            return f"video/x-raw,width={even(w)},pixel-aspect-ratio=1/1"
        width = even(width)
        size_caps = (f"video/x-raw,width={virtual[0]},height={virtual[1]},max-framerate={fps}/1"
                     if virtual else f"video/x-raw,max-framerate={fps}/1")
        pipe = Gst.parse_launch(
            # Mutter caps the frame rate itself (max-framerate); videorate would abort on
            # PipeWire's duration-less buffers and take the whole receiver down with it.
            # For a virtual monitor the caps also choose its size.
            f"{source} always-copy=true keepalive-time=1000 "
            f"! {size_caps} ! videoconvert ! {SQUARE_PIXELS} ! videoscale "
            f"! capsfilter name=size caps={size_of(width)} ! videoconvert "
            # JPEG means full-range colours; without saying so, white arrives grey.
            f"! capsfilter name=colour caps=video/x-raw,format={chroma},colorimetry=1:4:7:1 ! jpegenc name=jpeg quality={quality} "
            f"! appsink name=out max-buffers=1 drop=true sync=false")
        sink = pipe.get_by_name("out")

        def use(level):
            pipe.get_by_name("size").set_property(
                "caps", Gst.Caps.from_string(size_of(min(level.width, s.size[0] or level.width))))
            pipe.get_by_name("colour").set_property("caps", Gst.Caps.from_string(
                "video/x-raw,format=" + ("Y444" if level.full_colour else "I420")))
            pipe.get_by_name("jpeg").set_property("quality", level.jpeg)
            return 1.0 / level.fps
        with self.lock:
            self.viewers += 1
            self.viewer_gen += 1
            gen = self.viewer_gen
        self.log(f"Screen: {ip} is watching "
                 + ("(quality follows the internet speed)" if adapt else f"({width}px, {fps} fps)"))
        frames = 0
        try:
            h.close_connection = True
            h.send_response(200)
            h.send_header("Content-Type", "application/x-notifybridge-frames")
            h.send_header("Cache-Control", "no-store")
            h.send_header("X-Screen-Width", str(s.size[0]))
            h.send_header("X-Screen-Height", str(s.size[1]))
            h.end_headers()
            try:
                h.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                # Keep at most a couple of frames in flight: on a slow link we'd rather
                # skip frames than build up seconds of lag in a large send buffer.
                # Through the internet relay (this computer itself) even less: it waits for the phone.
                h.connection.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF,
                                        16 * 1024 if ip.startswith("127.") else 192 * 1024)
            except OSError:
                pass
            gap, next_at = use(adapt.level) if adapt else 1.0 / fps, 0.0
            pipe.set_state(Gst.State.PLAYING)
            s.nudge()
            while gen == self.viewer_gen and s.watching():
                wait = next_at - time.monotonic()
                if wait > 0:
                    time.sleep(wait)  # at most fps frames a second, always the newest one
                sample = sink.emit("try-pull-sample", Gst.SECOND)
                if not sample:
                    h.wfile.write(struct.pack(">Iq", 0, int(time.time() * 1000)))  # still here
                    if not frames:
                        s.nudge()
                    continue
                buf = sample.get_buffer()
                data = buf.extract_dup(0, buf.get_size())
                started = time.monotonic()
                h.wfile.write(struct.pack(">Iq", len(data), int(time.time() * 1000)) + data)
                next_at = time.monotonic() + gap
                if adapt and adapt.sent(time.monotonic() - started):
                    level = adapt.level
                    gap = use(level)
                    self.log(f"Screen: now {even(level.width)}px, quality {level.jpeg}, up to {level.fps} fps")
                frames += 1
                if frames % 20 == 0:
                    self.touch()
                    with self.lock:
                        self.last_input = max(self.last_input, time.time() - IDLE_CLOSE_S + 30)
        except OSError:
            pass  # the phone left
        finally:
            pipe.set_state(Gst.State.NULL)
            with self.lock:
                self.viewers -= 1
            if virtual:
                self._close_extension(s)
            self.log(f"Screen: {ip} stopped watching ({frames} frames)")

    def serve_sound(self, h, q, ip):
        """GET /sound: what the speakers play, on the phone, until it hangs up."""
        if not self._token_ok(q.get("token")):
            return self._refuse(h, 403, "Not allowed")
        no = pc_sound.why_not(self.policy(), ip)
        if no:
            return self._refuse(h, *no)
        with self.lock:
            self.listener_gen += 1      # a new listener takes over from the old one
            gen = self.listener_gen
        try:
            pc_sound.stream(h, lambda: gen == self.listener_gen and pc_sound.why_not(self.policy(), ip) is None,
                            self.touch, self.log, ip)
        except (RuntimeError, GLib.Error) as e:
            self.log(f"Sound: {_brief(e)}")
            self._refuse(h, 503, f"The computer's sound can't be recorded: {_brief(e)}")

    # --------------------------------------------------- screen extension --
    def _open_extension(self, size):
        """A virtual monitor of ``size`` (replaces an earlier one)."""
        with self.lock:
            old, self.extension = self.extension, None
        if old is not None:
            old.stop()
        session = MutterSession(self.bus, self.log, virtual=size)
        with self.lock:
            self.extension = session
            self.extension_info = {"running": True, "width": size[0], "height": size[1],
                                   "started": time.time()}
        return session

    def _close_extension(self, session):
        with self.lock:
            if self.extension is not session:
                session.stop()
                return
            self.extension = None
            self.extension_info = {}
        session.stop()   # GNOME removes the virtual monitor and moves its windows back

    def start_extension(self, phone=None, config=None):
        if not self.has_gnome():
            raise RuntimeError(NO_SECOND_SCREEN)
        config = config or {}
        message = {"type": "extension_start", **{k: config[k] for k in
                                                ("width", "height", "fps", "portrait") if k in config}}
        if not self.send(message, phone):
            raise RuntimeError("Your phone isn't connected. Open PhoneLink on the phone.")

    def stop_extension(self, phone=None):
        self.send({"type": "extension_stop"}, phone)
        with self.lock:
            session, self.extension = self.extension, None
            self.extension_info = {}
        if session is not None:
            session.stop()
        return session is not None

    def extension_status(self):
        with self.lock:
            return dict(self.extension_info)

    # ------------------------------------------------- the phone's screen --
    def request_mirror(self, phone=None, quality=None):
        """"Phone screen" in the PhoneLink window: ask that phone to share its screen,
        at the given quality (preset or custom; see mirror_quality)."""
        message = {"type": "mirror_request"}
        if quality:
            message["quality"] = mirror_quality(quality)
        if not self.send(message, phone):
            raise RuntimeError("Your phone isn't connected. Open PhoneLink on the phone.")

    def stop_mirror(self, phone=None):
        """Close one phone's screen window; the receiver then hangs up on that phone."""
        if phone is None:
            running = list(self.mirrors.status())
            phone = running[0] if len(running) == 1 else None
        if phone is None or not self.mirrors.stop(phone):
            raise RuntimeError("That phone is not sharing its screen")
        return True

    def mirror_status(self):
        return self.mirrors.status()

    def serve_mirror(self, h, q, ip):
        """POST /mirror: the phone's screen (H.264 packets) into a window (phone_screen.py).

        Clicks and keys from the window go back to the phone over Bluetooth. Closing the
        window hangs up; the phone then stops sharing."""
        return self._serve_stream(h, q, ip, "phone_screen.py", self.mirrors, "screen")

    def serve_camera(self, h, q, ip):
        """POST /camera: the phone's camera (H.264 packets) into phone_camera.py, which
        feeds the v4l2loopback webcam device and shows a preview. Closing it stops
        the camera on the phone."""
        return self._serve_stream(h, q, ip, "phone_camera.py", self.cameras, "camera")

    def request_camera(self, phone=None, config=None):
        message = {"type": "camera_start", **(config or {})}
        if not self.send(message, phone):
            raise RuntimeError("Your phone isn't connected. Open PhoneLink on the phone.")

    def stop_camera(self, phone=None):
        self.send({"type": "camera_stop"}, phone)
        if phone is None:
            running = list(self.cameras.status())
            phone = running[0] if len(running) == 1 else None
        if phone is not None:
            self.cameras.stop(phone)
        return True

    def _window_event(self, kind, phone, ev):
        """A line from a stream window that is not statistics: route it to the phone."""
        if not isinstance(ev, dict) or not isinstance(ev.get("e"), str):
            return
        if kind == "camera":
            if ev["e"] == "camera_config":
                config = {k: ev[k] for k in webcam.CONFIG_KEYS if k in ev}
                self.send({"type": "camera_config", **config}, phone)
            return
        if ev["e"] == "quality":
            self.send({"type": "mirror_config", **mirror_quality(ev)}, phone)
        elif ev["e"] in ("rotate", "keyframe"):
            self.send({"type": "rotate" if ev["e"] == "rotate" else "mirror_keyframe"}, phone)
        else:
            self.send({**ev, "type": "phone_input"}, phone)

    def _serve_stream(self, h, q, ip, script, sessions, kind):
        h.close_connection = True  # the body is an endless stream, never a next request
        token = q.get("token")
        if not self._token_ok(token):
            return self._refuse(h, 403, "Not allowed")
        phone = self._phone_for_token(token)
        name = self.name_for(phone) or self.phone_name or "Phone"
        viewer = os.path.join(os.path.dirname(os.path.abspath(__file__)), script)
        try:
            proc = subprocess.Popen([sys.executable, viewer, name, phone or ""],
                                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, start_new_session=True)
        except OSError as e:
            return self._refuse(h, 503, f"Can't open the window: {e}")
        session, old = sessions.start(phone, name, proc)
        if old is not None and old.alive():
            old.proc.terminate()  # a new stream from the same phone replaces its old window
        label = "Phone screen" if kind == "screen" else "Phone camera"
        self.log(f"{label}: {name} ({ip}) is streaming")
        h.send_response(200)
        h.send_header("Content-Type", "text/plain")
        h.end_headers()
        h.wfile.flush()
        try:
            h.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError:
            pass

        def events():
            for line in proc.stdout:
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                if MirrorSessions.handle_line(session, ev):
                    continue  # the window's own statistics, not input for the phone
                self._window_event(kind, phone, ev)
            # window closed: hang up so the phone stops streaming
            try:
                h.connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

        threading.Thread(target=events, name=f"{kind}-events", daemon=True).start()
        total, last_touch = 0, time.time()
        try:
            while True:
                chunk = h.rfile.read1(256 * 1024)
                if not chunk:
                    break
                proc.stdin.write(chunk)
                proc.stdin.flush()
                total += len(chunk)
                session.bytes = total
                if time.time() - last_touch > 10:  # keeps Wi-Fi Direct up while streaming
                    self.touch()
                    last_touch = time.time()
        except (OSError, ValueError):
            pass  # the phone stopped, or the window was closed
        finally:
            try:
                proc.stdin.close()  # the window says the phone stopped, then closes
            except OSError:
                pass
            sessions.finish(session)
            self.log(f"{label}: {name} ({ip}) stopped ({total / 1e6:.2f} MB)")

    @staticmethod
    def _refuse(h, code, message):
        data = json.dumps({"message": message}).encode()
        h.send_response(code)
        h.send_header("Content-Type", "application/json")
        h.send_header("Content-Length", str(len(data)))
        h.end_headers()
        h.wfile.write(data)
