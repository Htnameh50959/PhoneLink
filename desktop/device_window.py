"""Per-phone device windows.

Each connected (or remembered) phone can have its own top-level window: an
independent, resizable window with the phone's live state, link quality, its own
screen-mirroring session and every action that targets *that* phone. Several
can be open at once, next to the main suite window or without it.

The window polls the receiver on its own timer, so it keeps working when the main
window is closed. Phones are matched by Bluetooth address, so a window that
loses its phone shows it as offline and picks it up again on reconnect.

Every value comes from the receiver's status (``fastlink.Bridge.status``) or the
local state files; anything the phone does not report is shown as such.
"""

import json
import os
import subprocess
import sys
import time

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

import hub  # noqa: E402
import theme  # noqa: E402
from workspaces import confirm, connect_db, list_row, preference, set_preference  # noqa: E402

REFRESH_S = 2
FULL_SIZE = (1000, 700)
MINI_SIZE = (340, 560)


def duration_text(seconds):
    try:
        seconds = int(seconds)
    except (TypeError, ValueError):
        return "—"
    if seconds < 60:
        return f"{seconds} s"
    if seconds < 3600:
        return f"{seconds // 60} min"
    return f"{seconds // 3600} h {seconds % 3600 // 60:02d} min"


def rate_text(kbps):
    try:
        kbps = float(kbps)
    except (TypeError, ValueError):
        return "—"
    return f"{kbps / 1000:.1f} Mb/s" if kbps >= 1000 else f"{kbps:.0f} kb/s"


def mirror_line(mirror):
    """One line describing a live mirror session, from measured values only."""
    if not mirror or not mirror.get("running"):
        return ""
    parts = []
    if mirror.get("width"):
        parts.append(f"{mirror['width']}×{mirror['height']}")
    if mirror.get("fps") is not None:
        parts.append(f"{mirror['fps']:g} fps")
    if mirror.get("kbps") is not None:
        parts.append(rate_text(mirror["kbps"]))
    if mirror.get("latency_ms") is not None:
        parts.append(f"~{mirror['latency_ms']} ms")
    if mirror.get("preset"):
        parts.append(str(mirror["preset"]))
    if mirror.get("decoder"):
        parts.append(mirror["decoder"])
    if mirror.get("recording"):
        parts.append("recording")
    if mirror.get("paused"):
        parts.append("picture frozen")
    if not parts:
        parts.append(f"{hub.human_size(mirror.get('bytes'))} received, waiting for statistics")
    return " · ".join(parts)


def send_files_dialog(parent, phone, toast):
    """Pick files and queue them for one phone through phone_send.py."""
    dialog = Gtk.FileDialog(title="Send to phone", modal=True)

    def chosen(dialog, result):
        try:
            files = dialog.open_multiple_finish(result)
        except GLib.Error:
            return
        paths = [item.get_path() for item in files if item.get_path()]
        if not paths:
            return
        sender = os.path.join(os.path.dirname(os.path.realpath(__file__)), "phone_send.py")
        command = [sys.executable, sender]
        if phone:
            command.extend(["--phone", phone])
        try:
            completed = subprocess.run(command + paths, capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.TimeoutExpired):
            toast("Could not start the transfer")
            return
        try:
            response = json.loads(completed.stdout)
        except ValueError:
            response = {"ok": False, "error": (completed.stderr or "").strip()[:160]}
        if response.get("ok"):
            count = response.get("queued", len(paths))
            toast(f"Sending {count} file{'s' if count != 1 else ''}…")
        else:
            toast(response.get("error") or "Could not send the files")

    dialog.open_multiple(parent, None, chosen)


