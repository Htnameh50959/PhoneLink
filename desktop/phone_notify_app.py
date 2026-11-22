#!/usr/bin/env python3
"""PhoneLink — window for the Bluetooth phone-notification receiver.

Shows whether your phone is connected, lets you turn the background receiver
on/off (it also starts at login), and lists recently received notifications.
"""

import datetime
import json
import os
import socket
import subprocess
import sys

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

from notification_policy import load_settings, save_settings

APP_ID = "com.notifybridge.PhoneNotify"
SERVICE = "phone-notify.service"
DATA_DIR = os.path.expanduser("~/.local/share/phone-notify")
LOG_PATH = os.path.join(DATA_DIR, "notifications.jsonl")
STATE_PATH = os.path.join(DATA_DIR, "state.json")
MAX_ROWS = 500

CSS = b"""
.status-card {
    padding: 18px;
    border-radius: 18px;
    border: 1px solid alpha(@window_fg_color, 0.08);
}
.status-icon {
    background: alpha(@accent_bg_color, 0.14);
    border-radius: 16px;
    padding: 10px;
}
.status-dot { border-radius: 999px; min-width: 10px; min-height: 10px; }
.dot-good { background: @success_color; }
.dot-wait { background: @warning_color; }
.dot-off  { background: alpha(@window_fg_color, 0.35); }
"""


def systemctl(*args):
    return subprocess.run(["systemctl", "--user", *args], capture_output=True, text=True)


def read_recent():
    """Last MAX_ROWS notifications, newest first (reads only the end of the file)."""
    try:
        with open(LOG_PATH, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - 2 * 1024 * 1024))
            lines = f.read().splitlines()
    except OSError:
        return []
    items = []
    for raw in reversed(lines):
        try:
            items.append(json.loads(raw))
        except ValueError:
            continue
        if len(items) >= MAX_ROWS:
            break
    return items


def when(iso):
    try:
        t = datetime.datetime.fromisoformat(iso)
    except (TypeError, ValueError):
        return ""
    now = datetime.datetime.now()
    secs = (now - t).total_seconds()
    if secs < 60:
        return "now"
    if secs < 3600:
        return f"{int(secs // 60)} min"
    if t.date() == now.date():
        return t.strftime("%H:%M")
    if (now.date() - t.date()).days == 1:
        return "Yesterday"
    return t.strftime("%d %b")


