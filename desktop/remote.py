"""
Control this computer from the phone, the way KDE Connect and Chrome Remote
Desktop do.

  Bluetooth (always on)   "input"   touchpad, mouse buttons, scrolling, keys
                                    and typed text
                          "remote"  media (MPRIS), volume, sound delay, brightness, screen off/on, lock,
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
"""

import fcntl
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

try:
    gi.require_version("Gst", "1.0")
    from gi.repository import Gst
    Gst.init(None)
except (ValueError, ImportError):
    Gst = None

RD = "org.gnome.Mutter.RemoteDesktop"
SC = "org.gnome.Mutter.ScreenCast"
PROPS = "org.freedesktop.DBus.Properties"
IDLE_CLOSE_S = 180
TOKEN_TTL_S = 15 * 60
MAX_DELAY_MS = 15000
F_SETPIPE_SZ = 1031
DELAY_SINK, DELAY_OUT = "phonelink_delay", "phonelink_delay_out"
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


def _v(fmt, *args):
    return GLib.Variant(fmt, args)


class MutterSession:
    """One remote-desktop session, with a screen-cast stream of the main monitor
    (needed for absolute pointer moves and for watching the screen)."""

    def __init__(self, bus, log):
        self.bus = bus
        self.log = log
        self.closed = False
        self.node = None
        self.size = (1920, 1080)
        added = threading.Event()

        (self.rd,) = self._call(RD, "/org/gnome/Mutter/RemoteDesktop", RD, "CreateSession", None, "(o)")
        sid = self._call(RD, self.rd, PROPS, "Get", _v("(ss)", RD + ".Session", "SessionId"))[0]
        (sc,) = self._call(SC, "/org/gnome/Mutter/ScreenCast", SC, "CreateSession",
                           GLib.Variant("(a{sv})", ({"remote-desktop-session-id": GLib.Variant("s", sid)},)), "(o)")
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
        try:
            p = self._call(SC, self.stream, PROPS, "Get", _v("(ss)", SC + ".Stream", "Parameters"))[0]
            if "size" in p:
                self.size = tuple(p["size"])
        except GLib.Error:
            pass
        self.log(f"Remote control: session open ({self.size[0]}×{self.size[1]})")

    def _call(self, dest, path, iface, method, args=None, rtype=None):
        return self.bus.call_sync(dest, path, iface, method, args,
                                  GLib.VariantType(rtype) if rtype else None, 0, 5000, None).unpack()

    def input(self, method, args):
        self.bus.call_sync(RD, self.rd, RD + ".Session", method, args, None, 0, 2000, None)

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