class DeviceWindow(Adw.ApplicationWindow):
    """A phone in its own window."""

    def __init__(self, app, key, name, on_closed=None):
        super().__init__(application=app, title=name)
        self.add_css_class("pl-root")
        self.key = key
        self.base_name = name
        self.on_closed = on_closed
        self.device = None          # the latest known_devices() row
        self.mini = False
        self._events_signature = None
        self.database = connect_db()
        self.set_size_request(320, 480)
        self._restore_size()

        self.toasts = Adw.ToastOverlay()
        view = Adw.ToolbarView(top_bar_style=Adw.ToolbarStyle.FLAT)
        header = Adw.HeaderBar(css_classes=["pl-headerbar"])
        self.title = Adw.WindowTitle(title=name, subtitle="Looking for the phone…")
        header.set_title_widget(self.title)
        self.mini_button = theme.button(icon_name="view-restore-symbolic", css="flat",
                                        tooltip="Compact window",
                                        on_click=lambda _b: self.set_mini(not self.mini))
        header.pack_start(self.mini_button)
        header.pack_end(theme.button(icon_name="document-edit-symbolic", css="flat",
                                     tooltip="Rename this phone on this computer",
                                     on_click=lambda _b: self._rename()))
        view.add_top_bar(header)

        self.banner = Adw.Banner(title="")
        view.add_top_bar(self.banner)

        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE,
                               transition_duration=150, hhomogeneous=False,
                               vhomogeneous=False)
        self.stack.add_named(self._build_full(), "full")
        self.stack.add_named(self._build_mini(), "mini")
        view.set_content(self.stack)
        self.toasts.set_child(view)
        self.set_content(self.toasts)

        self.timer = GLib.timeout_add_seconds(REFRESH_S, self._tick)
        self.connect("close-request", self._closing)
        self.refresh()

    # ---------------------------------------------------------------- build
    def _build_full(self):
        root = Gtk.Box(spacing=20, margin_top=6, margin_bottom=20, margin_start=20,
                       margin_end=20, css_classes=["pl-page"])

        # Stage: the drawn phone, its mirror session.
        stage = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14, width_request=270)
        self.art_phone = theme.phone_mockup(210, 400)
        self.art_battery = Gtk.Label(label="—", css_classes=["pl-hero-metric"])
        self.art_name = Gtk.Label(label=self.base_name, css_classes=["pl-wall-date"],
                                  wrap=True, justify=Gtk.Justification.CENTER,
                                  max_width_chars=16)
        self.art_state = theme.pill("Offline", "off")
        self.art_state.set_halign(Gtk.Align.CENTER)
        self.art_phone.slot.append(self.art_battery)
        self.art_phone.slot.append(self.art_name)
        self.art_phone.slot.append(self.art_state)
        stage.append(self.art_phone)

        mirror = theme.panel()
        mirror.append(theme.panel_header("Screen mirroring"))
        mirror_body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10,
                              margin_start=22, margin_end=22, margin_bottom=20)
        self.mirror_state = theme.label("Not running", "pl-dim", wrap=True)
        mirror_body.append(self.mirror_state)
        mirror_buttons = Gtk.Box(spacing=8)
        self.mirror_button = theme.button("Mirror screen", "video-display-symbolic",
                                          css="suggested-action",
                                          on_click=lambda _b: self._mirror())
        self.stop_mirror_button = theme.button("Stop", "media-playback-stop-symbolic",
                                               css="flat", on_click=lambda _b: self._stop_mirror())
        mirror_buttons.append(self.mirror_button)
        mirror_buttons.append(self.stop_mirror_button)
        mirror_body.append(mirror_buttons)
        mirror.append(mirror_body)
        stage.append(mirror)
        root.append(stage)

        # Details column.
        column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14, hexpand=True)
        head = theme.card(spacing=12)
        self.name_label = Gtk.Label(label=self.base_name, xalign=0,
                                    css_classes=["pl-page-title"], wrap=True)
        self.model_label = theme.label("", "pl-page-sub", wrap=True)
        self.pills = Gtk.Box(spacing=6)
        head.append(self.name_label)
        head.append(self.model_label)
        head.append(self.pills)
        head.append(theme.separator())
        grid = Gtk.Grid(column_spacing=28, row_spacing=12, column_homogeneous=True)
        self.stats = {}
        for index, (key, label) in enumerate((
                ("battery", "Battery"), ("signal", "Signal"), ("quality", "Link quality"),
                ("rtt", "Round trip"), ("uptime", "Connected for"), ("session", "Session"))):
            widget = theme.stat(label, "—")
            self.stats[key] = widget
            grid.attach(widget, index % 3, index // 3, 1, 1)
        head.append(grid)
        column.append(head)

        actions = theme.panel()
        actions.append(theme.panel_header("Actions"))
        flow = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, column_spacing=10,
                           row_spacing=10, homogeneous=True, min_children_per_line=3,
                           max_children_per_line=3, margin_start=18, margin_end=18,
                           margin_bottom=8)
        self.online_widgets = [self.mirror_button]
        for text, icon, hue, handler, tip in (
                ("Send files", "document-send-symbolic", "orange", self._send_files,
                 "Send files to this phone"),
                ("Send clipboard", "edit-paste-symbolic", "teal", self._send_clipboard,
                 "Put this computer's clipboard text on the phone"),
                ("Ring", "audio-volume-high-symbolic", "amber", self._ring,
                 "Ring the phone at full volume"),
                ("Stop ringing", "audio-volume-muted-symbolic", "red", self._stop_ring, None),
                ("Reconnect", "view-refresh-symbolic", "blue", self._reconnect,
                 "Drop the link and let the phone reconnect"),
        ):
            button = theme.action_tile(text, icon, hue, tooltip=tip,
                                       on_click=lambda _b, h=handler: h())
            self.online_widgets.append(button)
            flow.append(button)
        self.link_button = Gtk.MenuButton(tooltip_text="Open a link on the phone",
                                          css_classes=["pl-action"], valign=Gtk.Align.FILL)
        self.link_button.set_child(theme.action_content("Open link", "mail-send-symbolic",
                                                        "purple"))
        self.link_button.set_popover(self._link_popover())
        self.online_widgets.append(self.link_button)
        flow.append(self.link_button)
        actions.append(flow)
        footer = Gtk.Box(spacing=8, margin_start=18, margin_end=18, margin_bottom=18,
                         margin_top=6)
        media = Gtk.Box(spacing=4, css_classes=["pl-media-pill"], valign=Gtk.Align.CENTER)
        media.append(Gtk.Label(label="Phone media", css_classes=["pl-stat-label"],
                               margin_start=10, margin_end=4))
        for icon, action, tip in (("media-skip-backward-symbolic", "previous", "Previous"),
                                  ("media-playback-start-symbolic", "play_pause", "Play or pause"),
                                  ("media-skip-forward-symbolic", "next", "Next")):
            button = theme.button(icon_name=icon, css="flat circular",
                                  tooltip=f"Phone media: {tip}",
                                  on_click=lambda _b, a=action: self._media(a))
            self.online_widgets.append(button)
            media.append(button)
        footer.append(media)
        footer.append(Gtk.Box(hexpand=True))
        self.disconnect_button = theme.button("Disconnect", "network-offline-symbolic",
                                              css="pl-soft", on_click=lambda _b: self._disconnect())
        self.online_widgets.append(self.disconnect_button)
        footer.append(self.disconnect_button)
        footer.append(theme.button("Remove pairing", "user-trash-symbolic",
                                   css="destructive-action", on_click=lambda _b: self._remove()))
        actions.append(footer)
        column.append(actions)

        lower = Gtk.Box(spacing=14, homogeneous=True)
        quality = theme.panel()
        quality.append(theme.panel_header("Connection quality"))
        self.quality_rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0,
                                    margin_bottom=10)
        quality.append(self.quality_rows)
        lower.append(quality)
        events = theme.panel()
        events.append(theme.panel_header("Link history"))
        self.event_rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0,
                                  margin_bottom=10)
        events.append(self.event_rows)
        lower.append(events)
        column.append(lower)

        root.append(theme.scroll(column))
        return root

    def _build_mini(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=14,
                      margin_bottom=14, margin_start=14, margin_end=14,
                      css_classes=["pl-page"])
        card = theme.card(spacing=8)
        self.mini_name = Gtk.Label(label=self.base_name, css_classes=["title-3"], wrap=True)
        self.mini_battery = Gtk.Label(label="—", css_classes=["pl-hero-metric"])
        self.mini_state = theme.label("", "pl-dim", wrap=True)
        self.mini_state.set_halign(Gtk.Align.CENTER)
        self.mini_state.set_justify(Gtk.Justification.CENTER)
        badge = theme.hue_icon("phone-symbolic", "blue", 56, 26)
        badge.set_halign(Gtk.Align.CENTER)
        card.append(badge)
        card.append(self.mini_name)
        card.append(self.mini_battery)
        card.append(self.mini_state)
        box.append(card)
        grid = Gtk.Grid(column_spacing=8, row_spacing=8, column_homogeneous=True)
        self.mini_buttons = []
        for index, (text, icon, handler) in enumerate((
                ("Mirror", "video-display-symbolic", self._mirror),
                ("Files", "document-send-symbolic", self._send_files),
                ("Clipboard", "edit-paste-symbolic", self._send_clipboard),
                ("Ring", "audio-volume-high-symbolic", self._ring))):
            button = theme.button(text, icon, css="pl-soft", on_click=lambda _b, h=handler: h())
            self.mini_buttons.append(button)
            grid.attach(button, index % 2, index // 2, 1, 1)
        box.append(grid)
        self.mini_mirror = theme.label("", "pl-dim", wrap=True)
        box.append(self.mini_mirror)
        return box

    def _link_popover(self):
        popover = Gtk.Popover()
        row = Gtk.Box(spacing=6, margin_top=8, margin_bottom=8, margin_start=8, margin_end=8)
        self.link_entry = Gtk.Entry(placeholder_text="https://", width_chars=28)
        self.link_entry.connect("activate", lambda _e: self._open_link(popover))
        row.append(self.link_entry)
        row.append(theme.button("Open", css="suggested-action",
                                on_click=lambda _b: self._open_link(popover)))
        popover.set_child(row)
        return popover

    # ------------------------------------------------------------- behaviour
    def set_mini(self, mini):
        self.mini = mini
        self.stack.set_visible_child_name("mini" if mini else "full")
        self.mini_button.set_icon_name("view-fullscreen-symbolic" if mini
                                       else "view-restore-symbolic")
        self.mini_button.set_tooltip_text("Full window" if mini else "Compact window")
        width, height = MINI_SIZE if mini else self._saved_size()
        if not self.is_maximized():
            self.set_default_size(*theme.fit_screen(width, height))

    def toast(self, text):
        if text:
            self.toasts.add_toast(Adw.Toast(title=str(text), timeout=4))

    def phone_id(self):
        return (self.device or {}).get("id")

    def _command(self, payload, ok_message=None):
        if not self.phone_id():
            self.toast("The phone is offline")
            return {"ok": False}
        payload = {**payload, "phone": self.phone_id()}
        response = hub.control(payload)
        if response.get("ok"):
            self.toast(ok_message)
        else:
            self.toast(response.get("error") or "The phone did not answer")
        self.refresh()
        return response

    def _mirror(self):
        self._command({"cmd": "phone_screen"}, "Approve the screen-sharing request on the phone")

    def _stop_mirror(self):
        self._command({"cmd": "stop_mirror"}, "Mirroring stopped")

    def _ring(self):
        self._command({"cmd": "ring"}, "Ringing the phone")

    def _stop_ring(self):
        self._command({"cmd": "stop_ring"}, "Stopped ringing")

    def _media(self, action):
        self._command({"cmd": "phone_media", "action": action}, "Media command sent")

    def _reconnect(self):
        self._command({"cmd": "reconnect_phone"}, "Asked the phone to reconnect")

    def _disconnect(self):
        self._command({"cmd": "disconnect_phone"}, "Phone disconnected")

    def _send_files(self):
        if not self.phone_id():
            self.toast("The phone is offline")
            return
        send_files_dialog(self, self.phone_id(), self.toast)

    def _send_clipboard(self):
        text, error = hub.clip_read()
        if error:
            self.toast(error)
            return
        if not text.strip():
            self.toast("The clipboard has no text")
            return
        self._command({"cmd": "clipboard", "text": text[:100_000]}, "Clipboard sent to the phone")

    def _open_link(self, popover):
        url = self.link_entry.get_text().strip()
        if not url:
            self.toast("Enter a link first")
            return
        if self._command({"cmd": "open_url", "url": url}, "Opening the link on the phone").get("ok"):
            self.link_entry.set_text("")
            popover.popdown()

    def _rename(self):
        address = (self.device or {}).get("address")
        if not address:
            self.toast("This phone has not reported a Bluetooth address yet")
            return
        dialog = Adw.MessageDialog(transient_for=self, modal=True, heading="Rename phone",
                                   body="The name is kept on this computer only. Leave it "
                                        "empty to use the phone's own name.")
        entry = Gtk.Entry(text=self.device.get("name") or "", activates_default=True)
        dialog.set_extra_child(entry)
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("save", "Rename")
        dialog.set_response_appearance("save", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("save")

        def responded(_dialog, response):
            if response != "save":
                return
            try:
                hub.set_display_name(address, entry.get_text())
            except (OSError, ValueError) as error:
                self.toast(str(error))
                return
            self.toast("Phone renamed")
            self.refresh()

        dialog.connect("response", responded)
        dialog.present()

    def _remove(self):
        device = self.device or {}
        address = device.get("address")
        if not address:
            self.toast("This phone has no pairing record on this computer")
            return

        def remove():
            if device.get("online"):
                hub.control({"cmd": "forget_phone", "phone": device.get("id")})
            hub.remove_trusted(address)
            self.toast("Pairing removed; the phone must scan a new code to connect")
            self.refresh()

        confirm(self, "Remove this phone?",
                "Its pairing and session key are deleted from this computer. It cannot "
                "reconnect until it pairs again.", remove)

    # --------------------------------------------------------------- refresh
    def _tick(self):
        self.refresh()
        return GLib.SOURCE_CONTINUE

    def refresh(self, data=None):
        data = data if data is not None else hub.status()
        rows = hub.known_devices(data)
        device = next((row for row in rows if row["key"] == self.key), None)
        if device is None and self.device and self.device.get("id"):
            device = next((row for row in rows if row.get("id") == self.device["id"]), None)
        self.device = device or {"key": self.key, "name": self.base_name, "online": False,
                                 "address": None if self.key.startswith("id:") else self.key}
        self._render(data)

    def _render(self, data):
        device = self.device
        online = bool(device.get("online"))
        phone = device.get("phone") or {}
        report = phone.get("status") or {}
        link = phone.get("link") or {}
        session_info = phone.get("session") or {}
        mirror = phone.get("mirror")
        name = device.get("name") or self.base_name

        self.set_title(name)
        self.name_label.set_label(name)
        self.mini_name.set_label(name)
        self.art_name.set_label(name)
        model = []
        if device.get("phone_name") and device.get("phone_name") != name:
            model.append(device["phone_name"])
        if session_info.get("android"):
            model.append(f"Android {session_info['android']}")
        if session_info.get("app"):
            model.append(f"PhoneLink {session_info['app']}")
        if device.get("address"):
            model.append(device["address"])
        self.model_label.set_label(" · ".join(model) or "Details arrive when the phone connects")

        while (child := self.pills.get_first_child()) is not None:
            self.pills.remove(child)
        theme.set_pill(self.art_state, "Online" if online else "Offline",
                       "good" if online else "off")
        self.art_phone.set_online(online)
        if online:
            self.pills.append(theme.pill("Connected", "good"))
            mode = session_info.get("mode")
            self.pills.append(theme.pill("Session key" if mode == "session" else "Address trust",
                                         "good" if mode == "session" else "warn"))
            if report.get("charging"):
                self.pills.append(theme.pill("Charging", "accent"))
            if mirror and mirror.get("running"):
                self.pills.append(theme.pill("Mirroring", "accent"))
            subtitle = "Connected over Bluetooth"
            self.banner.set_revealed(False)
        else:
            self.pills.append(theme.pill("Offline", "off"))
            summary = hub.session_summary(device.get("address")) if device.get("address") else {}
            last = hub.when(summary.get("last_at")) if summary.get("last_at") else ""
            subtitle = f"Offline · last seen {last}" if last else "Offline"
            self.banner.set_title("Offline. A paired phone reconnects on its own when PhoneLink "
                                  "is running on it and Bluetooth is in range.")
            self.banner.set_revealed(True)
        self.title.set_title(name)
        self.title.set_subtitle(subtitle)

        battery = hub.battery_text(report) if online else "—"
        self.art_battery.set_label(battery.split(" ·")[0] if online else "—")
        self.mini_battery.set_label(self.art_battery.get_label())
        self.mini_state.set_label(subtitle)
        self.stats["battery"].value.set_label(battery)
        signal = report.get("signal")
        self.stats["signal"].value.set_label(str(signal) if online and signal not in (None, "")
                                             else "—")
        verdict = link.get("quality") or {}
        self.stats["quality"].value.set_label(
            (f"{verdict.get('label')}" + (f" ({verdict['score']})" if verdict.get("score")
                                          is not None else "")) if online and verdict else "—")
        rtt = link.get("rtt_ms")
        self.stats["rtt"].value.set_label(f"{rtt} ms" if online and rtt is not None else "—")
        connected_at = link.get("connected_at")
        if online and connected_at:
            self.stats["uptime"].value.set_label(duration_text(time.time() - connected_at))
        else:
            self.stats["uptime"].value.set_label("—")
        mode = session_info.get("mode")
        self.stats["session"].value.set_label(
            {"session": "Key verified", "address": "Address only"}.get(mode, "—") if online else "—")

        for widget in self.online_widgets + self.mini_buttons:
            widget.set_sensitive(online)
        running = bool(mirror and mirror.get("running"))
        self.stop_mirror_button.set_visible(running)
        line = mirror_line(mirror)
        if running:
            started = duration_text(mirror.get("seconds"))
            self.mirror_state.set_label(f"Live for {started}. {line}")
        elif online:
            self.mirror_state.set_label("Not running. Starting asks for approval on the phone; "
                                        "the picture opens in its own window.")
        else:
            self.mirror_state.set_label("Available when the phone is online.")
        self.mini_mirror.set_label(f"Mirroring: {line}" if running else "")
        self._render_quality(online, link, verdict)
        self._render_events(device.get("address"))

    def _render_quality(self, online, link, verdict):
        while (child := self.quality_rows.get_first_child()) is not None:
            self.quality_rows.remove(child)
        if not online or not link:
            text = ("Measured while the phone is connected." if not online else
                    "The running receiver does not report link quality yet. Restart it "
                    "(systemctl --user restart phone-notify) to load this version.")
            note = theme.label(text, "pl-dim", wrap=True)
            note.set_margin_start(16)
            note.set_margin_end(16)
            self.quality_rows.append(note)
            return
        score = verdict.get("score")
        tone = verdict.get("tone") or "off"
        header = list_row(verdict.get("label") or "Measuring…",
                          "Round trips are measured every 10 s over Bluetooth",
                          "network-transmit-receive-symbolic",
                          {"good": "good", "warn": "warn", "error": "error"}.get(tone, "accent"),
                          theme.pill(f"{score}/100" if score is not None else "—",
                                     {"good": "good", "warn": "warn", "error": "warn"}.get(tone, "off")))
        self.quality_rows.append(header)
        if score is not None:
            meter = theme.meter(score / 100)
            meter.set_margin_start(16)
            meter.set_margin_end(16)
            meter.set_margin_bottom(6)
            self.quality_rows.append(meter)
        facts = []
        if link.get("rtt_ms") is not None:
            jitter = link.get("jitter_ms")
            facts.append(("Latency", f"{link['rtt_ms']} ms median"
                          + (f", ±{jitter} ms" if jitter is not None else "")
                          + f" over {link.get('samples')} pings"))
        facts.append(("Unanswered pings", str(link.get("lost", 0))))
        idle = link.get("idle_s")
        facts.append(("Last heard", "just now" if idle is not None and idle < 2 else
                      (f"{idle:.0f} s ago" if idle is not None else "—")))
        facts.append(("Drops in the last hour", str(link.get("drops_last_hour", 0))))
        for title, value in facts:
            self.quality_rows.append(theme.kv(title, value))
        for reason in verdict.get("reasons") or []:
            note = theme.label(reason, "pl-dim", wrap=True)
            note.set_margin_start(16)
            note.set_margin_end(16)
            self.quality_rows.append(note)

    def _render_events(self, address):
        events = hub.session_history(limit=8, address=address) if address else []
        signature = tuple((item.get("at"), item.get("event")) for item in events)
        if signature == self._events_signature:
            return
        self._events_signature = signature
        while (child := self.event_rows.get_first_child()) is not None:
            self.event_rows.remove(child)
        if not events:
            self.event_rows.append(theme.label("No link events recorded for this phone yet.",
                                               "pl-dim", wrap=True))
            self.event_rows.get_last_child().set_margin_start(16)
            return
        icons = {"connected": ("network-wireless-symbolic", "good"),
                 "disconnected": ("network-offline-symbolic", "warn"),
                 "auth_ok": ("security-high-symbolic", "good"),
                 "auth_failed": ("dialog-warning-symbolic", "error"),
                 "rejected": ("dialog-error-symbolic", "error"),
                 "reconnect_requested": ("view-refresh-symbolic", "accent")}
        for item in events:
            icon, tone = icons.get(item.get("event"), ("help-about-symbolic", "accent"))
            title = str(item.get("event") or "event").replace("_", " ").capitalize()
            self.event_rows.append(list_row(title, item.get("detail") or None, icon, tone,
                                            Gtk.Label(label=hub.when(item.get("at")),
                                                      css_classes=["pl-dim"])))

    # ---------------------------------------------------------- persistence
    def _pref_key(self):
        return "device_window:" + self.key

    def _saved_size(self):
        try:
            width, height = (int(part) for part in preference(
                self.database, self._pref_key(), "x".join(map(str, FULL_SIZE))).split("x"))
        except ValueError:
            width, height = FULL_SIZE
        return max(640, width), max(480, height)

    def _restore_size(self):
        self.set_default_size(*theme.fit_screen(*self._saved_size()))

    def _closing(self, *_args):
        if not self.mini:
            width, height = self.get_width(), self.get_height()
            if width and height:
                set_preference(self.database, self._pref_key(), f"{width}x{height}")
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = None
        if self.on_closed:
            self.on_closed(self.key)
        return False
