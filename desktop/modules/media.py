"""Gallery, Camera and Media: real local media plus honest capability states."""

import os
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

import hub  # noqa: E402
import theme  # noqa: E402
from modules.files import _texture_for  # noqa: E402
from workspaces import (  # noqa: E402
    Page, capability_group, list_row, open_path, run_quiet, tool_path,
)

FILTERS = (("all", "Everything"), ("photo", "Photos"), ("video", "Videos"))


class GalleryPage(Page):
    """Gallery: the photos and videos the phone has actually sent."""

    module_id = "gallery"

    def __init__(self, window):
        super().__init__(
            window,
            "Gallery",
            "Your phone's photos and videos, received media, and automatic backup.",
        )
        self.kind = "all"
        self.query = ""

        toolbar = Gtk.Box(spacing=8, css_classes=["pl-toolbar"])
        self.search = Gtk.SearchEntry(placeholder_text="Search media", hexpand=True)
        self.search.connect("search-changed", self._searched)
        toolbar.append(self.search)
        self.filter_box = Gtk.Box(spacing=4)
        toolbar.append(self.filter_box)
        toolbar.append(theme.button(icon_name="folder-open-symbolic", css="flat",
                                    tooltip="Open the received folder",
                                    on_click=lambda _b: open_path(hub.RECEIVED_DIR)
                                    or self.toast("Could not open the folder")))
        self.body.append(toolbar)

        self.summary = theme.label("", "pl-dim")
        self.summary.set_ellipsize(2)  # middle: the folder path can be long
        self.body.append(self.summary)

        self.grid_holder = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.body.append(theme.scroll(self.grid_holder))

        received = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14, vexpand=True)
        while (child := self.body.get_first_child()) is not None:
            self.body.remove(child)
            received.append(child)
        from modules.phone_gallery import PhoneGalleryView
        self.phone_view = PhoneGalleryView(self)
        self.views = Adw.ViewStack(vexpand=True)
        self.views.add_titled_with_icon(self.phone_view, "phone", "On the phone", "phone-symbolic")
        self.views.add_titled_with_icon(received, "received", "Received on this PC",
                                        "folder-pictures-symbolic")
        self.views.connect("notify::visible-child-name", lambda *_a: self.on_show())
        self.body.append(Adw.ViewSwitcher(stack=self.views, policy=Adw.ViewSwitcherPolicy.WIDE,
                                          halign=Gtk.Align.START))
        self.body.append(self.views)
        self.refresh()

    def on_show(self):
        if self.views.get_visible_child_name() == "phone":
            self.phone_view.on_show()
        else:
            self.refresh()

    def _searched(self, entry):
        self.query = entry.get_text().strip().casefold()
        self.refresh()

    def _set_kind(self, kind):
        self.kind = kind
        self.refresh()

    def refresh(self):
        files = hub.received_files(limit=2000)
        media = [item for item in files if hub.media_kind(item["name"]) in ("photo", "video")]
        while (child := self.filter_box.get_first_child()) is not None:
            self.filter_box.remove(child)
        for kind, label in FILTERS:
            count = len(media) if kind == "all" else len(
                [item for item in media if hub.media_kind(item["name"]) == kind])
            button = theme.button(f"{label} {count}".strip(), css="flat")
            if kind == self.kind:
                button.add_css_class("suggested-action")
            button.connect("clicked", lambda _b, k=kind: self._set_kind(k))
            self.filter_box.append(button)

        shown = [item for item in media
                 if self.kind == "all" or hub.media_kind(item["name"]) == self.kind]
        if self.query:
            shown = [item for item in shown if self.query in item["name"].casefold()]
        total = sum(item["size"] for item in media)
        self.summary.set_label(
            f"{len(shown)} item(s) · {hub.human_size(total)} in {hub.RECEIVED_DIR}")

        while (child := self.grid_holder.get_first_child()) is not None:
            self.grid_holder.remove(child)
        if not shown:
            self.grid_holder.append(theme.empty_state(
                "image-x-generic-symbolic", "No photos or videos yet",
                "Send a photo from the phone with Share → PhoneLink and it appears here."))
            return

        flow = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, column_spacing=12,
                           row_spacing=12, max_children_per_line=6,
                           min_children_per_line=2, homogeneous=True,
                           margin_top=4, margin_bottom=16)
        for index, item in enumerate(shown):
            card = Gtk.Button(css_classes=["pl-quick"])
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            box.append(self._tile(item))
            box.append(Gtk.Label(label=item["name"], wrap=True, max_width_chars=20,
                                 justify=Gtk.Justification.CENTER, ellipsize=3, css_classes=["caption"]))
            card.set_child(box)
            card.connect("clicked", lambda _b, i=index: self._viewer(shown, i))
            flow.append(card)
        self.grid_holder.append(flow)

    def _tile(self, item):
        frame = Gtk.Box(css_classes=["pl-thumb"], height_request=132)
        texture = _texture_for(item["path"])
        if texture is not None:
            picture = Gtk.Picture(paintable=texture, content_fit=Gtk.ContentFit.COVER,
                                  can_shrink=True, hexpand=True, vexpand=True)
            picture.set_size_request(180, 132)
            frame.append(picture)
        else:
            icon = "video-x-generic-symbolic" if hub.media_kind(item["name"]) == "video" \
                else "image-x-generic-symbolic"
            frame.append(Gtk.Image(icon_name=icon, pixel_size=34, hexpand=True,
                                   vexpand=True, opacity=0.6))
        return frame

    def _viewer(self, files, index):
        window = Adw.Window(transient_for=self.window, modal=False, title=files[index]["name"],
                            default_width=900, default_height=680)
        view = Adw.ToolbarView()
        header = Gtk.HeaderBar()
        view.add_top_bar(header)

        picture = Gtk.Picture(content_fit=Gtk.ContentFit.CONTAIN, hexpand=True,
                              vexpand=True, can_shrink=True)
        state = {"index": index}

        def render():
            item = files[state["index"]]
            window.set_title(item["name"])
            texture = _texture_for(item["path"])
            if texture is not None:
                picture.set_paintable(texture)
                name_label.set_label(item["name"])
            else:
                name_label.set_label(f"{item['name']} — open it in an external player")
                picture.set_paintable(None)
            position.set_label(f"{state['index'] + 1} / {len(files)}")

        def step(delta):
            state["index"] = (state["index"] + delta) % len(files)
            render()

        header.pack_start(theme.button(icon_name="go-previous-symbolic", css="flat",
                                       tooltip="Previous", on_click=lambda _b: step(-1)))
        header.pack_start(theme.button(icon_name="go-next-symbolic", css="flat",
                                       tooltip="Next", on_click=lambda _b: step(1)))
        position = Gtk.Label(css_classes=["pl-dim"])
        header.set_title_widget(position)
        header.pack_end(theme.button(
            icon_name="document-open-symbolic", css="flat", tooltip="Open externally",
            on_click=lambda _b: open_path(files[state["index"]]["path"])))
        header.pack_end(theme.button(
            icon_name="user-trash-symbolic", css="flat", tooltip="Delete from this computer",
            on_click=lambda _b: self._delete(files[state["index"]]["path"], window)))

        name_label = Gtk.Label(css_classes=["pl-dim"], margin_bottom=10)
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        content.append(picture)
        content.append(name_label)
        view.set_content(content)
        window.set_content(view)
        render()
        window.present()

    def _delete(self, path, window):
        try:
            os.remove(path)
        except OSError as error:
            self.toast(f"Could not delete: {error.strerror}")
            return
        window.close()
        self.refresh()
        self.toast("Removed from this computer")


