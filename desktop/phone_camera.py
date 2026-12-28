#!/usr/bin/env python3
"""
The phone's camera as this computer's webcam.

Started by the receiver (remote.py, serve_camera) when the phone streams its
camera (CameraService.java). The stream arrives on stdin in the mirror packet
format ([4-byte length][1-byte kind][payload]; kinds 0 info, 1 parameter sets,
2 frame, 3 keep-alive, 4 timing, 5 microphone) and is decoded with GStreamer into:

  * the v4l2loopback device "PhoneLink Camera" (see install-webcam.sh), which
    any app opens directly or through PipeWire, and
  * the preview in this window.

The sound goes to "PhoneLink Microphone" (phone_mic.py). "mode" in the camera settings
uses only one of the two; the phone then leaves the other off.

Controls go out on stdout, one JSON object per line, and the receiver passes
them to the phone: {"e": "camera_config", mode, facing, width, height, fps}. Every two
seconds the window also writes {"e": "stats", …} (measured fps, bitrate, size,
latency, output device). Closing the window stops the camera on the phone.
"""

import json
import os
import signal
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

import phone_mic  # noqa: E402
import webcam  # noqa: E402
from notification_policy import SETTINGS_PATH, load_settings, save_settings  # noqa: E402

Gst.init(None)

DECODERS = ("vah264dec compliance=flexible", "avdec_h264", "openh264dec")
SIZES = (("480p", 640, 480), ("720p", 1280, 720), ("1080p", 1920, 1080))
RATES = (15, 24, 30, 60)


def send(obj):
    try:
        sys.stdout.write(json.dumps(obj) + "\n")
        sys.stdout.flush()
    except (BrokenPipeError, ValueError):
        pass


class Pipeline:
    """H.264 → decoder → rotate/mirror → (v4l2loopback, preview)."""

    def __init__(self, device, size, rotate, mirror, on_frame, on_error=None, start=True):
        self.on_error = on_error
        self.device = device
        self.out_size = size        # of the virtual camera; stays the same while it runs
        self.on_frame = on_frame
        self.config = None
        self.lock = threading.Lock()
        self.pipe = None
        self.src = None
        self.frames = 0
        self.decoder = ""
        self.error = ""
        if start:       # microphone only: no picture, and no virtual camera in other apps
            self.build(rotate, mirror)

    def build(self, rotate, mirror):
        with self.lock:
            if self.pipe is not None:
                self.pipe.set_state(Gst.State.NULL)
                self.pipe = None
            rotation, flip = webcam.flip_methods(rotate, mirror)
            sink = webcam.sink(self.device, *self.out_size) if self.device else ""
            for decoder in DECODERS:
                name = decoder.split()[0]
                if Gst.ElementFactory.find(name) is None:
                    continue
                try:
                    pipe = Gst.parse_launch(
                        "appsrc name=src is-live=true do-timestamp=true format=time "
                        "caps=video/x-h264,stream-format=byte-stream,alignment=au "
                        f"! h264parse ! {decoder} ! videoconvert "
                        f"! videoflip method={rotation} ! videoflip method={flip} ! tee name=t "
                        "t. ! queue leaky=downstream max-size-buffers=1 ! videoconvert "
                        "! video/x-raw,format=RGBA ! appsink name=out sync=false max-buffers=1 "
                        "drop=true emit-signals=true " + sink)
                except GLib.Error as error:
                    self.error = error.message
                    continue
                pipe.get_by_name("out").connect("new-sample", self._sample)
                bus = pipe.get_bus()
                bus.add_signal_watch()
                bus.connect("message::error", self._bus_error)
                if pipe.set_state(Gst.State.PLAYING) == Gst.StateChangeReturn.FAILURE:
                    pipe.set_state(Gst.State.NULL)
                    self.error = f"{name} would not start"
                    continue
                self.pipe, self.src, self.decoder = pipe, pipe.get_by_name("src"), name
                self.error = ""
                if self.config:
                    self.src.emit("push-buffer", Gst.Buffer.new_wrapped(self.config))
                return True
            return False

    def _bus_error(self, _bus, message):
        error, _debug = message.parse_error()
        self.error = error.message
        if self.on_error:
            self.on_error(error.message)

    def push(self, data, config=False):
        if config:
            self.config = data
        with self.lock:
            if self.src is not None:
                self.src.emit("push-buffer", Gst.Buffer.new_wrapped(data))

    def _sample(self, sink):
        sample = sink.emit("pull-sample")
        if sample:
            caps = sample.get_caps().get_structure(0)
            buffer = sample.get_buffer()
            self.frames += 1
            self.on_frame(caps.get_value("width"), caps.get_value("height"),
                          buffer.extract_dup(0, buffer.get_size()))
        return Gst.FlowReturn.OK

    def stop(self):
        with self.lock:
            if self.pipe is not None:
                self.pipe.set_state(Gst.State.NULL)
                self.pipe = self.src = None


