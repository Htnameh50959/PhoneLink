#!/usr/bin/env python3
"""
The phone's screen in a window, and the phone used from it.

Started by the receiver (remote.py, serve_mirror) when the phone shares its
screen. The stream arrives on stdin as packets of
[4-byte length][1-byte kind][payload]  (see MirrorService.java):
  0  JSON {"w", "h", "control", "fps", "bitrate", "preset"}    1  H.264 parameter sets
  2  one H.264 frame               3  keep-alive
  4  JSON {"capture": phone wall-clock ms of the next frame}: latency estimate
and is decoded with GStreamer (Intel hardware decoder if there is one).

What you do in the window goes out on stdout as one JSON object per line; the
receiver sends each to the phone over Bluetooth:
  click / drag / hold     {"e": "stroke", "pts": [[x, y, ms], …]}  (x, y from 0 to 1)
  wheel                   {"e": "scroll", "x", "y", "dx", "dy"}
  right-click, Esc        {"e": "back"}
  buttons                 {"e": "home" | "recents" | "notifications"}
  typing                  {"e": "text", "text"} / {"e": "key", "key"}
Closing the window ends the sharing (the receiver hangs up on the phone).

Every two seconds the window also writes {"e": "stats", fps, kbps, width,
height, decoder, frames, dropped, recording, paused, control}; the receiver
keeps those for the suite's Mirroring page and the device window instead of
forwarding them to the phone. All values are measured here.

Quality ({"e": "quality", preset | max_short, fps, bitrate, adaptive}), rotate
({"e": "rotate"}) and keyframe requests go to the receiver, which turns them
into "mirror_config" / "rotate" / "mirror_keyframe" for this phone. Files
dropped on the window are sent to this phone.

Window tools: screenshot (PNG of the last decoded picture), recording (the
phone's own H.264 stream muxed into MP4 without re-encoding, starting at the
next keyframe), freeze picture, live statistics overlay, fullscreen (F11).
"""

import datetime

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

import theme  # noqa: E402

Gst.init(None)

# Each picture is shown the moment it's decoded: "flexible" stops the hardware decoder
# holding frames back (it would wait for up to 16 when the phone screen is still).
DECODERS = (("vah264dec", "vah264dec compliance=flexible"),
            ("avdec_h264", "avdec_h264 thread-type=slice max-threads=4"),
            ("openh264dec", "openh264dec"))
SCROLL_FLUSH_MS = 60
CHROME_PX = 47 + 60         # header bar above the picture + navigation bar below it
STATS_INTERVAL_S = 2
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


def media_dir(kind):
    """~/Pictures/PhoneLink or ~/Videos/PhoneLink (created on first use)."""
    special = GLib.UserDirectory.DIRECTORY_PICTURES if kind == "pictures" \
        else GLib.UserDirectory.DIRECTORY_VIDEOS
    base = GLib.get_user_special_dir(special) or os.path.expanduser("~")
    path = os.path.join(base, "PhoneLink")
    os.makedirs(path, exist_ok=True)
    return path


def stamp(name):
    safe = "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in name).strip("-")
    return f"{safe or 'phone'}-{datetime.datetime.now().strftime('%Y%m%d-%H%M%S')}"


