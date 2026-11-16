#!/usr/bin/env python3
"""
The phone's screen in a window, and the phone used from it.

Started by the receiver (remote.py, serve_mirror) when the phone shares its
screen. The stream arrives on stdin as packets of
[4-byte length][1-byte kind][payload]  (see MirrorService.java):
  0  JSON {"w", "h", "control"}    1  H.264 parameter sets
  2  one H.264 frame               3  keep-alive
and is decoded with GStreamer (Intel hardware decoder if there is one).

What you do in the window goes out on stdout as one JSON object per line; the
receiver sends each to the phone over Bluetooth:
  click / drag / hold     {"e": "stroke", "pts": [[x, y, ms], …]}  (x, y from 0 to 1)
  wheel                   {"e": "scroll", "x", "y", "dx", "dy"}
  right-click, Esc        {"e": "back"}
  buttons                 {"e": "home" | "recents" | "notifications"}
  typing                  {"e": "text", "text"} / {"e": "key", "key"}
Closing the window ends the sharing (the receiver hangs up on the phone).
"""

import json
import os
import struct
import sys
import threading
import time

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Gst", "1.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gst, Gtk  # noqa: E402

Gst.init(None)

# Each picture is shown the moment it's decoded: "flexible" stops the hardware decoder
# holding frames back (it would wait for up to 16 when the phone screen is still).
DECODERS = (("vah264dec", "vah264dec compliance=flexible"),
            ("avdec_h264", "avdec_h264 thread-type=slice max-threads=4"),
            ("openh264dec", "openh264dec"))
SCROLL_FLUSH_MS = 60
LOG_PATH = os.path.expanduser("~/.cache/phone-notify/phone_screen.log")
_log_file = None


def log(msg):
    """A short log for when the picture doesn't come (one file, rewritten each time)."""
    global _log_file
    try:
        if _log_file is None:
            os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
            _log_file = open(LOG_PATH, "w", encoding="utf-8")
        _log_file.write(f"{time.strftime('%H:%M:%S')} {msg}\n")
        _log_file.flush()
    except OSError:
        pass


def send(obj):
    try:
        sys.stdout.write(json.dumps(obj) + "\n")
        sys.stdout.flush()
    except (BrokenPipeError, ValueError):
        pass


class Decoder:
    """H.264 in, RGBA pictures out (newest only), on GStreamer's threads.

    If a decoder fails on the phone's stream, the next one takes over from the
    following keyframe (the phone puts its parameter sets before every one)."""

    def __init__(self, on_frame):
        self.on_frame = on_frame
        self.pipe = None
        self.frames = 0
        self.config = None          # the last parameter sets, to restart a decoder with
        self.lock = threading.Lock()
        self.choices = [d for d in DECODERS if Gst.ElementFactory.find(d[0]) is not None]
        if not self._next():
            raise RuntimeError("No H.264 decoder (install gstreamer1.0-libav)")

    def _next(self):
        old, self.pipe = self.pipe, None
        if old is not None:
            old.set_state(Gst.State.NULL)
        while self.choices:
            name, desc = self.choices.pop(0)
            try:
                pipe = Gst.parse_launch(
                    "appsrc name=src is-live=true do-timestamp=true format=time "
                    "caps=video/x-h264,stream-format=byte-stream,alignment=au "
                    f"! h264parse ! {desc} ! videoconvert ! video/x-raw,format=RGBA "
                    "! appsink name=out sync=false max-buffers=1 drop=true emit-signals=true")
            except GLib.Error as e:
                log(f"{name}: {e.message}")
                continue
            pipe.get_by_name("out").connect("new-sample", self._sample)
            bus = pipe.get_bus()
            bus.add_signal_watch()
            bus.connect("message::error", self._error)
            if pipe.set_state(Gst.State.PLAYING) == Gst.StateChangeReturn.FAILURE:
                pipe.set_state(Gst.State.NULL)
                log(f"{name}: won't start")
                continue
            self.name, self.src, self.pipe = name, pipe.get_by_name("src"), pipe
            log(f"decoder: {name}")
            if self.config:
                self.src.emit("push-buffer", Gst.Buffer.new_wrapped(self.config))
            return True
        return False

    def _error(self, bus, msg):
        err, dbg = msg.parse_error()
        log(f"{self.name} error: {err.message} ({dbg})")
        with self.lock:
            if bus is self.pipe.get_bus() and not self._next():
                log("no decoder left")

    def push(self, data, config=False):
        if config:
            self.config = data
        with self.lock:
            if self.pipe is not None:
                self.src.emit("push-buffer", Gst.Buffer.new_wrapped(data))

    def _sample(self, sink):
        sample = sink.emit("pull-sample")
        if sample:
            s = sample.get_caps().get_structure(0)
            w, h = s.get_value("width"), s.get_value("height")
            buf = sample.get_buffer()
            data = buf.extract_dup(0, buf.get_size())
            self.frames += 1
            if self.frames == 1:
                log(f"first picture {w}x{h}")
            self.on_frame(w, h, data)
        return Gst.FlowReturn.OK

    def stop(self):
        if self.pipe is not None:
            self.pipe.set_state(Gst.State.NULL)


