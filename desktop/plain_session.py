"""
Pointer, keyboard and screen on desktops without GNOME's remote-desktop API,
GleamOS (Cutefish) first of all.

  Input   a virtual mouse, tablet and keyboard made through /dev/uinput. The package
          gives the person at the computer access to it (udev rule 60-phonelink-uinput).
          They exist only while a phone is in control.
  Screen  the desktop's own screen sharing (the ScreenCast portal). The desktop asks once;
          its restore token lets later sessions start without asking.

PlainSession has the methods of remote.MutterSession, so remote.py uses either.
"""
import ctypes
import ctypes.util
import os
import queue
import re
import secrets
import threading
import time

from gi.repository import Gio, GLib

import screen_lock

UINPUT = "/dev/uinput"
APP_ID = "com.notifybridge.PhoneNotify"
PORTAL = ("org.freedesktop.portal.Desktop", "/org/freedesktop/portal/desktop")
CAST = "org.freedesktop.portal.ScreenCast"
REQUEST = "org.freedesktop.portal.Request"
PROPS = "org.freedesktop.DBus.Properties"
TOKEN_PATH = os.path.expanduser("~/.local/share/phone-notify/screen-permission")
ASK_AGAIN_S = 45        # after a "no"
ANSWER_S = 120          # how long the desktop's question may stay open
LOCK_CHECK_S = 1.0      # how often the lock screen is asked about, beside the input
LOCK_STALE_S = 12.0     # no answer for this long: as if locked
KEY_GAP_S = 0.006       # between key events: sent all at once, the desktop loses some
WHEEL_PX = 15.0         # finger travel that counts as one wheel click
ABS_MAX = 65535
SHIFT, CONTROL, RIGHT_ALT = 42, 29, 100     # evdev key codes
ALT_L, SUPER_L = 0xFFE9, 0xFFEB
MODIFIERS = {0xFFE1: SHIFT, 0xFFE3: CONTROL, ALT_L: 56, SUPER_L: 125}


class NoAccess(OSError):
    """/dev/uinput can't be used, with a sentence for the person."""


def can_input():
    """Is there a way to make a mouse and a keyboard here?"""
    if not os.access(UINPUT, os.W_OK):
        return False
    try:
        import evdev  # noqa: F401
    except ImportError:
        return False
    return True


def can_screen(bus):
    """Does this desktop share its screen through the portal (whole displays)?"""
    try:
        (kinds,) = bus.call_sync(*PORTAL, PROPS, "Get", GLib.Variant("(ss)", (CAST, "AvailableSourceTypes")),
                                 GLib.VariantType("(v)"), 0, 3000, None).unpack()
    except GLib.Error:
        return False
    return bool(kinds & 1)


# ------------------------------------------------------------ keyboard --
class _Names(ctypes.Structure):
    _fields_ = [(n, ctypes.c_char_p) for n in ("rules", "model", "layout", "variant", "options")]


def system_layout():
    """(layout, variant) in use: Cutefish's own setting, else what systemd knows. The first of several."""
    try:
        name = Gio.bus_get_sync(Gio.BusType.SESSION).call_sync(
            "org.cutefish.Keyboard1", "/org/cutefish/Keyboard1", PROPS, "Get",
            GLib.Variant("(ss)", ("org.cutefish.Keyboard1", "layout")), GLib.VariantType("(v)"),
            Gio.DBusCallFlags.NO_AUTO_START, 2000, None).unpack()[0]
        parts = re.match(r"(\w+)(?:\W+([\w-]+))?", name)      # "us", "de(nodeadkeys)"
        if parts:
            return parts[1], parts[2] or ""
    except GLib.Error:
        pass
    found = []
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SYSTEM)
        for name in ("X11Layout", "X11Variant"):
            found.append(bus.call_sync("org.freedesktop.locale1", "/org/freedesktop/locale1", PROPS, "Get",
                                       GLib.Variant("(ss)", ("org.freedesktop.locale1", name)),
                                       GLib.VariantType("(v)"), 0, 3000, None).unpack()[0].split(",")[0])
    except GLib.Error:
        return "us", ""
    return (found[0] or "us", found[1]) if len(found) == 2 else ("us", "")