class Recorder:
    """The phone's H.264 access units into an MP4 file, no re-encoding.

    Recording can only begin on a keyframe; the phone sends its parameter sets
    (packet kind 1) right before each one, so ``feed`` waits for the next kind-1
    packet and starts the file there."""

    def __init__(self, path, on_state):
        self.path = path
        self.on_state = on_state      # called on the GTK thread with ("recording"|"saved"|"failed", detail)
        self.pipe = None
        self.src = None
        self.waiting = True
        self.stopping = False
        self.lock = threading.Lock()

    def _start(self):
        pipe = Gst.parse_launch(
            "appsrc name=src is-live=true do-timestamp=true format=time "
            "caps=video/x-h264,stream-format=byte-stream,alignment=au "
            "! h264parse ! mp4mux ! filesink name=sink")
        pipe.get_by_name("sink").set_property("location", self.path)
        if pipe.set_state(Gst.State.PLAYING) == Gst.StateChangeReturn.FAILURE:
            pipe.set_state(Gst.State.NULL)
            raise RuntimeError("the recording pipeline would not start")
        self.pipe, self.src = pipe, pipe.get_by_name("src")

    def feed(self, kind, data):
        """From the reader thread, for every H.264 packet (kind 1 or 2)."""
        with self.lock:
            if self.stopping:
                return
            if self.waiting:
                if kind != 1:
                    return
                try:
                    self._start()
                except (GLib.Error, RuntimeError) as error:
                    self.stopping = True
                    GLib.idle_add(self.on_state, "failed", str(error))
                    return
                self.waiting = False
                GLib.idle_add(self.on_state, "recording", self.path)
            self.src.emit("push-buffer", Gst.Buffer.new_wrapped(data))

    def stop(self):
        """Finish the file (EOS so the MP4 index is written), off the GTK thread."""
        with self.lock:
            if self.stopping:
                return
            self.stopping = True
            pipe, src, waited = self.pipe, self.src, self.waiting

        def finish():
            if waited or pipe is None:
                GLib.idle_add(self.on_state, "failed", "no keyframe arrived, nothing was recorded")
                return
            src.emit("end-of-stream")
            message = pipe.get_bus().timed_pop_filtered(
                5 * Gst.SECOND, Gst.MessageType.EOS | Gst.MessageType.ERROR)
            pipe.set_state(Gst.State.NULL)
            if message is not None and message.type == Gst.MessageType.ERROR:
                error, _debug = message.parse_error()
                GLib.idle_add(self.on_state, "failed", error.message)
            else:
                GLib.idle_add(self.on_state, "saved", self.path)

        threading.Thread(target=finish, name="recorder-finish", daemon=True).start()


RESOLUTIONS = (("480p", 480), ("720p", 720), ("1080p", 1080), ("1440p", 1440), ("Native", 0))
FRAME_RATES = (30, 60)