class Window(Adw.ApplicationWindow):
    def __init__(self, app, name):
        super().__init__(application=app, title=f"{name} screen")
        self.size = None            # the phone picture (w, h) as last decoded
        self.control = True
        self.ended = False
        self.stroke = None          # [[x, y, ms]], press time
        self.scroll = [0.0, 0.0, 0.5, 0.5]
        self.scroll_pending = False
        self.pending = None
        self.lock = threading.Lock()

        header = Adw.HeaderBar()
        for icon, tip, ev in (("go-previous-symbolic", "Back (right-click, Esc)", "back"),
                              ("go-home-symbolic", "Home", "home"),
                              ("view-app-grid-symbolic", "Recent apps", "recents")):
            b = Gtk.Button(icon_name=icon, tooltip_text=tip)
            b.connect("clicked", lambda _b, e=ev: send({"e": e}))
            header.pack_start(b)
        bell = Gtk.Button(icon_name="preferences-system-notifications-symbolic", tooltip_text="Notifications")
        bell.connect("clicked", lambda _b: send({"e": "notifications"}))
        header.pack_end(bell)

        self.picture = Gtk.Picture(content_fit=Gtk.ContentFit.CONTAIN, can_shrink=True,
                                   hexpand=True, vexpand=True, focusable=True)
        self.status = Gtk.Label(label="Waiting for the picture…", css_classes=["title-3"],
                                wrap=True, justify=Gtk.Justification.CENTER)
        self.banner = Adw.Banner(title="To click and type here, turn on “PhoneLink: control from computer” "
                                       "in the phone's Settings › Accessibility")
        overlay = Gtk.Overlay(child=self.picture)
        overlay.add_overlay(self.status)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.append(header)
        box.append(self.banner)
        box.append(overlay)
        self.set_content(box)
        self.set_default_size(420, 860)

        drag = Gtk.GestureDrag(button=Gdk.BUTTON_PRIMARY)
        drag.connect("drag-begin", self._drag_begin)
        drag.connect("drag-update", self._drag_update)
        drag.connect("drag-end", self._drag_end)
        self.picture.add_controller(drag)
        right = Gtk.GestureClick(button=Gdk.BUTTON_SECONDARY)
        right.connect("pressed", lambda *_: send({"e": "back"}))
        self.picture.add_controller(right)
        middle = Gtk.GestureClick(button=Gdk.BUTTON_MIDDLE)
        middle.connect("pressed", lambda *_: send({"e": "home"}))
        self.picture.add_controller(middle)
        sc = Gtk.EventControllerScroll(flags=Gtk.EventControllerScrollFlags.BOTH_AXES)
        sc.connect("scroll", self._scrolled)
        self.picture.add_controller(sc)
        self.motion = Gtk.EventControllerMotion()
        self.picture.add_controller(self.motion)
        self.pointer = (0.5, 0.5)
        self.motion.connect("motion", lambda _c, x, y: setattr(self, "pointer", (x, y)))
        keys = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self._key)
        self.add_controller(keys)

    # ------------------------------------------------------------ picture --
    def frame(self, w, h, data):
        """From GStreamer's thread: keep the newest, draw it on the GTK thread."""
        with self.lock:
            first = self.pending is None
            self.pending = (w, h, data)
        if first:
            GLib.idle_add(self._draw)

    def _draw(self):
        with self.lock:
            p, self.pending = self.pending, None
        if not p:
            return False
        w, h, data = p
        tex = Gdk.MemoryTexture.new(w, h, Gdk.MemoryFormat.R8G8B8A8, GLib.Bytes.new(data), w * 4)
        self.picture.set_paintable(tex)
        if self.size != (w, h):
            if self.size is None or (self.size[0] > self.size[1]) != (w > h):
                self._fit_window(w, h)
            self.size = (w, h)
        self.status.set_visible(False)
        return False

    def _fit_window(self, w, h):
        """Size the window to the phone picture: about 85% of the screen's height."""
        mon = None
        surf = self.get_surface()
        disp = Gdk.Display.get_default()
        if surf is not None:
            mon = disp.get_monitor_at_surface(surf)
        if mon is None and disp.get_monitors().get_n_items():
            mon = disp.get_monitors().get_item(0)
        geo = mon.get_geometry() if mon else None
        sw, sh = (geo.width, geo.height) if geo else (1920, 1080)
        if h >= w:
            ph = int(sh * 0.82)
            pw = int(ph * w / h)
        else:
            pw = int(sw * 0.7)
            ph = int(pw * h / w)
        if not self.is_maximized():
            self.set_default_size(pw, ph + 47)

    def info(self, msg):
        self.control = bool(msg.get("control"))
        self.banner.set_revealed(not self.control)

    def ended_by_phone(self, why):
        if self.ended:
            return
        self.ended = True
        self.status.set_label(why)
        self.status.set_visible(True)
        self.picture.set_opacity(0.35)
        GLib.timeout_add_seconds(3, self.close)

    # ------------------------------------------------------------- input --
    def _to_phone(self, x, y):
        """Window point → (0..1, 0..1) on the phone screen, or None outside the picture."""
        if not self.size:
            return None
        aw, ah = self.picture.get_width(), self.picture.get_height()
        pw, ph = self.size
        scale = min(aw / pw, ah / ph)
        dw, dh = pw * scale, ph * scale
        ox, oy = (aw - dw) / 2, (ah - dh) / 2
        nx, ny = (x - ox) / dw, (y - oy) / dh
        return min(max(nx, 0.0), 1.0), min(max(ny, 0.0), 1.0), (0 <= nx <= 1 and 0 <= ny <= 1)

    def _drag_begin(self, g, x, y):
        self.picture.grab_focus()
        p = self._to_phone(x, y)
        if not p or not p[2]:
            self.stroke = None
            return
        self.stroke = ([[round(p[0], 4), round(p[1], 4), 0]], time.monotonic(), x, y)

    def _drag_update(self, g, dx, dy):
        if not self.stroke:
            return
        pts, t0, sx, sy = self.stroke
        p = self._to_phone(sx + dx, sy + dy)
        ms = int((time.monotonic() - t0) * 1000)
        last = pts[-1]
        if ms - last[2] >= 16 and (abs(p[0] - last[0]) > 0.002 or abs(p[1] - last[1]) > 0.002):
            pts.append([round(p[0], 4), round(p[1], 4), ms])

    def _drag_end(self, g, dx, dy):
        if not self.stroke:
            return
        pts, t0, sx, sy = self.stroke
        self.stroke = None
        p = self._to_phone(sx + dx, sy + dy)
        ms = int((time.monotonic() - t0) * 1000)
        if len(pts) > 1 or ms >= 400:      # a drag, or a press held long enough to be a long-press
            pts.append([round(p[0], 4), round(p[1], 4), max(ms, pts[-1][2] + 1)])
        else:
            pts[0][2] = 0
            pts.append([pts[0][0], pts[0][1], 60])   # a tap
        if len(pts) > 60:                   # keep the message small: every nth point
            step = len(pts) / 60
            pts = [pts[int(i * step)] for i in range(60)] + [pts[-1]]
        send({"e": "stroke", "pts": pts})

    def _scrolled(self, c, dx, dy):
        unit = c.get_unit()
        k = 1.0 if unit == Gdk.ScrollUnit.WHEEL else 1 / 40   # touchpad: pixels
        p = self._to_phone(*self.pointer)
        if not p:
            return True
        self.scroll[0] += dx * k
        self.scroll[1] += dy * k
        self.scroll[2], self.scroll[3] = p[0], p[1]
        if not self.scroll_pending:
            self.scroll_pending = True
            GLib.timeout_add(SCROLL_FLUSH_MS, self._flush_scroll)
        return True

    def _flush_scroll(self):
        dx, dy, x, y = self.scroll
        self.scroll = [0.0, 0.0, x, y]
        self.scroll_pending = False
        if abs(dx) > 0.05 or abs(dy) > 0.05:
            send({"e": "scroll", "x": round(x, 4), "y": round(y, 4), "dx": round(dx, 2), "dy": round(dy, 2)})
        return False

    KEYS = {Gdk.KEY_BackSpace: "BackSpace", Gdk.KEY_Delete: "Delete", Gdk.KEY_Return: "Return",
            Gdk.KEY_KP_Enter: "Return", Gdk.KEY_Left: "Left", Gdk.KEY_Right: "Right",
            Gdk.KEY_Home: "Home", Gdk.KEY_End: "End", Gdk.KEY_Escape: "Escape"}

    def _key(self, c, keyval, keycode, state):
        ctrl = state & Gdk.ModifierType.CONTROL_MASK
        if ctrl and keyval in (Gdk.KEY_v, Gdk.KEY_V):
            self.get_clipboard().read_text_async(None, self._paste)
            return True
        if ctrl or state & Gdk.ModifierType.ALT_MASK:
            return False
        if keyval in self.KEYS:
            send({"e": "key", "key": self.KEYS[keyval]})
            return True
        ch = Gdk.keyval_to_unicode(keyval)
        if ch and ch >= 32:
            send({"e": "text", "text": chr(ch)})
            return True
        return False

    def _paste(self, clip, res):
        try:
            text = clip.read_text_finish(res)
        except GLib.Error:
            return
        if text:
            send({"e": "text", "text": text[:5000]})