def modifier_keys():
    """keysym -> key code of the modifiers. In Cutefish's "command" setting (GleamOS's own) the
    keys next to the space bar are Command, so Super, which stands for it, is on the Alt key."""
    try:
        setting = Gio.bus_get_sync(Gio.BusType.SESSION).call_sync(
            "org.cutefish.Keyboard1", "/org/cutefish/Keyboard1", PROPS, "Get",
            GLib.Variant("(ss)", ("org.cutefish.Keyboard1", "shortcutConvention")), GLib.VariantType("(v)"),
            Gio.DBusCallFlags.NO_AUTO_START, 2000, None).unpack()[0]
    except GLib.Error:
        return MODIFIERS
    if setting != "command":
        return MODIFIERS
    return {**MODIFIERS, SUPER_L: MODIFIERS[ALT_L], ALT_L: MODIFIERS[SUPER_L]}


def key_table(layout, variant=""):
    """keysym -> (evdev key code, needs Shift, needs AltGr) for a keyboard layout."""
    path = ctypes.util.find_library("xkbcommon") or "libxkbcommon.so.0"
    x = ctypes.CDLL(path)
    x.xkb_context_new.restype = x.xkb_keymap_new_from_names.restype = ctypes.c_void_p
    x.xkb_keymap_new_from_names.argtypes = [ctypes.c_void_p, ctypes.POINTER(_Names), ctypes.c_int]
    for name in ("xkb_context_unref", "xkb_keymap_unref"):
        getattr(x, name).argtypes, getattr(x, name).restype = [ctypes.c_void_p], None
    for name in ("xkb_keymap_min_keycode", "xkb_keymap_max_keycode"):
        getattr(x, name).argtypes, getattr(x, name).restype = [ctypes.c_void_p], ctypes.c_uint32
    x.xkb_keymap_num_levels_for_key.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32]
    x.xkb_keymap_key_get_syms_by_level.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32,
                                                   ctypes.c_uint32, ctypes.POINTER(ctypes.POINTER(ctypes.c_uint32))]
    context = x.xkb_context_new(0)
    if not context:
        return {}
    keymap = None
    try:
        names = _Names(b"evdev", b"pc105", layout.encode(), variant.encode(), b"")
        keymap = x.xkb_keymap_new_from_names(context, ctypes.byref(names), 0)
        if not keymap:
            return {}
        table, syms = {}, ctypes.POINTER(ctypes.c_uint32)()
        keys = range(max(9, x.xkb_keymap_min_keycode(keymap)), min(255, x.xkb_keymap_max_keycode(keymap)) + 1)
        for level in range(4):      # the plainest way to type a sign wins
            for key in keys:
                if level < x.xkb_keymap_num_levels_for_key(keymap, key, 0) and \
                        x.xkb_keymap_key_get_syms_by_level(keymap, key, 0, level, ctypes.byref(syms)) == 1:
                    table.setdefault(syms[0], (key - 8, bool(level & 1), bool(level & 2)))
        return table
    finally:
        if keymap:
            x.xkb_keymap_unref(keymap)
        x.xkb_context_unref(context)


class Devices:
    """The virtual mouse, tablet (for taps on the screen picture) and keyboard."""

    def __init__(self):
        try:
            from evdev import AbsInfo, UInput, ecodes as e
        except ImportError as error:
            raise NoAccess("The package python3-evdev is missing on the computer") from error
        self.e = e
        buttons = [e.BTN_LEFT, e.BTN_RIGHT, e.BTN_MIDDLE]
        made = []
        try:
            for name, what in (
                    ("mouse", {e.EV_KEY: buttons, e.EV_REL: [e.REL_X, e.REL_Y, e.REL_WHEEL, e.REL_HWHEEL,
                                                             e.REL_WHEEL_HI_RES, e.REL_HWHEEL_HI_RES]}),
                    ("tablet", {e.EV_KEY: buttons, e.EV_ABS: [(axis, AbsInfo(0, 0, ABS_MAX, 0, 0, 0))
                                                              for axis in (e.ABS_X, e.ABS_Y)]}),
                    ("keyboard", {e.EV_KEY: list(range(1, 248))})):
                made.append(UInput(what, name=f"PhoneLink {name}"))
        except OSError as error:     # evdev's UInputError is not an OSError on every version
            self._close(made)
            raise NoAccess("PhoneLink may not use the computer's virtual input device yet: "
                           "run ./setup.sh control in the PhoneLink folder, or restart the computer") from error
        except Exception as error:
            self._close(made)
            raise NoAccess(f"The computer couldn't make a virtual mouse and keyboard: {error}") from error
        self.mouse, self.tablet, self.keyboard = made

    @staticmethod
    def _close(devices):
        for device in devices:
            try:
                device.close()
            except OSError:
                pass

    def close(self):
        self._close((self.mouse, self.tablet, self.keyboard))