class Window(Adw.ApplicationWindow):
    def __init__(self, app, name, phone=None):
        super().__init__(application=app, title=f"{name} screen")
        self.add_css_class("pl-root")
        self.name = name
        self.phone = phone or None
        self.stream_info = {}       # the phone's last kind-0 info (size, fps, bitrate, preset)
        self.latency_ms = None
        self.texture = None         # the last picture shown, for screenshots
        self.recorder = None
        self.paused = False
        self.drawn = 0              # pictures put on screen
        self.stats_text = ""
        self.size = None            # the phone picture (w, h) as last decoded
        self.control = True
        self.ended = False
        self.stroke = None          # [[x, y, ms]], press time
        self.scroll = [0.0, 0.0, 0.5, 0.5]
        self.scroll_pending = False
        self.pending = None
        self.lock = threading.Lock()

        # Window tools in the header; the phone's own Back / Home / Recents sit
        # in a navigation bar under the picture, where they are on a phone.
        header = Adw.HeaderBar(css_classes=["pl-toolbar-header"])
        header.set_title_widget(Gtk.Box())
        navbar = Gtk.Box(spacing=10, halign=Gtk.Align.CENTER, css_classes=["pl-navbar"])
        for icon, tip, ev in (("go-previous-symbolic", "Back (right-click, Esc)", "back"),
                              ("go-home-symbolic", "Home", "home"),
                              ("view-app-grid-symbolic", "Recent apps", "recents")):
            b = Gtk.Button(icon_name=icon, tooltip_text=tip, css_classes=["flat", "circular"])
            b.connect("clicked", lambda _b, e=ev: send({"e": e}))
            navbar.append(b)
        bell = Gtk.Button(icon_name="preferences-system-notifications-symbolic", tooltip_text="Notifications")
        bell.connect("clicked", lambda _b: send({"e": "notifications"}))
        self.full_button = Gtk.Button(icon_name="view-fullscreen-symbolic",
                                      tooltip_text="Fullscreen (F11)")
        self.full_button.connect("clicked", lambda _b: self.toggle_fullscreen())
        self.stats_button = Gtk.ToggleButton(icon_name="power-profile-performance-symbolic",
                                             tooltip_text="Show resolution, frame rate and bitrate")
        self.stats_button.connect("toggled", lambda b: self.stats_label.set_visible(b.get_active()))
        self.pause_button = Gtk.ToggleButton(icon_name="media-playback-pause-symbolic",
                                             tooltip_text="Freeze the picture (the stream keeps running)")
        self.pause_button.connect("toggled", self._pause_toggled)
        self.record_button = Gtk.ToggleButton(icon_name="media-record-symbolic",
                                              tooltip_text="Record the screen to ~/Videos/PhoneLink",
                                              css_classes=["pl-recording"])
        self.record_button.connect("toggled", self._record_toggled)
        shot = Gtk.Button(icon_name="applets-screenshooter-symbolic",
                          tooltip_text="Screenshot to ~/Pictures/PhoneLink (Ctrl+S)")
        shot.connect("clicked", lambda _b: self.screenshot())
        rotate = Gtk.Button(icon_name="object-rotate-right-symbolic",
                            tooltip_text="Rotate the phone screen")
        rotate.connect("clicked", lambda _b: send({"e": "rotate"}))
        self.quality_button = Gtk.MenuButton(icon_name="preferences-other-symbolic",
                                             tooltip_text="Streaming quality")
        self.quality_button.set_popover(self._quality_popover())
        for widget in (shot, self.record_button, self.pause_button):
            widget.add_css_class("flat")
            header.pack_start(widget)
        for widget in (self.full_button, self.stats_button, self.quality_button):
            widget.add_css_class("flat")
            header.pack_end(widget)
        # The phone's notification shade and rotation are phone actions: next to its keys.
        navbar.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL, margin_top=8,
                                    margin_bottom=8))
        for widget in (bell, rotate):
            widget.add_css_class("flat")
            widget.add_css_class("circular")
            navbar.append(widget)

        self.picture = Gtk.Picture(content_fit=Gtk.ContentFit.CONTAIN, can_shrink=True,
                                   hexpand=True, vexpand=True, focusable=True)
        self.status = Gtk.Label(label="Waiting for the picture…",
                                css_classes=["pl-picture-status"],
                                wrap=True, justify=Gtk.Justification.CENTER)
        self.banner = Adw.Banner(title="To click and type here, turn on “PhoneLink: control from computer” "
                                       "in the phone's Settings › Accessibility")
        self.stats_label = Gtk.Label(label="", halign=Gtk.Align.START, valign=Gtk.Align.START,
                                     margin_start=8, margin_top=8, visible=False,
                                     css_classes=["osd", "caption", "numeric"])
        overlay = Gtk.Overlay(child=self.picture)
        overlay.add_overlay(self.status)
        overlay.add_overlay(self.stats_label)
        self.header = header
        stage = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["pl-picture-stage"],
                        hexpand=True, vexpand=True)
        stage.append(overlay)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.append(header)
        box.append(self.banner)
        box.append(stage)
        box.append(navbar)
        self.toasts = Adw.ToastOverlay(child=box)
        self.set_content(self.toasts)
        self.set_default_size(*theme.fit_screen(420, 860))

        drop = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
        drop.connect("drop", self._dropped)
        self.add_controller(drop)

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
        if self.paused:
            return False
        tex = Gdk.MemoryTexture.new(w, h, Gdk.MemoryFormat.R8G8B8A8, GLib.Bytes.new(data), w * 4)
        self.texture = tex
        self.drawn += 1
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
            ph = min(int(sh * 0.82), sh - 170 - CHROME_PX)     # a top bar and a dock
            pw = int(ph * w / h)
        else:
            pw = int(sw * 0.7)
            ph = int(pw * h / w)
        if not self.is_maximized():
            self.set_default_size(pw, ph + CHROME_PX)

    # ----------------------------------------------------------- quality --
    def _quality_popover(self):
        popover = Gtk.Popover()
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_top=10,
                      margin_bottom=10, margin_start=10, margin_end=10)
        box.append(Gtk.Label(label="Streaming quality", xalign=0, css_classes=["heading"]))
        presets = Gtk.Box(spacing=0, css_classes=["linked"])
        for preset, label, tip in (("smooth", "Smooth", "720p, 60 fps, 4 Mb/s"),
                                   ("balanced", "Balanced", "1080p, 60 fps, 8 Mb/s"),
                                   ("sharp", "Sharp", "Native size, 60 fps, 16 Mb/s")):
            button = Gtk.Button(label=label, tooltip_text=tip)
            button.connect("clicked", lambda _b, p=preset: self._quality({"preset": p}, popover))
            presets.append(button)
        box.append(presets)
        box.append(Gtk.Separator())
        grid = Gtk.Grid(column_spacing=8, row_spacing=6)
        self.res_choice = Gtk.DropDown.new_from_strings([label for label, _v in RESOLUTIONS])
        self.res_choice.set_selected(2)
        self.fps_choice = Gtk.DropDown.new_from_strings([f"{rate} fps" for rate in FRAME_RATES])
        self.fps_choice.set_selected(1)
        self.rate_choice = Gtk.SpinButton.new_with_range(1, 40, 1)
        self.rate_choice.set_value(8)
        self.adaptive_choice = Gtk.Switch(active=True, halign=Gtk.Align.START)
        for row, (text, widget) in enumerate((("Resolution", self.res_choice),
                                               ("Frame rate", self.fps_choice),
                                               ("Bitrate (Mb/s)", self.rate_choice),
                                               ("Adaptive bitrate", self.adaptive_choice))):
            grid.attach(Gtk.Label(label=text, xalign=0), 0, row, 1, 1)
            grid.attach(widget, 1, row, 1, 1)
        box.append(grid)
        apply = Gtk.Button(label="Apply custom", css_classes=["suggested-action"])
        apply.connect("clicked", lambda _b: self._quality({
            "preset": "custom",
            "max_short": RESOLUTIONS[self.res_choice.get_selected()][1],
            "fps": FRAME_RATES[self.fps_choice.get_selected()],
            "bitrate": int(self.rate_choice.get_value() * 1_000_000),
            "adaptive": self.adaptive_choice.get_active()}, popover))
        box.append(apply)
        popover.set_child(box)
        return popover

    def _quality(self, request, popover):
        send({"e": "quality", **request})
        popover.popdown()
        self.toast("Asked the phone for the new quality; the picture restarts in a moment")

    def _dropped(self, _target, value, _x, _y):
        paths = [f.get_path() for f in value.get_files() if f.get_path()]
        if not paths:
            return False
        try:
            import hub
            response = hub.control({"cmd": "send_files", "paths": paths, "phone": self.phone})
        except Exception as error:  # noqa: BLE001 - report anything to the user
            response = {"ok": False, "error": str(error)}
        if response.get("ok"):
            count = response.get("queued", len(paths))
            self.toast(f"Sending {count} file{'s' if count != 1 else ''} to the phone")
        else:
            self.toast(response.get("error") or "Could not send the files")
        return True

    # ------------------------------------------------------------- tools --
    def toast(self, text):
        self.toasts.add_toast(Adw.Toast(title=text, timeout=4))

    def toggle_fullscreen(self):
        if self.is_fullscreen():
            self.unfullscreen()
        else:
            self.fullscreen()

    def screenshot(self):
        if self.texture is None:
            self.toast("No picture yet")
            return
        try:
            path = os.path.join(media_dir("pictures"), stamp(self.name) + ".png")
            if not self.texture.save_to_png(path):
                raise OSError("the PNG could not be written")
        except OSError as error:
            self.toast(f"Screenshot failed: {error}")
            return
        log(f"screenshot {path}")
        self.toast(f"Screenshot saved to {path}")

    def _pause_toggled(self, button):
        self.paused = button.get_active()
        button.set_icon_name("media-playback-start-symbolic" if self.paused
                             else "media-playback-pause-symbolic")
        button.set_tooltip_text("Resume the picture" if self.paused
                                else "Freeze the picture (the stream keeps running)")

    def _record_toggled(self, button):
        if button.get_active():
            if self.recorder is not None:
                return
            try:
                path = os.path.join(media_dir("videos"), stamp(self.name) + ".mp4")
            except OSError as error:
                self.toast(f"Cannot record: {error}")
                button.set_active(False)
                return
            self.recorder = Recorder(path, self._record_state)
            send({"e": "keyframe"})     # ask the phone for one now instead of waiting
            self.toast("Recording starts at the next keyframe…")
        elif self.recorder is not None:
            self.recorder.stop()

    def _record_state(self, state, detail):
        if state == "recording":
            self.record_button.add_css_class("destructive-action")
            self.toast("Recording")
            return False
        self.record_button.remove_css_class("destructive-action")
        self.recorder = None
        if self.record_button.get_active():
            self.record_button.set_active(False)
        self.toast(f"Recording saved to {detail}" if state == "saved"
                   else f"Recording failed: {detail}")
        log(f"recording {state}: {detail}")
        return False

    def show_stats(self, text):
        self.stats_text = text
        self.stats_label.set_label(text)

    def info(self, msg):
        self.stream_info = msg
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
        if keyval == Gdk.KEY_F11:
            self.toggle_fullscreen()
            return True
        if ctrl and keyval in (Gdk.KEY_s, Gdk.KEY_S):
            self.screenshot()
            return True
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
    def __init__(self, name, phone=None):
        super().__init__(application_id="com.notifybridge.PhoneScreen", flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.name = name
        self.phone = phone
        self.win = None
        self.rx_bytes = 0           # stream bytes read from stdin (reader thread)
        self._last = (time.monotonic(), 0, 0)   # time, bytes, pictures at the last report

    def do_activate(self):
        theme.apply_saved_scheme()  # light by default, like the suite
        if self.win:
            self.win.present()
            return
        theme.install()
        self.win = Window(self, self.name, self.phone)
        try:
            self.decoder = Decoder(self.win.frame)
        except RuntimeError as e:
            self.win.status.set_label(str(e))
            self.win.present()
            return
        self.win.connect("close-request", self._closing)
        self.win.present()
        threading.Thread(target=self._read, daemon=True).start()
        GLib.timeout_add_seconds(STATS_INTERVAL_S, self._report)

    def _closing(self, *_args):
        recorder = self.win.recorder
        if recorder is not None:
            recorder.stop()
            # Give the MP4 a moment to be finalised before the process exits.
            GLib.timeout_add(1500, self.quit)
            self.win.set_visible(False)
            return True
        self.quit()
        return False

    def _report(self):
        """Measured statistics: on the overlay and to the receiver."""
        now, rx, drawn = time.monotonic(), self.rx_bytes, self.win.drawn
        then, rx0, drawn0 = self._last
        self._last = (now, rx, drawn)
        span = max(0.001, now - then)
        fps = round((drawn - drawn0) / span, 1)
        kbps = round((rx - rx0) * 8 / 1000 / span)
        size = self.win.size or (0, 0)
        decoded = self.decoder.frames
        info = self.win.stream_info
        stats = {"e": "stats", "fps": fps, "kbps": kbps, "width": size[0], "height": size[1],
                 "decoder": getattr(self.decoder, "name", ""), "frames": decoded,
                 "dropped": max(0, decoded - drawn), "recording": self.win.recorder is not None,
                 "paused": self.win.paused, "control": self.win.control,
                 "latency_ms": self.win.latency_ms,
                 "target_kbps": round(info["bitrate"] / 1000) if info.get("bitrate") else None,
                 "preset": info.get("preset")}
        send(stats)
        if size[0]:
            rate = f"{kbps / 1000:.1f} Mb/s" if kbps >= 1000 else f"{kbps} kb/s"
            text = f"{size[0]}×{size[1]} · {fps:g} fps · {rate} · {stats['decoder']}"
            if stats["latency_ms"] is not None:
                text += f" · ~{stats['latency_ms']} ms"
            if stats["preset"]:
                text += f" · {stats['preset']}"
            self.win.show_stats(text)
        return not self.win.ended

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
                self.rx_bytes = nbytes
                if kind == 0:
                    msg = json.loads(data or b"{}")
                    log(f"phone says {msg}")
                    GLib.idle_add(self.win.info, msg)
                elif kind == 4:
                    try:
                        capture = int(json.loads(data or b"{}").get("capture"))
                        latency = int(time.time() * 1000) - capture
                        # Phone and computer clocks must roughly agree; otherwise say nothing.
                        self.win.latency_ms = latency if 0 <= latency < 5000 else None
                    except (TypeError, ValueError, AttributeError):
                        self.win.latency_ms = None
                elif kind in (1, 2):
                    if counts[2] == 1 and kind == 2:
                        log(f"first frame {n} bytes, starts {data[:6].hex()}")
                    self.decoder.push(data, config=kind == 1)
                    recorder = self.win.recorder
                    if recorder is not None:
                        recorder.feed(kind, data)
        except (OSError, ValueError) as e:
            why = f"The stream from the phone stopped ({e})"
        log(f"end: {why}; packets {counts}, pictures {self.decoder.frames}")
        if self.win.recorder is not None:
            GLib.idle_add(self.win.recorder.stop)
        GLib.idle_add(self.win.ended_by_phone, why)


def main():
    name = sys.argv[1] if len(sys.argv) > 1 else "Phone"
    phone = sys.argv[2] if len(sys.argv) > 2 and sys.argv[2] else None
    app = App(name, phone)
    app.run([sys.argv[0]])
    try:
        app.decoder.stop()
    except AttributeError:
        pass
    # The stdin reader is a daemon thread blocked in read(); letting the
    # interpreter finalise around it aborts with "could not acquire lock for
    # <stdin>" and a core dump. Nothing is left to clean up, so leave directly.
    try:
        sys.stdout.flush()
    except (OSError, ValueError):
        pass
    os._exit(0)


if __name__ == "__main__":
    main()