class CameraPage(Page):
    """Phone as webcam: start/stop, camera choice and the virtual camera device."""

    module_id = "camera"
    SIZES = (("480p", 640, 480), ("720p", 1280, 720), ("1080p", 1920, 1080))
    RATES = (15, 24, 30, 60)

    def __init__(self, window):
        super().__init__(
            window,
            "Camera & Mic",
            "Use the phone's camera and microphone in Zoom, Meet and any other app.",
        )
        import webcam
        from notification_policy import load_settings
        self.webcam = webcam
        self.settings = {"facing": "back", "width": 1280, "height": 720, "fps": 30,
                         **(load_settings().get("camera") or {})}
        self.mode = webcam.mode(self.settings)
        self._signature = None
        columns = Gtk.Box(spacing=16, vexpand=True)

        stage = theme.panel(hexpand=True, vexpand=True)
        stage.append(theme.panel_header("Webcam"))
        self.stage = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_start=14,
                             margin_end=14, margin_bottom=14, vexpand=True,
                             valign=Gtk.Align.CENTER)
        self.state_icon = theme.icon_tile("camera-web-symbolic", "accent", 32, 72)
        self.state_icon.set_halign(Gtk.Align.CENTER)
        self.state_title = Gtk.Label(label="Camera off", css_classes=["title-2"])
        self.state_detail = Gtk.Label(label="", wrap=True, justify=Gtk.Justification.CENTER,
                                      max_width_chars=60, css_classes=["pl-dim"])
        buttons = Gtk.Box(spacing=8, halign=Gtk.Align.CENTER)
        self.start_button = theme.button("Start", "camera-web-symbolic",
                                         css="suggested-action", on_click=lambda _b: self._start())
        self.stop_button = theme.button("Stop", "media-playback-stop-symbolic", css="flat",
                                        on_click=lambda _b: self._stop())
        buttons.append(self.start_button)
        buttons.append(self.stop_button)
        self.mic_on = bool(self.settings.get("mic", True))
        self.mic_button = theme.button("Mic", css="flat", on_click=lambda _b: self._toggle_mic())
        buttons.append(self.mic_button)
        self._show_mic()
        for widget in (self.state_icon, self.state_title, self.state_detail, buttons):
            self.stage.append(widget)
        stage.append(self.stage)
        columns.append(stage)

        side = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14, width_request=330)
        options = theme.panel()
        options.append(theme.panel_header("Camera and microphone"))
        form = Adw.PreferencesGroup(margin_start=12, margin_end=12, margin_bottom=12)
        self.mode_row = Adw.ComboRow(title="Use", model=Gtk.StringList.new([label for _m, label in webcam.MODES]))
        self.mode_row.set_selected(webcam.mode_index(self.mode))
        self.facing_row = Adw.ComboRow(title="Camera", model=Gtk.StringList.new(["Back", "Front"]))
        self.facing_row.set_selected(1 if self.settings.get("facing") == "front" else 0)
        self.size_row = Adw.ComboRow(title="Resolution",
                                     model=Gtk.StringList.new([label for label, _w, _h in self.SIZES]))
        self.size_row.set_selected(next((i for i, (_l, w, _h) in enumerate(self.SIZES)
                                         if w == int(self.settings.get("width", 1280))), 1))
        self.rate_row = Adw.ComboRow(title="Frame rate",
                                     model=Gtk.StringList.new([f"{r} fps" for r in self.RATES]))
        rate = int(self.settings.get("fps", 30))
        self.rate_row.set_selected(self.RATES.index(rate) if rate in self.RATES else 2)
        for row in (self.mode_row, self.facing_row, self.size_row, self.rate_row):
            row.connect("notify::selected", self._changed)
            form.add(row)
        options.append(form)
        side.append(options)
        self._show_mode()

        device = theme.panel()
        device.append(theme.panel_header("Virtual camera"))
        self.device_rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_start=14,
                                   margin_end=14, margin_bottom=14)
        device.append(self.device_rows)
        side.append(device)
        columns.append(side)
        self.body.append(columns)
        self._render_device()
        self.on_tick(hub.status())

    def _show_mode(self):
        """Only the controls that belong to what is used."""
        picture = self.webcam.uses_camera(self.mode)
        for row in (self.facing_row, self.size_row, self.rate_row):
            row.set_sensitive(picture)
        self.mic_button.set_visible(self.webcam.uses_mic(self.mode))
        self.start_button.set_child(Adw.ButtonContent(
            icon_name="camera-web-symbolic" if picture else "audio-input-microphone-symbolic",
            label="Start webcam" if picture else "Start microphone"))

    def _show_mic(self):
        self.mic_button.set_child(Adw.ButtonContent(
            icon_name="audio-input-microphone-symbolic" if self.mic_on else "microphone-disabled-symbolic",
            label="Mic on" if self.mic_on else "Mic off"))
        self.mic_button.set_tooltip_text("Turn the phone's microphone off" if self.mic_on
                                         else "Turn the phone's microphone on")

    def _toggle_mic(self):
        """Kept in the settings; a running preview window follows them (phone_camera.py)."""
        from notification_policy import load_settings, save_settings
        settings = load_settings()
        settings["camera"] = {**(settings.get("camera") or {}), "mic": not self.mic_on}
        try:
            save_settings(settings)
        except OSError as error:
            self.toast(f"Couldn't save that: {error}")
            return
        self.mic_on = not self.mic_on
        self._show_mic()

    def on_show(self):
        super().on_show()
        from notification_policy import load_settings
        saved = load_settings().get("camera") or {}
        self.mic_on = bool(saved.get("mic", True))
        self._show_mic()
        self.mode = self.webcam.mode(saved)     # also changed in the preview window
        self.mode_row.set_selected(self.webcam.mode_index(self.mode))
        self._show_mode()

    def _config(self):
        _label, width, height = self.SIZES[self.size_row.get_selected()]
        return {"mode": self.webcam.MODES[self.mode_row.get_selected()][0],
                "facing": "front" if self.facing_row.get_selected() == 1 else "back",
                "width": width, "height": height, "fps": self.RATES[self.rate_row.get_selected()]}

    def _changed(self, *_args):
        from notification_policy import load_settings, save_settings
        config = self._config()
        self.mode = config["mode"]
        self._show_mode()
        self._signature = None      # the text follows the choice
        settings = load_settings()
        if config.items() <= (settings.get("camera") or {}).items():
            return      # the page only caught up with the preview window
        settings["camera"] = {**(settings.get("camera") or {}), **config}
        try:
            save_settings(settings)
        except OSError:
            pass
        for phone in hub.phones(hub.status()):
            if (phone.get("camera") or {}).get("running"):
                hub.control({"cmd": "camera_config", "phone": phone["id"], **config})

    def _start(self):
        self.command({"cmd": "camera_start", "phone": self.phone(), **self._config()},
                     "Confirm on the phone to start its "
                     + ("camera" if self.webcam.uses_camera(self.mode) else "microphone"))

    def _stop(self):
        live = [p for p in hub.phones(hub.status()) if (p.get("camera") or {}).get("running")]
        for phone in live or [{"id": self.phone()}]:
            self.command({"cmd": "camera_stop", "phone": phone["id"]},
                         "Camera stopped" if self.webcam.uses_camera(self.mode) else "Microphone stopped")

    def _render_device(self):
        while (child := self.device_rows.get_first_child()) is not None:
            self.device_rows.remove(child)
        devices = self.webcam.loopback_devices()
        if devices:
            path, name = devices[0]
            self.device_rows.append(list_row(name, f"{path} · apps pick “{name}” as their camera; "
                                             "PipeWire lists it too", "camera-web-symbolic", "good"))
            return
        self.device_rows.append(theme.alert(
            "Only the preview window gets the picture for now. Turn on the virtual camera to pick "
            f"“{self.webcam.LABEL}” in Zoom, Meet and other apps. You do this once.", "warn"))
        self.setup_button = theme.button("Turn on", "camera-web-symbolic", css="suggested-action",
                                         on_click=lambda _b: self._set_up_device())
        self.setup_button.set_halign(Gtk.Align.START)
        self.device_rows.append(self.setup_button)
        self.device_rows.append(theme.label(
            "Asks for this computer's password." + ("" if self.webcam.module_available()
                                                    else " Also installs v4l2loopback."),
            "pl-dim", wrap=True))

    def _set_up_device(self):
        self.setup_button.set_sensitive(False)

        def finish(error):
            self._render_device()
            live = any((p.get("camera") or {}).get("running") for p in hub.phones(hub.status()))
            self.toast(error or ("Virtual camera is on. Stop the webcam and start it again to use it"
                                 if live else "Virtual camera is on. Now start the webcam"))
            return False

        threading.Thread(target=lambda: GLib.idle_add(finish, self.webcam.set_up()), daemon=True).start()

    def on_tick(self, data):
        phones = hub.phones(data)
        live = next((p for p in phones if (p.get("camera") or {}).get("running")), None)
        signature = (bool(phones), str((live or {}).get("camera")))
        if signature == self._signature:
            return
        self._signature = signature
        self.start_button.set_sensitive(bool(phones) and live is None)
        self.stop_button.set_visible(live is not None)
        if live:
            cam = live["camera"]
            mode = self.webcam.mode(cam)
            if mode == "mic":
                self.state_title.set_label(f"Microphone on · {live['name']}")
                self.state_detail.set_label("The phone's camera is off. Pick “PhoneLink Microphone” as the "
                                            "microphone in the other app.")
                return
            self.state_title.set_label(f"Webcam on · {live['name']}")
            parts = ["no microphone"] if mode == "camera" else []
            if cam.get("width"):
                parts.append(f"{cam['width']}×{cam['height']}")
            if cam.get("fps") is not None:
                parts.append(f"{cam['fps']:g} fps")
            if cam.get("latency_ms") is not None:
                parts.append(f"~{cam['latency_ms']} ms")
            if cam.get("facing"):
                parts.append(f"{cam['facing']} camera")
            parts.append(f"to {cam.get('device')}" if cam.get("device") else "preview only")
            self.state_detail.set_label(" · ".join(parts))
        elif phones:
            if self.mode == "mic":
                self.state_title.set_label("Microphone off")
                self.state_detail.set_label(
                    "Starting asks once on the phone. Other apps get “PhoneLink Microphone”; "
                    "the phone's camera stays off.")
                return
            self.state_title.set_label("Camera off")
            self.state_detail.set_label(
                "Starting asks once on the phone. The picture goes to the virtual camera and "
                "a preview window; switch camera, resolution and rotation there or here.")
        else:
            self.state_title.set_label("No phone connected")
            self.state_detail.set_label("Connect a phone to use its camera.")