class PlainSession:
    """Control of this computer for one phone, and its screen once a phone watches it."""

    stream = ""         # only Mutter's absolute moves need one

    def __init__(self, bus, log, devices=None, table=None):
        self.bus = bus
        self.log = log
        self.closed = False
        self.node = self.cast = None
        self.size = (1920, 1080)
        self.rest = {"x": 0.0, "y": 0.0}        # parts of a pixel not sent yet
        self.wheel = {"x": 0.0, "y": 0.0}       # parts of a wheel click
        self.held = set()                       # modifier key codes that are down
        self.added = {}                         # keysym -> modifiers pressed only for it
        self.writing = threading.Lock()
        self.locked = (0.0, True)               # (answered at, locked): see _watch_lock
        self.lock_known = threading.Event()
        self.table = key_table(*system_layout()) if table is None else table
        self.latin = key_table("us") if table is None else table
        self.modifiers = modifier_keys() if table is None else MODIFIERS
        self.devices = devices or (Devices() if can_input() else None)
        self.ready_at = time.monotonic() + (0.7 if devices is None and self.devices else 0)
        self.waiting = queue.Queue(20_000)      # events not sent yet: a long text takes seconds
        if self.devices:
            threading.Thread(target=self._watch_lock, name="remote-lock", daemon=True).start()
            threading.Thread(target=self._send_all, name="remote-input", daemon=True).start()
        self.log("Remote control: session open" + ("" if self.devices else " (screen only)"))

    # ------------------------------------------------------------- input --
    def _watch_lock(self):
        """Asks about the lock screen on a thread of its own: the answer can take long, and the
        pointer would stand still meanwhile."""
        while not self.closed:
            locked = bool(screen_lock.is_locked())
            self.locked = (time.monotonic(), locked)
            self.lock_known.set()
            time.sleep(LOCK_CHECK_S)

    def _screen_locked(self):
        """Nothing is typed or clicked on the lock screen, as in GNOME. Never waits."""
        at, locked = self.locked
        return locked or time.monotonic() - at > LOCK_STALE_S

    def input(self, method, args):
        """The same calls as org.gnome.Mutter.RemoteDesktop.Session. Returns at once."""
        if self.devices is None:
            raise NoAccess("The pointer and keyboard can't be used from the phone here")
        if self.closed or (self.lock_known.is_set() and self._screen_locked()):
            return
        try:
            self.waiting.put_nowait((method, args.unpack()))
        except queue.Full:
            raise ValueError("too much input at once") from None

    def _send_all(self):
        wait = self.ready_at - time.monotonic()
        if wait > 0:
            time.sleep(wait)        # the desktop needs a moment to notice the new devices
        self.lock_known.wait(LOCK_STALE_S)
        told = 0.0
        while True:
            item = self.waiting.get()
            try:
                if item is None:
                    return
                if not self.closed and not self._screen_locked():
                    with self.writing:
                        getattr(self, "_" + item[0])(*item[1])
            except (OSError, ValueError) as error:
                if not self.closed and time.monotonic() - told > 10:
                    told = time.monotonic()
                    self.log(f"Remote input: {error}")
            finally:
                self.waiting.task_done()

    def settle(self, wait_s=15.0):
        """Wait until what was sent so far is typed."""
        until = time.monotonic() + wait_s
        while self.waiting.unfinished_tasks and not self.closed and time.monotonic() < until:
            time.sleep(0.01)

    def nudge(self):
        """Move the pointer by a pixel and back: Cutefish sends no picture until something changes."""
        if self.devices is not None:
            for step in (1.0, -1.0):
                self.input("NotifyPointerMotionRelative", GLib.Variant("(dd)", (step, 0.0)))
                time.sleep(0.05)

    def _NotifyPointerMotionRelative(self, dx, dy):
        e, mouse = self.devices.e, self.devices.mouse
        for axis, code, moved in (("x", e.REL_X, dx), ("y", e.REL_Y, dy)):
            total = self.rest[axis] + moved
            whole = int(total)
            self.rest[axis] = total - whole
            if whole:
                mouse.write(e.EV_REL, code, whole)
        mouse.syn()

    def _NotifyPointerMotionAbsolute(self, _stream, x, y):
        e, tablet = self.devices.e, self.devices.tablet
        for code, at, length in ((e.ABS_X, x, self.size[0]), (e.ABS_Y, y, self.size[1])):
            part = min(max(at / max(1, length - 1), 0.0), 1.0)
            tablet.write(e.EV_ABS, code, round(part * ABS_MAX))
        tablet.syn()

    def _NotifyPointerButton(self, button, down):
        self.devices.mouse.write(self.devices.e.EV_KEY, button, int(down))
        self.devices.mouse.syn()

    def _turn(self, axis, clicks):
        """Turn a wheel by parts of a click. Up and right are positive, as in evdev."""
        e, mouse = self.devices.e, self.devices.mouse
        fine, coarse = ((e.REL_WHEEL_HI_RES, e.REL_WHEEL) if axis == "y"
                        else (e.REL_HWHEEL_HI_RES, e.REL_HWHEEL))
        before = self.wheel[axis]
        total = before + clicks * 120
        step = int(total) - int(before)
        whole = int(total / 120)
        self.wheel[axis] = total - whole * 120
        if step:
            mouse.write(e.EV_REL, fine, step)
        if whole:
            mouse.write(e.EV_REL, coarse, whole)
        mouse.syn()

    def _NotifyPointerAxis(self, dx, dy, flags):
        if dx:
            self._turn("x", dx / WHEEL_PX)
        if dy:
            self._turn("y", -dy / WHEEL_PX)
        if flags & 1:
            self.wheel = {"x": 0.0, "y": 0.0}

    def _NotifyPointerAxisDiscrete(self, axis, steps):
        self._turn("x" if axis else "y", steps if axis else -steps)

    def _find(self, sym):
        """How to press a keysym. With Ctrl, Alt or Super held a letter the layout doesn't
        have is the one on a US keyboard, so Ctrl+V works on a Greek one."""
        if sym in MODIFIERS:
            return self.modifiers[sym], False, False
        return self.table.get(sym) or (self.latin.get(sym) if self.held - {SHIFT} else None)

    def _press(self, code, down):
        self.devices.keyboard.write(self.devices.e.EV_KEY, code, int(down))
        self.devices.keyboard.syn()
        time.sleep(KEY_GAP_S)

    def _NotifyKeyboardKeysym(self, sym, down):
        found = self._find(sym)
        if found is None:
            if down:
                raise ValueError(f"no key for {sym:#x} on this keyboard layout")
            return
        code, shift, altgr = found
        if sym in MODIFIERS:
            (self.held.add if down else self.held.discard)(code)
            self._press(code, down)
        elif down:
            extra = [m for m, needed in ((SHIFT, shift), (RIGHT_ALT, altgr)) if needed and m not in self.held]
            self.added[sym] = extra
            for m in extra:
                self._press(m, True)
            self._press(code, True)
        else:
            self._press(code, False)
            for m in reversed(self.added.pop(sym, [])):
                self._press(m, False)

    def can_type(self, text):
        """Can every sign be typed with the current layout? If not, the text is pasted."""
        return all(c in "\n\t" or (0x20 <= ord(c) <= 0x7E and ord(c) in self.table) for c in text)

    # ------------------------------------------------------------ screen --
    def watch(self, wait_s=5.0):
        """Start the screen picture. True when it runs; False while the desktop still asks."""
        with self.writing:
            # The phone tries again every few seconds: after a "no", don't ask at each of them
            if self.cast is None or (self.cast.error and time.monotonic() > self.cast.ask_again_at):
                self.cast = Cast(self.log)
            cast = self.cast
        if not cast.answered.wait(wait_s):
            return False
        if cast.error:
            raise RuntimeError(cast.error)
        self.node, self.size = cast.node, cast.size
        return True

    def watching(self):
        """False once this session or the desktop's sharing ended."""
        return not self.closed and self.cast is not None and not self.cast.over

    def source(self):
        """GStreamer's element for the picture. Every viewer needs its own connection."""
        return f"pipewiresrc fd={self.cast.open()} path={self.node} do-timestamp=true"

    def stop(self):
        if self.closed:
            return
        self.closed = True
        if self.cast is not None:
            self.cast.stop()
        if self.devices is not None:
            try:
                self.waiting.put_nowait(None)
            except queue.Full:
                pass
            with self.writing:
                self.devices.close()        # the kernel lets go of keys that are still down
        self.log("Remote control: session closed")