class Window(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="PhoneLink")
        self.set_default_size(460, 760)
        self._log_sig = None
        self._updating = False

        view = Adw.ToolbarView()
        header = Adw.HeaderBar()
        header.set_title_widget(
            Adw.WindowTitle(title="PhoneLink", subtitle="Phone notifications"))
        view.add_top_bar(header)

        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=20,
                       margin_top=18, margin_bottom=28, margin_start=18, margin_end=18)

        # --- status: the one thing worth looking at first
        status = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=14,
                         css_classes=["card", "status-card"])
        status_icon = Gtk.Image(icon_name=APP_ID, pixel_size=40,
                                valign=Gtk.Align.CENTER, css_classes=["status-icon"])
        status.append(status_icon)

        status_text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3,
                              hexpand=True, valign=Gtk.Align.CENTER)
        self.title = Gtk.Label(css_classes=["title-2"], xalign=0, wrap=True)
        status_text.append(self.title)
        status_line = Gtk.Box(spacing=7, valign=Gtk.Align.CENTER)
        self.dot = Gtk.Box(css_classes=["status-dot"], valign=Gtk.Align.CENTER)
        self.subtitle = Gtk.Label(css_classes=["dim-label", "caption"],
                                  xalign=0, wrap=True)
        status_line.append(self.dot)
        status_line.append(self.subtitle)
        status_text.append(status_line)
        status.append(status_text)

        receive = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3,
                          valign=Gtk.Align.CENTER)
        self.switch = Gtk.Switch(valign=Gtk.Align.CENTER, halign=Gtk.Align.CENTER,
                                 tooltip_text="Receive phone notifications")
        self.switch.connect("notify::active", self._on_toggle)
        receive.append(self.switch)
        receive.append(Gtk.Label(label="Receive", css_classes=["caption", "dim-label"]))
        status.append(receive)
        page.append(status)

        # --- your phone: pair once, then manage the current session
        phone_group = Adw.PreferencesGroup(
            title="Your phone",
            description="Pair once; PhoneLink connects when your phone has something to send.")
        pairing = Adw.ActionRow(
            title="Pair with QR code",
            subtitle="Show this computer's code in the PhoneLink phone app")
        pairing.add_prefix(Gtk.Image(icon_name="qrscanner-symbolic"))
        pairing_button = Gtk.Button(label="Show QR", valign=Gtk.Align.CENTER)
        pairing_button.connect("clicked", self._show_pairing_qr)
        pairing.add_suffix(pairing_button)
        pairing.set_activatable_widget(pairing_button)
        phone_group.add(pairing)

        device_actions = Adw.ActionRow(
            title="Connected phone",
            subtitle="Disconnect this session or remove it from trusted devices")
        disconnect_button = Gtk.Button(label="Disconnect", valign=Gtk.Align.CENTER,
                                       css_classes=["flat"])
        disconnect_button.connect("clicked", self._disconnect_phone)
        forget_button = Gtk.Button(label="Forget", valign=Gtk.Align.CENTER,
                                   css_classes=["destructive-action"])
        forget_button.connect("clicked", self._forget_phone)
        actions = Gtk.Box(spacing=6, valign=Gtk.Align.CENTER)
        actions.append(disconnect_button)
        actions.append(forget_button)
        device_actions.add_suffix(actions)
        phone_group.add(device_actions)

        self.phone_target = Gtk.ComboBoxText()
        self.phone_target.append("", "Most recently connected")
        self.phone_target.set_active_id("")
        self._updating_phone_targets = False
        self.phone_target.connect("changed", self._on_phone_target_changed)
        target_row = Adw.ActionRow(title="Select phone")
        target_row.add_suffix(self.phone_target)
        phone_group.add(target_row)

        self.phone_status_row = Adw.ActionRow(
            title="Phone status",
            subtitle="Battery and signal will appear when the phone reports them")
        self.phone_status_row.add_prefix(Gtk.Image(icon_name="battery-good-symbolic"))
        phone_group.add(self.phone_status_row)
        page.append(phone_group)

        # --- actions sent to the selected phone
        phone_controls = Adw.PreferencesGroup(
            title="Phone controls",
            description="Ring your phone, control its media, share its screen, or open a link.")
        ring = Adw.ActionRow(title="Ring phone", subtitle="Play a sound even when the phone is silent",
                             activatable=True)
        ring.add_prefix(Gtk.Image(icon_name="audio-volume-high-symbolic"))
        ring.connect("activated", self._on_ring_phone)
        ring_stop = Gtk.Button(label="Stop", valign=Gtk.Align.CENTER, css_classes=["flat"])
        ring_stop.connect("clicked", self._on_stop_ringing)
        ring.add_suffix(ring_stop)
        phone_controls.add(ring)

        media = Adw.ActionRow(title="Phone media", subtitle="Control the active media session")
        media_buttons = Gtk.Box(spacing=4, valign=Gtk.Align.CENTER)
        for icon_name, action, tooltip in (
                ("media-skip-backward-symbolic", "previous", "Previous"),
                ("media-playback-start-symbolic", "play_pause", "Play / Pause"),
                ("media-skip-forward-symbolic", "next", "Next")):
            button = Gtk.Button(icon_name=icon_name, tooltip_text=tooltip,
                                valign=Gtk.Align.CENTER, css_classes=["flat"])
            button.connect("clicked", self._on_phone_media, action)
            media_buttons.append(button)
        media.add_suffix(media_buttons)
        phone_controls.add(media)

        show_phone_screen = Adw.ActionRow(
            title="Show phone screen",
            subtitle="Your phone asks for approval before sharing",
            activatable=True)
        show_phone_screen.add_prefix(Gtk.Image(icon_name="phone-symbolic"))
        show_phone_screen.connect("activated", self._on_phone_screen)
        phone_controls.add(show_phone_screen)

        phone_link = Adw.EntryRow(title="Open a link on your phone")
        self.phone_link = phone_link
        open_phone_link = Gtk.Button(label="Open", valign=Gtk.Align.CENTER)
        open_phone_link.connect("clicked", self._on_open_phone_link)
        phone_link.add_suffix(open_phone_link)
        phone_controls.add(phone_link)
        page.append(phone_controls)

        # --- notification rules and device safety
        rules = Adw.PreferencesGroup(
            title="Notification settings",
            description="Optional filters and quiet hours; existing settings remain in effect.")
        mute = Adw.ActionRow(title="Temporary mute",
                             subtitle="Pause desktop notifications for one hour")
        mute_button = Gtk.Button(label="Mute 1 hour", valign=Gtk.Align.CENTER)
        mute_button.connect("clicked", self._mute_for_one_hour)
        mute.add_suffix(mute_button)
        rules.add(mute)

        settings = load_settings()
        filters = Adw.ExpanderRow(
            title="Filters & quiet hours",
            subtitle="Allowed apps, keywords, quiet hours, and canned replies")
        self.allowed_apps = Adw.EntryRow(title="Allowed app package names")
        self.allowed_apps.set_text(", ".join(settings.get("allowed_apps") or []))
        self.allowed_apps.connect("changed", self._save_notification_settings)
        filters.add_row(self.allowed_apps)
        self.blocked_keywords = Adw.EntryRow(title="Filter keywords")
        self.blocked_keywords.set_text(", ".join(settings.get("blocked_keywords") or []))
        self.blocked_keywords.connect("changed", self._save_notification_settings)
        filters.add_row(self.blocked_keywords)
        self.quiet_start = Adw.EntryRow(title="Quiet hours start (HH:MM)")
        self.quiet_start.set_text(settings.get("quiet_start") or "")
        self.quiet_start.connect("changed", self._save_notification_settings)
        filters.add_row(self.quiet_start)
        self.quiet_end = Adw.EntryRow(title="Quiet hours end (HH:MM)")
        self.quiet_end.set_text(settings.get("quiet_end") or "")
        self.quiet_end.connect("changed", self._save_notification_settings)
        filters.add_row(self.quiet_end)
        self.canned_replies = Adw.EntryRow(title="Canned replies")
        self.canned_replies.set_text(", ".join(settings.get("canned_replies") or []))
        self.canned_replies.connect("changed", self._save_notification_settings)
        filters.add_row(self.canned_replies)
        rules.add(filters)

        safety = Adw.ExpanderRow(
            title="Privacy & safety",
            subtitle="Disconnect locking and image clipboard sync")
        self.lock_on_disconnect = Adw.SwitchRow(
            title="Lock this PC when the phone disconnects",
            subtitle="Bluetooth interruptions can also trigger a lock")
        self.lock_on_disconnect.set_active(bool(settings.get("lock_on_disconnect")))
        self.lock_on_disconnect.connect("notify::active", self._save_notification_settings)
        safety.add_row(self.lock_on_disconnect)
        self.image_clipboard_sync = Adw.SwitchRow(
            title="Sync image clipboard",
            subtitle="Copy supported images between this PC and the selected phone")
        self.image_clipboard_sync.set_active(bool(settings.get("clipboard_image_sync", True)))
        self.image_clipboard_sync.connect("notify::active", self._save_notification_settings)
        safety.add_row(self.image_clipboard_sync)
        rules.add(safety)
        page.append(rules)

        # --- files over Wi-Fi Direct
        files = Adw.PreferencesGroup(
            title="Files",
            description="Over Wi-Fi Direct; no shared network needed.")
        self.xfer = Adw.ActionRow(title="Transfer", visible=False)
        self.xfer_icon = Gtk.Image(icon_name="go-up-symbolic")
        self.xfer.add_prefix(self.xfer_icon)
        self.xfer_bar = Gtk.ProgressBar(valign=Gtk.Align.CENTER, hexpand=True,
                                        width_request=140)
        self.xfer.add_suffix(self.xfer_bar)
        self.xfer_cancel = Gtk.Button(label="Cancel", valign=Gtk.Align.CENTER,
                                      css_classes=["flat"])
        self.xfer_cancel.connect("clicked", self._on_cancel_transfer)
        self.xfer.add_suffix(self.xfer_cancel)
        files.add(self.xfer)
        GLib.timeout_add(600, self._poll_transfer)

        send = Adw.ActionRow(title="Send files to phone",
                             subtitle="They arrive in Download/PhoneLink",
                             activatable=True)
        send.add_prefix(Gtk.Image(icon_name="document-send-symbolic"))
        send.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))
        send.connect("activated", self._on_send_files)
        files.add(send)

        folder = Adw.ActionRow(title="Received files", subtitle="~/Downloads/Phone",
                               activatable=True)
        folder.add_prefix(Gtk.Image(icon_name="folder-download-symbolic"))
        folder.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))
        folder.connect("activated", self._open_received)
        files.add(folder)
        page.append(files)

        # --- recent notifications
        self.recent = Adw.PreferencesGroup(title="Recent notifications")
        header_actions = Gtk.Box(spacing=4, valign=Gtk.Align.CENTER)
        self.history_app_filter = Gtk.ComboBoxText(valign=Gtk.Align.CENTER,
                                                   tooltip_text="Filter by app")
        self.history_app_filter.connect("changed", self._render_history)
        header_actions.append(self.history_app_filter)
        clear = Gtk.Button(icon_name="user-trash-symbolic", tooltip_text="Clear history",
                           valign=Gtk.Align.CENTER, css_classes=["flat"])
        clear.connect("clicked", self._on_clear)
        header_actions.append(clear)
        self.recent.set_header_suffix(header_actions)

        self.history_search = Adw.EntryRow(title="Search notification history")
        self.history_search.connect("changed", self._render_history)
        self.recent.add(self.history_search)
        self._recent_items = []
        self._updating_app_filter = False
        self.list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE,
                                css_classes=["boxed-list"])
        self.recent.add(self.list)
        page.append(self.recent)

        clamp = Adw.Clamp(maximum_size=560, child=page)
        scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, child=clamp)
        view.set_content(scroll)

        self.toasts = Adw.ToastOverlay(child=view)
        self.set_content(self.toasts)

        self.refresh()
        GLib.timeout_add_seconds(2, self._tick)

    # ------------------------------------------------------------ updates --
    def _tick(self):
        self.refresh()
        return GLib.SOURCE_CONTINUE

    def refresh(self):
        active = systemctl("is-active", SERVICE).stdout.strip() == "active"
        self._updating = True
        self.switch.set_active(active)
        self._updating = False

        phones = []
        if active:
            try:
                with open(STATE_PATH, encoding="utf-8") as f:
                    phones = json.load(f).get("phones", [])
            except (OSError, ValueError):
                pass

        for c in ("dot-good", "dot-wait", "dot-off"):
            self.dot.remove_css_class(c)
        if not active:
            self.title.set_label("Receiver off")
            self.subtitle.set_label("Turn it on to receive notifications")
            self.dot.add_css_class("dot-off")
        elif phones:
            self.title.set_label(", ".join(phones))
            self.subtitle.set_label("Connected — notifications are flowing")
            self.dot.add_css_class("dot-good")
        else:
            self.title.set_label("Waiting for phone")
            self.subtitle.set_label("Connects when your phone sends something")
            self.dot.add_css_class("dot-wait")

        self._refresh_list()

    def _refresh_list(self):
        try:
            st = os.stat(LOG_PATH)
            sig = (st.st_size, st.st_mtime, datetime.datetime.now().minute)
        except OSError:
            sig = None
        if sig == self._log_sig:
            return
        self._log_sig = sig
        self._recent_items = read_recent()
        selected = self.history_app_filter.get_active_id() or ""
        packages = {}
        for item in self._recent_items:
            package = item.get("package") or ""
            if package:
                packages[package] = item.get("app") or package
        self._updating_app_filter = True
        self.history_app_filter.remove_all()
        self.history_app_filter.append("", "All apps")
        for package, label in sorted(packages.items(), key=lambda entry: entry[1].casefold()):
            self.history_app_filter.append(package, label)
        self.history_app_filter.set_active_id(selected if selected in packages else "")
        self._updating_app_filter = False
        self._render_history()

    def _render_history(self, *_args):
        if self._updating_app_filter:
            return
        self.list.remove_all()
        items = self._recent_items
        query = self.history_search.get_text().strip().casefold()
        app = self.history_app_filter.get_active_id() or ""
        if app:
            items = [item for item in items if item.get("package") == app]
        if query:
            items = [item for item in items if query in " ".join(
                str(item.get(field) or "") for field in ("app", "package", "title", "text", "phone")
            ).casefold()]
        if not items:
            row = Adw.ActionRow(title="Nothing received yet",
                                subtitle="Tap “Send test” in the phone app to try it")
            row.add_prefix(Gtk.Image(icon_name="mail-unread-symbolic"))
            self.list.append(row)
            return
        for n in items:
            app = n.get("app") or n.get("package") or "Phone"
            title = n.get("title") or app
            text = n.get("text") or ""
            device = n.get("device") or n.get("phone") or ""
            details = " · ".join(part for part in (device, app, text) if part)
            row = Adw.ActionRow(title=GLib.markup_escape_text(title),
                                subtitle=GLib.markup_escape_text(details),
                                subtitle_lines=2)
            row.add_prefix(Adw.Avatar(size=36, text=app, show_initials=True))
            row.add_suffix(Gtk.Label(label=when(n.get("received")), css_classes=["dim-label", "caption"]))
            if n.get("key"):
                actions = Gtk.Box(spacing=4, valign=Gtk.Align.CENTER)
                if n.get("canOpen"):
                    open_button = Gtk.Button(label="Open", css_classes=["flat"])
                    open_button.connect("clicked", self._notification_action_clicked, n, "open")
                    actions.append(open_button)
                if n.get("canReply"):
                    reply_button = Gtk.Button(label="Reply", css_classes=["flat"])
                    reply_button.connect("clicked", self._reply_to_notification, n)
                    actions.append(reply_button)
                if n.get("canDismiss", True):
                    dismiss_button = Gtk.Button(label="Dismiss", css_classes=["flat"])
                    dismiss_button.connect("clicked", self._notification_action_clicked, n, "dismiss")
                    actions.append(dismiss_button)
                if actions.get_first_child():
                    row.add_suffix(actions)
            self.list.append(row)

    # ------------------------------------------------------------ actions --
    @staticmethod
    def _bluetooth_address():
        try:
            with open("/sys/class/bluetooth/hci0/address", encoding="ascii") as address_file:
                address = address_file.read().strip().upper()
                if address:
                    return address
        except OSError:
            pass
        try:
            result = subprocess.run(
                ["bluetoothctl", "show"], capture_output=True, text=True, timeout=5)
            for line in result.stdout.splitlines():
                if "Controller " in line:
                    address = line.split()[1].strip().upper()
                    if address:
                        return address
        except (OSError, subprocess.TimeoutExpired):
            pass
        return None

    def _show_pairing_qr(self, _button):
        address = self._bluetooth_address()
        if not address:
            self.toasts.add_toast(Adw.Toast(
                title="Bluetooth address unavailable. Turn on Bluetooth and try again.",
                timeout=6))
            return
        try:
            import qrcode
        except ImportError:
            self.toasts.add_toast(Adw.Toast(
                title="QR support is missing. Install python3-qrcode.",
                timeout=8))
            return

        content = f"BTPAIR|{address}|PhoneLink-PC"
        os.makedirs(DATA_DIR, exist_ok=True)
        qr_path = os.path.join(DATA_DIR, "pairing-qr.png")
        qrcode.make(content).save(qr_path)

        dialog = Gtk.Window(title="Pair PhoneLink", transient_for=self, modal=True)
        dialog.set_default_size(380, 500)
        box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL, spacing=12,
            margin_top=24, margin_bottom=24, margin_start=24, margin_end=24)
        image = Gtk.Image.new_from_file(qr_path)
        image.set_pixel_size(320)
        box.append(image)
        label = Gtk.Label(
            label=content, selectable=True, wrap=True,
            justify=Gtk.Justification.CENTER, css_classes=["monospace"])
        box.append(label)
        hint = Gtk.Label(
            label="Open PhoneLink on the phone and choose Scan QR code.",
            wrap=True, justify=Gtk.Justification.CENTER)
        box.append(hint)
        close = Gtk.Button(label="Close", halign=Gtk.Align.CENTER)
        close.connect("clicked", lambda _button: dialog.close())
        box.append(close)
        dialog.set_child(box)
        dialog.present()

    def _disconnect_phone(self, _button):
        response = self._control_request({
            "cmd": "disconnect_phone",
            "phone": self._selected_phone(),
        })
        message = "Phone disconnected" if response.get("ok") \
            else response.get("error") or "Couldn't disconnect phone"
        self.toasts.add_toast(Adw.Toast(title=message, timeout=5))

    def _forget_phone(self, _button):
        response = self._control_request({
            "cmd": "forget_phone",
            "phone": self._selected_phone(),
        })
        message = "Phone forgotten" if response.get("ok") \
            else response.get("error") or "Couldn't forget phone"
        self.toasts.add_toast(Adw.Toast(title=message, timeout=5))

    def _save_notification_settings(self, *_args):
        settings = load_settings()
        settings["allowed_apps"] = self._split_setting(self.allowed_apps.get_text())
        settings["blocked_keywords"] = self._split_setting(self.blocked_keywords.get_text())
        settings["quiet_start"] = self.quiet_start.get_text().strip()
        settings["quiet_end"] = self.quiet_end.get_text().strip()
        settings["canned_replies"] = self._split_setting(self.canned_replies.get_text())[:5]
        settings["lock_on_disconnect"] = self.lock_on_disconnect.get_active()
        settings["clipboard_image_sync"] = self.image_clipboard_sync.get_active()
        try:
            save_settings(settings)
        except OSError as error:
            self.toasts.add_toast(Adw.Toast(title=f"Couldn't save settings: {error}"))

    @staticmethod
    def _split_setting(value):
        return [item.strip() for item in value.split(",") if item.strip()]

    def _mute_for_one_hour(self, _button):
        settings = load_settings()
        settings["mute_until"] = datetime.datetime.now().timestamp() + 3600
        try:
            save_settings(settings)
        except OSError as error:
            self.toasts.add_toast(Adw.Toast(title=f"Couldn't mute notifications: {error}"))
            return
        self.toasts.add_toast(Adw.Toast(title="Notifications muted for one hour"))

    def _on_ring_phone(self, _row):
        response = self._control_request({"cmd": "ring", "phone": self._selected_phone()})
        message = "Ringing your phone…" if response.get("ok") \
            else response.get("error") or "Couldn't ring the phone"
        self.toasts.add_toast(Adw.Toast(title=message, timeout=5))

    def _on_stop_ringing(self, _button):
        response = self._control_request({"cmd": "stop_ring", "phone": self._selected_phone()})
        message = "Stopped ringing" if response.get("ok") \
            else response.get("error") or "Couldn't stop ringing"
        self.toasts.add_toast(Adw.Toast(title=message, timeout=5))

    def _on_phone_media(self, _button, action):
        response = self._control_request({"cmd": "phone_media", "action": action,
                                          "phone": self._selected_phone()})
        message = "Phone media command sent" if response.get("ok") \
            else response.get("error") or "Couldn't control phone media"
        self.toasts.add_toast(Adw.Toast(title=message, timeout=5))

    def _on_phone_screen(self, _row):
        response = self._control_request({"cmd": "phone_screen", "phone": self._selected_phone()})
        message = "Approve the screen-sharing request on your phone" if response.get("ok") \
            else response.get("error") or "Couldn't reach the phone"
        self.toasts.add_toast(Adw.Toast(title=message, timeout=6))

    def _notification_action_clicked(self, _button, notification, action):
        response = self._send_notification_action(notification, action)
        if not response.get("ok"):
            self.toasts.add_toast(Adw.Toast(title=response.get("error") or "Couldn't reach the phone"))

    def _reply_to_notification(self, _button, notification):
        dialog = Gtk.Dialog(title="Reply", transient_for=self, modal=True)
        dialog.add_button("Cancel", Gtk.ResponseType.CANCEL)
        dialog.add_button("Send", Gtk.ResponseType.ACCEPT)
        entry = Gtk.Entry(placeholder_text="Write a reply", activates_default=True)
        dialog.set_default_response(Gtk.ResponseType.ACCEPT)
        dialog.get_content_area().append(entry)

        def respond(window, result):
            if result == Gtk.ResponseType.ACCEPT:
                text = entry.get_text().strip()
                if text:
                    response = self._send_notification_action(notification, "reply", text)
                    message = "Reply sent" if response.get("ok") else response.get("error") or "Couldn't send reply"
                    self.toasts.add_toast(Adw.Toast(title=message))
            window.destroy()

        dialog.connect("response", respond)
        dialog.present()

    @staticmethod
    def _send_notification_action(notification, action, text=""):
        try:
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.settimeout(3)
            s.connect(os.path.join(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}",
                                   "phone-notify.sock"))
            with s:
                s.sendall((json.dumps({"cmd": "notification_action", "phone": notification.get("phone_id"),
                                       "key": notification.get("key"),
                                       "action": action, "text": text}) + "\n").encode())
                return json.loads(s.makefile("rb").readline() or b"{}")
        except (OSError, ValueError):
            return {"ok": False, "error": "The receiver isn't running"}

    def _on_toggle(self, row, _pspec):
        if self._updating:
            return
        if row.get_active():
            r = systemctl("enable", "--now", SERVICE)
            msg = "Receiver on — starts automatically at login"
        else:
            r = systemctl("disable", "--now", SERVICE)
            msg = "Receiver off"
        if r.returncode != 0:
            msg = f"Couldn't change the receiver: {r.stderr.strip()[:120]}"
        self.toasts.add_toast(Adw.Toast(title=msg))
        self.refresh()

    def _poll_transfer(self):
        """Show transfer progress and phone status (from the receiver's control socket)."""
        resp = None
        try:
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.settimeout(0.3)
            s.connect(os.path.join(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}",
                                   "phone-notify.sock"))
            with s:
                s.sendall(b'{"cmd": "status"}\n')
                resp = json.loads(s.makefile("rb").readline() or b"{}")
        except (OSError, ValueError):
            resp = None
        p = (resp or {}).get("progress")
        self.xfer.set_visible(bool(p))
        self.xfer_cancel.set_visible(bool(p) and not p.get("finished"))
        if p:
            sending = p["direction"] == "send"
            frac = p["done"] / p["total"] if p["total"] else 0
            files = f" · {p['files']} files" if p["files"] > 1 else ""
            if p["finished"]:
                done = ("Not sent" if p["failed"] else "Sent") if sending \
                    else ("Not received" if p["failed"] else "Received")
                self.xfer.set_title(done + files)
                self.xfer.set_subtitle("")
                self.xfer_icon.set_from_icon_name("dialog-error-symbolic" if p["failed"] else "object-select-symbolic")
                self.xfer_bar.set_fraction(1.0 if not p["failed"] else frac)
            else:
                self.xfer.set_title(f"{'Sending to' if sending else 'Receiving from'} {p['peer']}{files}")
                left = p.get("seconds_left")
                eta = f" · about {left} s left" if left is not None and left > 1 else ""
                self.xfer.set_subtitle(f"{int(frac * 100)}% · {p['speed']}{eta}")
                self.xfer_icon.set_from_icon_name("go-up-symbolic" if sending else "go-down-symbolic")
                self.xfer_bar.set_fraction(frac)
        self._update_phone_status((resp or {}).get("phone_status") or {})
        self._update_phone_targets((resp or {}).get("phones") or [])
        return True

    def _selected_phone(self):
        return self.phone_target.get_active_id() or None

    def _update_phone_targets(self, phones):
        selected = self.phone_target.get_active_id() or ""
        self._updating_phone_targets = True
        self.phone_target.remove_all()
        self.phone_target.append("", "Most recently connected")
        for phone in phones:
            self.phone_target.append(str(phone.get("id")), str(phone.get("name") or phone.get("id")))
        if selected and any(str(phone.get("id")) == selected for phone in phones):
            self.phone_target.set_active_id(selected)
        else:
            self.phone_target.set_active_id("")
        self._updating_phone_targets = False
        current = next((phone for phone in phones if str(phone.get("id")) == self._selected_phone()), None)
        if current:
            self._update_phone_status(current.get("status") or {})

    def _on_phone_target_changed(self, *_args):
        if self._updating_phone_targets:
            return
        response = self._control_request({"cmd": "select_phone", "phone": self._selected_phone()})
        if not response.get("ok"):
            self.toasts.add_toast(Adw.Toast(title=response.get("error") or "Couldn't select phone"))

    def _update_phone_status(self, st):
        batt = st.get("battery")
        if batt is None:
            self.phone_status_row.set_subtitle("Battery and signal will appear when the phone reports them")
            return
        parts = [f"Battery {int(batt)}%{' (charging)' if st.get('charging') else ''}"]
        sig = st.get("signal")
        if sig not in (None, ""):
            parts.append(f"Signal {sig}")
        self.phone_status_row.set_subtitle(" · ".join(parts))

    def _on_open_phone_link(self, _widget, *_args):
        url = self.phone_link.get_text().strip()
        response = self._control_request({"cmd": "open_url", "url": url,
                                          "phone": self._selected_phone()})
        message = "Opening link on your phone" if response.get("ok") \
            else response.get("error") or "Couldn't open link"
        self.toasts.add_toast(Adw.Toast(title=message, timeout=5))

    def _on_cancel_transfer(self, _button):
        response = self._control_request({"cmd": "cancel_transfer"})
        message = "Transfer cancelled" if response.get("ok") \
            else response.get("error") or "Couldn't cancel transfer"
        self.toasts.add_toast(Adw.Toast(title=message, timeout=5))

    @staticmethod
    def _control_request(request):
        try:
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.settimeout(3)
            s.connect(os.path.join(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}",
                                   "phone-notify.sock"))
            with s:
                s.sendall((json.dumps(request) + "\n").encode())
                return json.loads(s.makefile("rb").readline() or b"{}")
        except (OSError, ValueError):
            return {"ok": False, "error": "The receiver isn't running"}

    def _open_received(self, _row):
        path = os.path.expanduser("~/Downloads/Phone")
        os.makedirs(path, exist_ok=True)
        subprocess.Popen(["xdg-open", path])

    def _on_send_files(self, _row):
        dialog = Gtk.FileDialog(title="Send to phone", modal=True)
        dialog.open_multiple(self, None, self._on_files_chosen)

    def _on_files_chosen(self, dialog, result):
        try:
            chosen = dialog.open_multiple_finish(result)
        except GLib.Error:
            return  # cancelled
        paths = [f.get_path() for f in chosen if f.get_path()]
        if not paths:
            return
        sender = os.path.join(os.path.dirname(os.path.realpath(__file__)), "phone_send.py")
        phone = self._selected_phone()
        command = [sys.executable, sender]
        if phone:
            command.extend(["--phone", phone])
        r = subprocess.run(command + paths, capture_output=True, text=True)
        try:
            resp = json.loads(r.stdout)
        except ValueError:
            resp = {"ok": False, "error": r.stderr.strip()[:160]}
        if resp.get("ok"):
            n = resp.get("queued", len(paths))
            msg = f"Sending {n} file{'s' if n != 1 else ''} over Wi-Fi Direct…"
        else:
            msg = resp.get("error") or "Couldn't send"
        self.toasts.add_toast(Adw.Toast(title=msg, timeout=5))

    def _on_clear(self, _btn):
        try:
            open(LOG_PATH, "w").close()
        except OSError as error:
            self.toasts.add_toast(Adw.Toast(title=f"Couldn't clear history: {error}"))
            return
        self._log_sig = None
        self._refresh_list()
        self.toasts.add_toast(Adw.Toast(title="History cleared"))


class App(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID)

    def do_startup(self):
        Adw.Application.do_startup(self)
        css = Gtk.CssProvider()
        css.load_from_string(CSS.decode())
        from gi.repository import Gdk
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

    def do_activate(self):
        win = self.get_active_window() or Window(self)
        win.present()


if __name__ == "__main__":
    sys.exit(App().run(sys.argv))