class MediaPage(Page):
    """Media: control this computer's playback and volume, for real."""

    module_id = "media"

    def __init__(self, window):
        super().__init__(
            window,
            "Media",
            "Playback and volume on this computer, from the same controls the phone uses.",
        )
        self.body.append(theme.alert(
            "Phone audio streaming is not implemented (Phase 8): the current link carries "
            "control messages, not audio. These controls drive this computer's own players.",
            "info"))

        cards = Gtk.Box(spacing=18, homogeneous=True)
        player = theme.panel(hexpand=True)
        player.append(theme.panel_header(
            "Now playing",
            theme.button(icon_name="view-refresh-symbolic", css="flat",
                         tooltip="Refresh player state", on_click=lambda _b: self.refresh())))
        body = Gtk.Box(spacing=18, margin_start=22, margin_end=22, margin_bottom=22)
        art = theme.hue_icon("audio-x-generic-symbolic", "purple", 104, 44)
        art.add_css_class("pl-media-art")
        body.append(art)
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, hexpand=True,
                       valign=Gtk.Align.CENTER)
        self.now_playing = theme.label("No active player", "pl-hero-metric", wrap=True)
        self.player_detail = theme.label("", "pl-dim", wrap=True)
        text.append(self.now_playing)
        text.append(self.player_detail)
        controls = Gtk.Box(spacing=12, margin_top=8)
        self.player_buttons = []
        for icon, action, tip in (
            ("media-skip-backward-symbolic", "previous", "Previous"),
            ("media-playback-start-symbolic", "play-pause", "Play or pause"),
            ("media-skip-forward-symbolic", "next", "Next"),
        ):
            primary = action == "play-pause"
            button = theme.button(icon_name=icon,
                                  css="suggested-action circular" if primary else "flat circular",
                                  tooltip=tip, on_click=lambda _b, a=action: self._player(a))
            button.set_size_request(52 if primary else 42, 52 if primary else 42)
            self.player_buttons.append(button)
            controls.append(button)
        text.append(controls)
        body.append(text)
        player.append(body)
        cards.append(player)

        volume = theme.panel(hexpand=True)
        volume.append(theme.panel_header("Volume"))
        volume_body = Gtk.Box(spacing=18, margin_start=22, margin_end=22, margin_bottom=22)
        volume_body.append(theme.hue_icon("audio-volume-high-symbolic", "teal", 64, 28))
        volume_text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, hexpand=True,
                              valign=Gtk.Align.CENTER)
        self.volume_label = theme.label("Reading volume…", "pl-section-title")
        self.volume_label.set_wrap(True)
        volume_text.append(self.volume_label)
        buttons = Gtk.Box(spacing=8)
        for label, amount, icon in (("Louder", "+5%", "audio-volume-high-symbolic"),
                                    ("Quieter", "-5%", "audio-volume-low-symbolic"),
                                    ("Mute", "toggle", "audio-volume-muted-symbolic")):
            buttons.append(theme.button(label, icon, css="pl-soft",
                                        on_click=lambda _b, a=amount: self._volume(a)))
        volume_text.append(buttons)
        volume_body.append(volume_text)
        volume.append(volume_body)
        cards.append(volume)
        self.body.append(cards)

        self._probe_tools()
        self.refresh()

    def _probe_tools(self):
        player = tool_path("playerctl")
        for button in self.player_buttons:
            button.set_sensitive(bool(player))
            if not player:
                button.set_tooltip_text("Install playerctl to control players")
        if not player:
            self.player_detail.set_label(
                "playerctl is not installed (sudo apt install playerctl).")
        self.volume_tool = "wpctl" if tool_path("wpctl") else (
            "pactl" if tool_path("pactl") else None)
        if self.volume_tool is None:
            self.volume_label.set_label("No volume tool found (wpctl or pactl).")

    def _player(self, action):
        code, out, err = run_quiet("playerctl", action, timeout=6)
        if code != 0:
            self.toast(err or "The player refused the command")
        self.refresh()

    def _volume(self, amount):
        if self.volume_tool is None:
            self.toast("No volume tool is available")
            return
        if self.volume_tool == "wpctl":
            command = ("wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "toggle") \
                if amount == "toggle" else ("wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", amount)
        else:
            command = ("pactl", "set-sink-mute", "@DEFAULT_SINK@", "toggle") \
                if amount == "toggle" else ("pactl", "set-sink-volume", "@DEFAULT_SINK@", amount)
        code, _out, err = run_quiet(*command, timeout=6)
        if code != 0:
            self.toast(err or "The volume command failed")
        self.refresh_volume()

    def refresh(self):
        if not tool_path("playerctl"):
            return
        code, status, _err = run_quiet("playerctl", "status", timeout=5)
        if code != 0 or not status:
            self.now_playing.set_label("No active player")
            self.player_detail.set_label("Start playback in any player to control it here.")
            return
        _code, artist, _ = run_quiet("playerctl", "metadata", "artist", timeout=5)
        _code, title, _ = run_quiet("playerctl", "metadata", "title", timeout=5)
        self.now_playing.set_label(title or "Unknown track")
        self.player_detail.set_label(f"{artist + ' · ' if artist else ''}{status.lower()}")
        self.refresh_volume()

    def refresh_volume(self):
        if self.volume_tool == "wpctl":
            code, out, _ = run_quiet("wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@", timeout=5)
            if code == 0:
                self.volume_label.set_label(out or "Volume unavailable")
        elif self.volume_tool == "pactl":
            code, out, _ = run_quiet("pactl", "get-sink-volume", "@DEFAULT_SINK@", timeout=5)
            if code == 0:
                first = out.splitlines()[0] if out else ""
                self.volume_label.set_label(first or "Volume unavailable")

    def on_show(self):
        self.refresh()