class DelayLine:
    """Records the virtual speaker and plays it into the real one `ms` later.

    A FIFO of raw audio starts with `ms` of silence; one thread fills it from
    pw-record, another empties it into pw-play at the sound card's pace, so
    what comes out is what went in, `ms` ago. Changing the delay pads the FIFO
    with silence or skips ahead: no restart, no gap in the routing. The two
    sides can run on slightly different clocks, so the level is nudged back
    to target when it drifts.
    """

    RATE, CHANNELS, WIDTH = 48000, 2, 2           # s16 stereo
    FRAME = CHANNELS * WIDTH
    CHUNK = RATE // 50 * FRAME                    # 20 ms
    DRIFT = RATE // 20 * FRAME                    # 50 ms
    OVERHEAD_MS = 65                              # recording + playback buffers (measured), taken off the FIFO

    def __init__(self, source_sink, real_sink, ms, log):
        self.log = log
        self.lock = threading.Lock()
        self.fifo = bytearray(self._bytes(ms))
        self.ms = ms
        self.stopped = False
        fmt = ["--rate", str(self.RATE), "--channels", str(self.CHANNELS), "--format", "s16"]
        self.rec = subprocess.Popen(
            ["pw-record", "-P", "{ stream.capture.sink=true node.name=phonelink_delay_in }",
             "--target", source_sink, *fmt, "-"],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self.play = subprocess.Popen(
            ["pw-play", "-P", f"{{ node.name={DELAY_OUT} node.dont-reconnect=true }}", "--latency", "20ms",
             "--target", real_sink, *fmt, "-"],
            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for pipe in (self.rec.stdout, self.play.stdin):
            try:  # small pipes: what sits in them is delay we don't control
                fcntl.fcntl(pipe.fileno(), F_SETPIPE_SZ, 4096)
            except OSError:
                pass
        threading.Thread(target=self._read, name="delay-in", daemon=True).start()
        threading.Thread(target=self._write, name="delay-out", daemon=True).start()

    def _bytes(self, ms):
        return self.RATE * max(0, ms - self.OVERHEAD_MS) // 1000 * self.FRAME

    def alive(self):
        return not self.stopped and self.rec.poll() is None and self.play.poll() is None

    def set_ms(self, ms):
        with self.lock:
            diff = self._bytes(ms) - self._bytes(self.ms)
            if diff > 0:
                self.fifo[0:0] = bytes(diff)       # play silence first: everything after comes later
            elif diff < 0:
                del self.fifo[:-diff]              # skip ahead
            self.ms = ms

    def _read(self):
        while not self.stopped:
            data = self.rec.stdout.read1(self.CHUNK) if hasattr(self.rec.stdout, "read1") else self.rec.stdout.read(self.CHUNK)
            if not data:
                break
            with self.lock:
                self.fifo += data
                over = len(self.fifo) - self._bytes(self.ms)
                if over > self.DRIFT:              # the speaker's clock is slower: catch up
                    del self.fifo[:over - over % self.FRAME]
        self.stopped = True

    def _write(self):
        while not self.stopped:
            with self.lock:
                short = self._bytes(self.ms) - len(self.fifo)
                if short > self.DRIFT:             # the speaker's clock is faster: hold back a little
                    self.fifo[0:0] = bytes(short - short % self.FRAME)
                n = min(self.CHUNK, len(self.fifo))
                n -= n % self.FRAME
                chunk = bytes(self.fifo[:n]) if n else bytes(self.CHUNK)
                del self.fifo[:n]
            try:
                self.play.stdin.write(chunk)
                self.play.stdin.flush()
            except (OSError, ValueError):
                break
        self.stopped = True

    def stop(self):
        self.stopped = True
        for p in (self.rec, self.play):
            p.terminate()
        for p in (self.rec, self.play):
            try:
                p.wait(3)
            except subprocess.TimeoutExpired:
                p.kill()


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
        self.tokens = {}                    # screen token → expiry
        self.tokens_changed = threading.Condition()
        self.delay_lock = threading.RLock()
        self.screen_off = False             # we turned the display off ("Screen off" on the phone)
        self.delay = None                   # DelayLine holding the sound back, while the delay is on
        self.delay_module = None            # the virtual speaker apps play into meanwhile
        self.delay_real = None              # the speakers it plays into
        self.work = ThreadPoolExecutor(max_workers=1, thread_name_prefix="remote-cmd")
        self.phone_name = None              # for the phone-screen window's title
        self.mirror_proc = None
        try:
            self._clean_up_delay()
        except (OSError, subprocess.SubprocessError) as e:
            log(f"Sound delay clean-up: {e}")
        threading.Thread(target=self._idle_watch, name="remote-idle", daemon=True).start()

    def shutdown(self):
        """The receiver is stopping: sound back on the speakers, control session closed."""
        with self.delay_lock:
            if self.delay:
                self._stop_delay()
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
                self.session = MutterSession(self.bus, self.log)
            self.last_input = time.time()
            return self.session

    def _idle_watch(self):
        while True:
            time.sleep(15)
            with self.lock:
                s = self.session
                if s and (s.closed or (not self.viewers and time.time() - self.last_input > IDLE_CLOSE_S)):
                    s.stop()
                    self.session = None

    # -------------------------------------------------------------- input --
    def on_input(self, msg):
        """Pointer and keyboard from the phone (called on the Bluetooth thread: keep it quick)."""
        if self.screen_off:  # GNOME doesn't wake the screen for remote input: do it here
            self.screen_off = False
            try:
                self._display_power(0)
            except GLib.Error:
                pass
        try:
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
            elif e == "key":
                self._key(s, msg.get("key"), msg.get("mods") or [])
            elif e == "text":
                self._type(s, str(msg.get("text") or "")[:2000])
        except (GLib.Error, ValueError, TypeError) as err:
            self.log(f"Remote input: {err}")
            with self.lock:
                if self.session and "not found" in str(err).lower():
                    self.session.closed = True  # recreate next time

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
        if all(c in "\n\t" or 0x20 <= ord(c) <= 0x7E for c in text):
            for c in text:
                sym = KEYSYMS["Return"] if c == "\n" else KEYSYMS["Tab"] if c == "\t" else ord(c)
                self._keysym(s, sym, True)
                self._keysym(s, sym, False)
            return
        # Letters the keyboard layout can't type (accents, other scripts, emoji): paste them.
        self.set_clipboard(text)
        time.sleep(0.15)
        self._key(s, "v", ["Control"])

    # ----------------------------------------------------------- commands --
    def on_command(self, msg):
        """Everything else from the phone, off the Bluetooth thread (some of it is slow)."""
        self.work.submit(self._command, msg)

    def _command(self, msg):
        cmd, action = msg.get("cmd"), msg.get("action")
        try:
            if cmd == "screen":
                self._allow_screen(msg.get("token"))
                return
            if cmd == "media":
                self._media(action, msg)
            elif cmd == "volume":
                self._volume(action, msg.get("value"))
            elif cmd == "brightness":
                self._brightness(action, msg.get("value"))
            elif cmd == "audio_delay":
                self._audio_delay(action, msg.get("value"))
            elif cmd == "power":
                self._power(action)
                if action != "screen_toggle":
                    return
            elif cmd == "run":
                self._run(msg.get("index"), msg.get("name"))
            elif cmd != "status":
                return
            if cmd in ("media", "volume", "brightness", "audio_delay", "power"):
                time.sleep(0.25)  # let the player / mixer catch up before reporting
            self.send({"type": "remote_status", **self.status()})
        except (GLib.Error, OSError, ValueError, TypeError, subprocess.SubprocessError) as e:
            self.log(f"Remote {cmd} {action or ''}: {e}")

    def status(self):
        delay = self._delay_status() if shutil.which("pw-record") else None
        vol, muted = self._get_volume()
        return {"volume": vol, "muted": muted, "brightness": self._get_brightness(),
                "audio_delay": delay,
                "battery": self._battery(), "player": self._player_status(),
                "commands": [c["name"] for c in self._commands()],
                "screen": Gst is not None, "display_on": self._display_is_on()}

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
        """The speakers/headphones themselves, never our own delay output in front of them."""
        if self.delay_real:
            return self.delay_real
        default = self._pactl("get-default-sink").stdout.strip()
        if not default.startswith("phonelink_"):
            return default
        for x in self._sinks():
            if not x.get("name", "").startswith("phonelink_"):
                return x["name"]
        return default

    def _clean_up_delay(self):
        """A delay left behind by an earlier run (crash, older version): put the sound back on the speakers."""
        if not shutil.which("pactl"):
            return
        real = self._real_sink()
        if self._pactl("get-default-sink").stdout.strip().startswith("phonelink_"):
            self._pactl("set-default-sink", real)
        self._move_streams(real)
        for line in self._pactl("list", "short", "modules").stdout.splitlines():
            parts = line.split("\t")
            if len(parts) > 2 and parts[1] == "module-null-sink" and f"sink_name={DELAY_SINK}" in parts[2]:
                self._pactl("unload-module", parts[0])

    def _get_volume(self):
        if not shutil.which("pactl"):
            return None, False
        sink = self._real_sink()
        vol = re.search(r"(\d+)%", self._pactl("get-sink-volume", sink).stdout)
        muted = "yes" in self._pactl("get-sink-mute", sink).stdout
        return (round(int(vol.group(1)) / 100, 2) if vol else None), muted

    def _volume(self, action, value):
        if not shutil.which("pactl"):
            raise OSError("pactl isn't installed")
        sink = self._real_sink()
        if action == "mute":
            self._pactl("set-sink-mute", sink, "toggle")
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
        self._pactl("set-sink-volume", sink, f"{round(min(max(target, 0.0), 1.0) * 100)}%")
        if target > current or action == "set":
            self._pactl("set-sink-mute", sink, "0")

    # audio delay (lip-sync) ------------------------------------------------
    # Sound can't be played earlier than an app makes it, but it can be held back:
    # a silent virtual speaker becomes the default output, every app's sound is
    # moved there, and a DelayLine plays it into the real speakers DELAY later.
    # That lines the sound up with a picture that runs late (the screen on the
    # phone, a TV, a projector). It ends with the receiver, putting sound back.
    def _sinks(self):
        try:
            return json.loads(self._pactl("-f", "json", "list", "sinks").stdout or "[]")
        except ValueError:
            return []

    def _sink_label(self, name):
        for x in self._sinks():
            if x.get("name") == name:
                return (x.get("properties") or {}).get("device.description") or x.get("description") or name
        return "Speakers"

    def _move_streams(self, sink):
        try:
            inputs = json.loads(self._pactl("-f", "json", "list", "sink-inputs").stdout or "[]")
        except ValueError:
            return
        for i in inputs:
            name = (i.get("properties") or {}).get("node.name") or ""
            if name.startswith(("phonelink_", "tvcast_")):
                continue  # delay lines' own outputs (ours, TV Cast's) stay on the speakers
            self._pactl("move-sink-input", str(i["index"]), sink)

    def _delay_status(self):
        with self.delay_lock:
            d = self.delay
            if d and (not d.alive() or self._pactl("get-default-sink").stdout.strip() != DELAY_SINK):
                self._stop_delay()  # it died, or the user picked other speakers: sound goes direct
            return {"ms": self.delay.ms if self.delay else 0, "max_ms": MAX_DELAY_MS,
                    "output": self._sink_label(self._real_sink())}

    def _audio_delay(self, action, value):
        if not (shutil.which("pw-record") and shutil.which("pw-play")):
            raise OSError("PipeWire's pw-record / pw-play aren't installed")
        with self.delay_lock:
            ms = self.delay.ms if self.delay else 0
            if action == "up":
                ms += 50
            elif action == "down":
                ms -= 50
            elif action == "set":
                ms = int(float(value))
            elif action == "reset":
                ms = 0
            else:
                return
            ms = min(max(ms, 0), MAX_DELAY_MS)
            real = self._real_sink()
            if ms == 0:
                self._stop_delay()
            elif self.delay:
                self.delay.set_ms(ms)  # no restart: pads or skips to the new delay
            else:
                self._start_delay(real, ms)
            self.log(f"Remote control: sound delay on {self._sink_label(real)} → {ms} ms")

    def _start_delay(self, real, ms):
        label = self._sink_label(real).replace('"', "'")
        r = self._pactl("load-module", "module-null-sink", f"sink_name={DELAY_SINK}",
                        f'sink_properties=device.description="{label} (PhoneLink delay)"')
        module = r.stdout.strip()
        if not module.isdigit():
            raise OSError(f"couldn't make the delay output: {r.stderr.strip()}")
        for _ in range(30):
            if any(x.get("name") == DELAY_SINK for x in self._sinks()):
                break
            time.sleep(0.1)
        try:
            self.delay = DelayLine(DELAY_SINK, real, ms, self.log)
        except OSError:
            self._pactl("unload-module", module)
            raise
        self.delay_module, self.delay_real = module, real
        self._pactl("set-default-sink", DELAY_SINK)
        self._move_streams(DELAY_SINK)

    def _stop_delay(self):
        # only put the sound back if it is still ours: if the user picked other speakers or
        # another app (TV Cast) took the sound meanwhile, leave it where it is
        if self.delay_real and self._pactl("get-default-sink").stdout.strip() == DELAY_SINK:
            self._pactl("set-default-sink", self.delay_real)
            self._move_streams(self.delay_real)
        if self.delay:
            self.delay.stop()
        if self.delay_module:
            self._pactl("unload-module", self.delay_module)
        self.delay, self.delay_module, self.delay_real = None, None, None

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

    # power ---------------------------------------------------------------
    def _power(self, action):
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
            try:
                self.bus.call_sync("org.gnome.ScreenSaver", "/org/gnome/ScreenSaver", "org.gnome.ScreenSaver",
                                   "Lock", None, None, 0, 3000, None)
            except GLib.Error:
                subprocess.run(["loginctl", "lock-sessions"], timeout=5, check=False)
        elif action == "logout":
            self.bus.call_sync("org.gnome.SessionManager", "/org/gnome/SessionManager",
                               "org.gnome.SessionManager", "Logout", _v("(u)", 1), None, 0, 5000, None)
        elif action in ("suspend", "poweroff", "reboot"):
            method = {"suspend": "Suspend", "poweroff": "PowerOff", "reboot": "Reboot"}[action]
            self.system.call_sync("org.freedesktop.login1", "/org/freedesktop/login1",
                                  "org.freedesktop.login1.Manager", method, _v("(b)", False), None, 0, 5000, None)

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
    def _allow_screen(self, token):
        if not isinstance(token, str) or len(token) < 32:
            return
        with self.tokens_changed:
            now = time.time()
            self.tokens = {t: exp for t, exp in self.tokens.items() if exp > now}
            self.tokens[token] = now + TOKEN_TTL_S
            self.tokens_changed.notify_all()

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
        if Gst is None:
            return self._refuse(h, 503, "GStreamer isn't installed on the computer")
        try:
            width = min(max(int(q.get("w", 1280)), 320), 2560)
            quality = min(max(int(q.get("q", 60)), 20), 90)
            fps = min(max(int(q.get("fps", 20)), 2), 30)
        except ValueError:
            return self._refuse(h, 400, "Bad parameters")
        try:
            s = self._session()
        except GLib.Error as e:
            return self._refuse(h, 503, f"Can't capture the screen: {e.message}")
        width -= width % 2
        pipe = Gst.parse_launch(
            # Mutter caps the frame rate itself (max-framerate); videorate would abort on
            # PipeWire's duration-less buffers and take the whole receiver down with it.
            f"pipewiresrc path={s.node} always-copy=true keepalive-time=1000 "
            f"! video/x-raw,max-framerate={fps}/1 ! videoconvert ! videoscale "
            f"! video/x-raw,width={width},pixel-aspect-ratio=1/1 ! jpegenc quality={quality} "
            f"! appsink name=out max-buffers=1 drop=true sync=false")
        sink = pipe.get_by_name("out")
        with self.lock:
            self.viewers += 1
            self.viewer_gen += 1
            gen = self.viewer_gen
        self.log(f"Screen: {ip} is watching ({width}px, {fps} fps)")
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
                h.connection.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 192 * 1024)
            except OSError:
                pass
            pipe.set_state(Gst.State.PLAYING)
            gap, next_at = 1.0 / fps, 0.0
            while gen == self.viewer_gen and not s.closed:
                wait = next_at - time.monotonic()
                if wait > 0:
                    time.sleep(wait)  # at most fps frames a second, always the newest one
                sample = sink.emit("try-pull-sample", Gst.SECOND)
                if not sample:
                    h.wfile.write(struct.pack(">Iq", 0, int(time.time() * 1000)))  # still here
                    continue
                buf = sample.get_buffer()
                data = buf.extract_dup(0, buf.get_size())
                h.wfile.write(struct.pack(">Iq", len(data), int(time.time() * 1000)) + data)
                next_at = time.monotonic() + gap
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
            self.log(f"Screen: {ip} stopped watching ({frames} frames)")

    # ------------------------------------------------- the phone's screen --
    def request_mirror(self):
        """"Phone screen" in the PhoneLink window: ask the phone to share its screen."""
        if not self.send({"type": "mirror_request"}):
            raise RuntimeError("Your phone isn't connected. Open PhoneLink on the phone.")

    def serve_mirror(self, h, q, ip):
        """POST /mirror: the phone's screen (H.264 packets) into a window (phone_screen.py).

        Clicks and keys from the window go back to the phone over Bluetooth. Closing the
        window hangs up; the phone then stops sharing."""
        h.close_connection = True  # the body is an endless stream, never a next request
        if not self._token_ok(q.get("token")):
            return self._refuse(h, 403, "Not allowed")
        with self.lock:
            old = getattr(self, "mirror_proc", None)
        if old and old.poll() is None:
            old.terminate()  # a new share replaces the old window
        viewer = os.path.join(os.path.dirname(os.path.abspath(__file__)), "phone_screen.py")
        try:
            proc = subprocess.Popen([sys.executable, viewer, self.phone_name or "Phone"],
                                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, start_new_session=True)
        except OSError as e:
            return self._refuse(h, 503, f"Can't open the window: {e}")
        with self.lock:
            self.mirror_proc = proc
        self.log(f"Phone screen: {ip} is sharing")
        h.close_connection = True
        h.send_response(200)
        h.send_header("Content-Type", "text/plain")
        h.end_headers()
        h.wfile.flush()
        try:
            h.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError:
            pass

        def clicks():
            for line in proc.stdout:
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                if isinstance(ev, dict) and isinstance(ev.get("e"), str):
                    self.send({**ev, "type": "phone_input"})
            # window closed: hang up so the phone stops sharing
            try:
                h.connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

        threading.Thread(target=clicks, name="mirror-input", daemon=True).start()
        total, last_touch = 0, time.time()
        try:
            while True:
                chunk = h.rfile.read1(256 * 1024)
                if not chunk:
                    break
                proc.stdin.write(chunk)
                proc.stdin.flush()
                total += len(chunk)
                if time.time() - last_touch > 10:  # keeps Wi-Fi Direct up while sharing
                    self.touch()
                    last_touch = time.time()
        except (OSError, ValueError):
            pass  # the phone stopped, or the window was closed
        finally:
            try:
                proc.stdin.close()  # the window says the phone stopped, then closes
            except OSError:
                pass
            self.log(f"Phone screen: {ip} stopped sharing ({total / 1e6:.2f} MB)")

    @staticmethod
    def _refuse(h, code, message):
        data = json.dumps({"message": message}).encode()
        h.send_response(code)
        h.send_header("Content-Type", "application/json")
        h.send_header("Content-Length", str(len(data)))
        h.end_headers()
        h.wfile.write(data)