def read_token():
    try:
        with open(TOKEN_PATH, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def save_token(token):
    """A token works once: each start gives the next one."""
    try:
        if not token:
            os.unlink(TOKEN_PATH)
            return
        os.makedirs(os.path.dirname(TOKEN_PATH), exist_ok=True)
        fd = os.open(TOKEN_PATH, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(token)
    except OSError:
        pass


class Cast:
    """One screen-sharing session with the desktop's portal, on a connection of its own."""

    def __init__(self, log):
        self.log = log
        self.answered = threading.Event()
        self.error = None
        self.ask_again_at = 0.0
        self.over = False           # ended by the desktop or by us
        self.node = self.handle = None
        self.size = (1920, 1080)
        self.bus = Gio.DBusConnection.new_for_address_sync(
            Gio.dbus_address_get_for_bus_sync(Gio.BusType.SESSION, None),
            Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION, None, None)
        threading.Thread(target=self._run, name="screen-portal", daemon=True).start()

    def _run(self):
        try:
            self._start()
        except (GLib.Error, RuntimeError, KeyError, IndexError) as error:
            self._fail(getattr(error, "message", None) or str(error))
            self.stop()
        self.answered.set()

    def _fail(self, why):
        self.ask_again_at = time.monotonic() + ASK_AGAIN_S
        self.error = why

    def _stopped_there(self):
        """The person ended the sharing on the computer: ask before showing the screen again."""
        if not self.over:
            save_token("")
            self._fail("Sharing the screen was stopped on the computer")
            self.over = True

    def _call(self, iface, method, args):
        return self.bus.call_sync(*PORTAL, iface, method, args, None, 0, 25_000, None).unpack()

    def _ask(self, method, kinds, args, options, wait_s=25):
        """A portal request: its answer comes later, as a signal."""
        token = "phonelink" + secrets.token_hex(8)
        sender = self.bus.get_unique_name()[1:].replace(".", "_")
        answer, came = [], threading.Event()

        def on_response(_c, _s, _p, _i, _n, params):
            answer.extend(params.unpack())
            came.set()
        sub = self.bus.signal_subscribe(PORTAL[0], REQUEST, "Response", f"{PORTAL[1]}/request/{sender}/{token}",
                                        None, 0, on_response)
        try:
            self._call(CAST, method, GLib.Variant(kinds, (*args, {**options, "handle_token": GLib.Variant("s", token)})))
            until = time.monotonic() + wait_s
            while not came.wait(0.5) and time.monotonic() < until:
                if self.over:
                    raise RuntimeError("The phone left")
            if not came.is_set():
                raise RuntimeError("Nobody answered the question about sharing the screen on the computer. "
                                   "Open Screen again and click Share there.")
        finally:
            self.bus.signal_unsubscribe(sub)
        code, results = answer
        if code == 1:
            raise RuntimeError("Sharing the screen was declined on the computer")
        if code:
            raise RuntimeError("The computer's desktop couldn't share its screen")
        return results

    def _start(self):
        try:        # so that the question names PhoneLink, and the permission is kept for it
            self._call("org.freedesktop.host.portal.Registry", "Register", GLib.Variant("(sa{sv})", (APP_ID, {})))
        except GLib.Error:
            pass
        self.handle = self._ask("CreateSession", "(a{sv})", (), {
            "session_handle_token": GLib.Variant("s", "phonelink" + secrets.token_hex(8))})["session_handle"]
        self.bus.signal_subscribe(PORTAL[0], "org.freedesktop.portal.Session", "Closed", self.handle, None, 0,
                                  lambda *_: self._stopped_there())
        options = {"types": GLib.Variant("u", 1), "multiple": GLib.Variant("b", False),
                   "cursor_mode": GLib.Variant("u", 2), "persist_mode": GLib.Variant("u", 2)}
        token = read_token()
        if token:
            options["restore_token"] = GLib.Variant("s", token)
        self._ask("SelectSources", "(oa{sv})", (self.handle,), options)
        started = self._ask("Start", "(osa{sv})", (self.handle, ""), {}, ANSWER_S)
        save_token(started.get("restore_token", ""))
        self.node, about = started["streams"][0]
        self.size = tuple(about.get("size") or self.size)
        self.log(f"Screen: the desktop shares it ({self.size[0]}×{self.size[1]})")

    def open(self):
        """A PipeWire connection that may see only this picture. pipewiresrc closes the fd."""
        _reply, fds = self.bus.call_with_unix_fd_list_sync(
            *PORTAL, CAST, "OpenPipeWireRemote", GLib.Variant("(oa{sv})", (self.handle, {})),
            GLib.VariantType("(h)"), 0, 5000, None, None)
        return fds.get(0)

    def stop(self):
        self.over = True
        try:
            if self.handle:
                self.bus.call_sync(PORTAL[0], self.handle, "org.freedesktop.portal.Session", "Close",
                                   None, None, 0, 2000, None)
            self.bus.close_sync(None)
        except GLib.Error:
            pass