class Window(Adw.ApplicationWindow):
    def __init__(self, app, name):
        super().__init__(application=app, title=f"{name} · Camera & Mic")
        self.add_css_class("pl-root")
        self.app = app
        self.pending = None
        self.lock = threading.Lock()
        self.drawn = 0
        self.size = None
        self.info = {}
        self.latency_ms = None
        self.ended = False
        settings = load_settings().get("camera") or {}
        self.settings = {"facing": "back", "width": 1280, "height": 720, "fps": 30,
                         "rotate": 0, "mirror": False, "mic": True, **settings}
        self.settings["mode"] = webcam.mode(self.settings)

        self.toasts = Adw.ToastOverlay()
        view = Adw.ToolbarView()
        header = Adw.HeaderBar(css_classes=["pl-toolbar-header"])
        self.title = Adw.WindowTitle(title=f"{name} · Camera & Mic", subtitle="Waiting for the camera…")
        header.set_title_widget(self.title)
        self.switch = Gtk.Button(icon_name="camera-switch-symbolic", tooltip_text="Switch camera")
        self.switch.connect("clicked", lambda _b: self._switch())
        header.pack_start(self.switch)
        self.mic_button = theme.button("Mic", css="flat", on_click=lambda _b: self._toggle_mic())
        header.pack_start(self.mic_button)
        self.show_mic()
        # The Camera & Mic page has the same button and keeps it in the settings.
        self.settings_file = Gio.File.new_for_path(SETTINGS_PATH).monitor_file(Gio.FileMonitorFlags.NONE, None)
        self.settings_file.connect("changed", lambda *_a: self._settings_changed())
        menu = Gtk.MenuButton(icon_name="preferences-other-symbolic", tooltip_text="Camera settings")
        menu.set_popover(self._settings_popover())
        header.pack_end(menu)
        view.add_top_bar(header)
        self.banner = Adw.Banner(button_label="Turn on")
        self.banner.connect("button-clicked", lambda _b: self._set_up_device())
        view.add_top_bar(self.banner)
        self.picture = Gtk.Picture(content_fit=Gtk.ContentFit.CONTAIN, can_shrink=True,
                                   hexpand=True, vexpand=True)
        self.status = Gtk.Label(label="Starting the phone camera…",
                                css_classes=["pl-picture-status"], wrap=True)
        self.stats = Gtk.Label(label="", halign=Gtk.Align.START, valign=Gtk.Align.END,
                               margin_start=8, margin_bottom=8, css_classes=["osd", "caption", "numeric"])
        overlay = Gtk.Overlay(child=self.picture)
        overlay.add_overlay(self.status)
        overlay.add_overlay(self.stats)
        stage = Gtk.Box(css_classes=["pl-picture-stage"], hexpand=True, vexpand=True)
        overlay.set_hexpand(True)
        stage.append(overlay)
        view.set_content(stage)
        self.toasts.set_child(view)
        self.set_content(self.toasts)
        self.set_default_size(800, 520)

    def show_mic(self):
        on = self.settings["mic"]
        self.mic_button.set_child(Adw.ButtonContent(
            icon_name="audio-input-microphone-symbolic" if on else "microphone-disabled-symbolic",
            label="Mic on" if on else "Mic off"))
        self.mic_button.set_tooltip_text("Turn the phone's microphone off" if on
                                         else "Turn the phone's microphone on")

    def _toggle_mic(self):
        self.settings["mic"] = not self.settings["mic"]
        self._save()
        self.show_mic()
        self.app.mic.muted = not self.settings["mic"]
        if self.settings["mic"] and not self.app.mic.on:
            self.toast("The phone sends no sound: allow the microphone for PhoneLink in the phone's settings")

    def _settings_changed(self):
        saved = load_settings().get("camera") or {}
        mode = webcam.mode(saved)
        if mode != self.settings["mode"]:       # chosen on the Camera & Mic page, which told the phone
            self.settings["mode"] = mode
            self.app.apply_mode()
        on = saved.get("mic", True)
        if on != self.settings["mic"]:
            self.settings["mic"] = on
            self.show_mic()
            self.app.mic.muted = not on

    def _settings_popover(self):
        popover = Gtk.Popover()
        grid = Gtk.Grid(column_spacing=10, row_spacing=8, margin_top=10, margin_bottom=10,
                        margin_start=10, margin_end=10)
        self.mode_choice = Gtk.DropDown.new_from_strings([label for _mode, label in webcam.MODES])
        self.mode_choice.set_selected(webcam.mode_index(self.settings["mode"]))
        self.size_choice = Gtk.DropDown.new_from_strings([label for label, _w, _h in SIZES])
        self.size_choice.set_selected(next((i for i, (_l, w, _h) in enumerate(SIZES)
                                            if w == int(self.settings["width"])), 1))
        self.rate_choice = Gtk.DropDown.new_from_strings([f"{r} fps" for r in RATES])
        self.rate_choice.set_selected(RATES.index(int(self.settings["fps"]))
                                      if int(self.settings["fps"]) in RATES else 2)
        self.rotate_choice = Gtk.DropDown.new_from_strings(["0°", "90°", "180°", "270°"])
        self.rotate_choice.set_selected((int(self.settings["rotate"]) % 360) // 90)
        self.mirror_choice = Gtk.Switch(active=bool(self.settings["mirror"]), halign=Gtk.Align.START)
        for row, (text, widget) in enumerate((("Use", self.mode_choice),
                                               ("Resolution", self.size_choice),
                                               ("Frame rate", self.rate_choice),
                                               ("Rotate", self.rotate_choice),
                                               ("Mirror image", self.mirror_choice))):
            grid.attach(Gtk.Label(label=text, xalign=0), 0, row, 1, 1)
            grid.attach(widget, 1, row, 1, 1)
        apply = Gtk.Button(label="Apply", css_classes=["suggested-action"])
        apply.connect("clicked", lambda _b: (popover.popdown(), self._apply()))
        grid.attach(apply, 0, 5, 2, 1)
        popover.set_child(grid)
        return popover

    def toast(self, text):
        self.toasts.add_toast(Adw.Toast(title=text, timeout=4))

    def _save(self):
        settings = load_settings()
        settings["camera"] = dict(self.settings)
        try:
            save_settings(settings)
        except OSError:
            pass

    def _switch(self):
        self.settings["facing"] = "front" if self.settings["facing"] == "back" else "back"
        send({"e": "camera_config", "facing": self.settings["facing"]})
        self._save()
        self.toast(f"Switching to the {self.settings['facing']} camera…")

    def _apply(self):
        _label, width, height = SIZES[self.size_choice.get_selected()]
        fps = RATES[self.rate_choice.get_selected()]
        rotate = self.rotate_choice.get_selected() * 90
        mirror = self.mirror_choice.get_active()
        mode = webcam.MODES[self.mode_choice.get_selected()][0]
        mode_change = mode != self.settings["mode"]
        phone_change = (width, height, fps) != (int(self.settings["width"]),
                                                int(self.settings["height"]),
                                                int(self.settings["fps"]))
        local_change = (rotate, mirror) != (int(self.settings["rotate"]) % 360,
                                            bool(self.settings["mirror"]))
        self.settings.update(mode=mode, width=width, height=height, fps=fps, rotate=rotate, mirror=mirror)
        self._save()
        if phone_change or mode_change:
            send({"e": "camera_config", "mode": mode, "facing": self.settings["facing"], "width": width,
                  "height": height, "fps": fps})
        if mode_change:
            self.app.apply_mode()
        elif local_change:
            self.app.rebuild()
        self.toast("Camera settings applied")

    # -------------------------------------------------------------- frames
    def frame(self, w, h, data):
        with self.lock:
            first = self.pending is None
            self.pending = (w, h, data)
        if first:
            GLib.idle_add(self._draw)

    def show_mode(self, device):
        """The window for camera and microphone, or for one of them."""
        mode = self.settings["mode"]
        picture = webcam.uses_camera(mode)
        self.mode_choice.set_selected(webcam.mode_index(mode))
        self.switch.set_sensitive(picture)
        self.mic_button.set_visible(webcam.uses_mic(mode))
        self.stats.set_visible(picture)
        self.size = None
        self.latency_ms = None
        self.picture.set_paintable(None)
        self.status.set_label("Starting the phone camera…" if picture else
                              "Microphone only. The phone's camera is off.")
        self.status.set_visible(True)
        self.title.set_subtitle("Waiting for the camera…" if picture else "Microphone only")
        if picture:
            self.device_state(device, "")
        else:
            self.banner.set_revealed(False)

    def _draw(self):
        with self.lock:
            p, self.pending = self.pending, None
        if not p or not webcam.uses_camera(self.settings["mode"]):
            return False
        w, h, data = p
        self.picture.set_paintable(Gdk.MemoryTexture.new(w, h, Gdk.MemoryFormat.R8G8B8A8,
                                                         GLib.Bytes.new(data), w * 4))
        self.size = (w, h)
        self.drawn += 1
        self.status.set_visible(False)
        return False

    def set_info(self, info):
        self.info = info
        if self.settings["mode"] != "both" and "mode" not in info:
            self.toast("Update PhoneLink on the phone: this version always uses its camera and microphone")
        if not webcam.uses_camera(self.settings["mode"]) or not info.get("w"):
            return
        facing = info.get("facing", self.settings["facing"])
        self.title.set_subtitle(f"{facing.capitalize()} camera · {info.get('w')}×{info.get('h')} · "
                                f"{info.get('fps')} fps")

    def device_state(self, device, error):
        if device:
            self.banner.set_revealed(False)
        else:
            self.banner.set_title("Only this window has the picture. Turn on the virtual camera "
                                  "to use it in Zoom, Meet and other apps.")
            self.banner.set_revealed(True)
        if error:
            self.toast(error)

    def _set_up_device(self):
        self.banner.set_sensitive(False)

        def finish(error):
            self.banner.set_sensitive(True)
            if error:
                self.toast(error)
            else:
                self.app.use_device()
            return False

        threading.Thread(target=lambda: GLib.idle_add(finish, webcam.set_up()), daemon=True).start()

    def ended_by_phone(self, why):
        if self.ended:
            return False
        self.ended = True
        self.status.set_label(why)
        self.status.set_visible(True)
        self.picture.set_opacity(0.35)
        GLib.timeout_add_seconds(3, self.close)
        return False


class App(Adw.Application):
    def __init__(self, name):
        super().__init__(application_id="com.notifybridge.PhoneCamera",
                         flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.name = name
        self.win = None
        self.pipeline = None
        self.device = None
        self.rx_bytes = 0
        self.mic = phone_mic.Microphone()
        self._mic_seen = False
        self._last = (time.monotonic(), 0, 0)

    def do_activate(self):
        theme.apply_saved_scheme()  # light by default, like the suite
        if self.win:
            self.win.present()
            return
        theme.install()
        self.win = Window(self, self.name)
        self.device = webcam.loopback_device()
        settings = self.win.settings
        self.mic.muted = not settings["mic"]
        size = int(settings["width"]), int(settings["height"])
        picture = webcam.uses_camera(settings["mode"])
        self.pipeline = Pipeline(self.device, size, settings["rotate"], settings["mirror"], self.win.frame,
                                 self._video_error, start=picture)
        if picture and self.pipeline.pipe is None and self.device:
            # The loopback device refused (busy with other caps?): keep the preview working.
            self.device = None
            self.pipeline = Pipeline(None, size, settings["rotate"], settings["mirror"], self.win.frame)
        self.win.show_mode(self.device)
        if picture and self.pipeline.pipe is None:
            self.win.device_state(self.device, self.pipeline.error)
        self.win.connect("close-request", lambda *_a: self.quit() or False)
        self.win.present()
        threading.Thread(target=self._read, daemon=True).start()
        GLib.timeout_add_seconds(2, self._report)

    def use_device(self):
        """The virtual camera has just been created: send the picture there too."""
        self.device = self.pipeline.device = webcam.loopback_device()
        self.rebuild()
        if self.pipeline.pipe is None:
            error, self.device, self.pipeline.device = self.pipeline.error, None, None
            self.rebuild()
            self.win.device_state(None, error)
            return
        self.win.device_state(self.device, "")
        self.win.toast(f"Now pick “{webcam.LABEL}” as the camera in Zoom, Meet or any other app")

    def _video_error(self, message):
        """The virtual camera refused the picture: that must not stop the preview as well."""
        if self.device:
            self.device = self.pipeline.device = None
            self.rebuild()
            self.win.device_state(None, f"The virtual camera stopped: {message}")
        else:
            self.win.toast(message)

    def _mic_state(self):
        self.win.toast(f"The phone's microphone is “{phone_mic.LABEL}” in other apps" if self.mic.on
                       else "The phone's microphone couldn't be added to this computer")
        return False

    def apply_mode(self):
        """Camera, microphone or both, also while the phone is streaming."""
        self.pipeline.config = None         # the phone starts its camera afresh
        if webcam.uses_camera(self.win.settings["mode"]):
            self.rebuild()
        else:
            self.pipeline.stop()
        self.win.show_mode(self.device)

    def rebuild(self):
        settings = self.win.settings
        if not webcam.uses_camera(settings["mode"]):
            return
        self.pipeline.build(settings["rotate"], settings["mirror"])

    def _report(self):
        now, rx, drawn = time.monotonic(), self.rx_bytes, self.win.drawn
        then, rx0, drawn0 = self._last
        self._last = (now, rx, drawn)
        span = max(0.001, now - then)
        fps = round((drawn - drawn0) / span, 1)
        kbps = round((rx - rx0) * 8 / 1000 / span)
        size = self.win.size or (0, 0)
        stats = {"e": "stats", "fps": fps, "kbps": kbps, "width": size[0], "height": size[1],
                 "decoder": self.pipeline.decoder, "frames": self.pipeline.frames,
                 "latency_ms": self.win.latency_ms, "device": self.device or "",
                 "facing": self.win.info.get("facing"), "mode": self.win.settings["mode"]}
        send(stats)
        if size[0]:
            text = f"{size[0]}×{size[1]} · {fps:g} fps · {kbps / 1000:.1f} Mb/s"
            if stats["latency_ms"] is not None:
                text += f" · ~{stats['latency_ms']} ms"
            text += f" · {self.device or 'preview only'}"
            self.win.stats.set_label(text)
        return not self.win.ended

    def _read(self):
        stream = sys.stdin.buffer
        why = "The phone stopped the camera"
        try:
            while True:
                head = stream.read(5)
                if len(head) < 5:
                    break
                length, kind = struct.unpack(">IB", head)
                if length > 32 << 20:
                    why = "The camera stream was garbled"
                    break
                data = stream.read(length) if length else b""
                if len(data) < length:
                    break
                self.rx_bytes += length
                mode = self.win.settings["mode"]
                if self.mic.on and not webcam.uses_mic(mode):
                    self.mic.stop()     # here, not in the window: this thread is the one that plays it
                    self._mic_seen = False
                if kind == 0:
                    GLib.idle_add(self.win.set_info, json.loads(data or b"{}"))
                elif kind in (1, 2):
                    if webcam.uses_camera(mode):
                        self.pipeline.push(data, config=kind == 1)
                elif kind == 5:
                    if not webcam.uses_mic(mode):
                        continue
                    self.mic.push(data)
                    if not self._mic_seen:
                        self._mic_seen = True
                        GLib.idle_add(self._mic_state)
                elif kind == 4:
                    try:
                        latency = int(time.time() * 1000) - int(json.loads(data)["capture"])
                        self.win.latency_ms = latency if 0 <= latency < 5000 else None
                    except (ValueError, KeyError, TypeError):
                        self.win.latency_ms = None
        except (OSError, ValueError) as error:
            why = f"The camera stream stopped ({error})"
        GLib.idle_add(self.win.ended_by_phone, why)


def main():
    name = sys.argv[1] if len(sys.argv) > 1 else "Phone"
    app = App(name)
    # "Stop" on the computer ends this program: the microphone has to go with it.
    GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, lambda: app.quit() or False)
    app.run([sys.argv[0]])
    if app.pipeline is not None:
        app.pipeline.stop()
    app.mic.stop()
    try:
        sys.stdout.flush()
    except (OSError, ValueError):
        pass
    os._exit(0)


if __name__ == "__main__":
    main()