class App(Adw.Application):
    def __init__(self, name):
        super().__init__(application_id="com.notifybridge.PhoneScreen", flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.name = name
        self.win = None

    def do_activate(self):
        if self.win:
            self.win.present()
            return
        self.win = Window(self, self.name)
        try:
            self.decoder = Decoder(self.win.frame)
        except RuntimeError as e:
            self.win.status.set_label(str(e))
            self.win.present()
            return
        self.win.connect("close-request", lambda *_: self.quit() or False)
        self.win.present()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        """stdin: the phone's stream, passed through by the receiver."""
        inp = sys.stdin.buffer
        why = "The phone stopped sharing its screen"
        counts, nbytes, shown = [0, 0, 0, 0], 0, time.monotonic()
        try:   # the first few MB as they came, for working out a picture that doesn't show
            dump = open(os.path.join(os.path.dirname(LOG_PATH), "phone_screen.bin"), "wb")
        except OSError:
            dump = None
        try:
            while True:
                if time.monotonic() - shown > 5:
                    log(f"packets info/config/frame/alive {counts}, {nbytes / 1e6:.2f} MB, "
                        f"pictures {self.decoder.frames}")
                    shown = time.monotonic()
                head = inp.read(5)
                if len(head) < 5:
                    break
                n, kind = struct.unpack(">IB", head)
                if n > 32 << 20:
                    why = "The stream from the phone was garbled"
                    break
                data = inp.read(n) if n else b""
                if len(data) < n:
                    break
                if dump and nbytes < 6_000_000:
                    dump.write(head + data)
                    dump.flush()
                if kind < 4:
                    counts[kind] += 1
                nbytes += n
                if kind == 0:
                    msg = json.loads(data or b"{}")
                    log(f"phone says {msg}")
                    GLib.idle_add(self.win.info, msg)
                elif kind in (1, 2):
                    if counts[2] == 1 and kind == 2:
                        log(f"first frame {n} bytes, starts {data[:6].hex()}")
                    self.decoder.push(data, config=kind == 1)
        except (OSError, ValueError) as e:
            why = f"The stream from the phone stopped ({e})"
        log(f"end: {why}; packets {counts}, pictures {self.decoder.frames}")
        GLib.idle_add(self.win.ended_by_phone, why)


def main():
    name = sys.argv[1] if len(sys.argv) > 1 else "Phone"
    app = App(name)
    app.run([sys.argv[0]])
    try:
        app.decoder.stop()
    except AttributeError:
        pass


if __name__ == "__main__":
    main()
