"""Cross-screen collaboration, mirroring, extension, input sharing, remote PC."""

import os
import subprocess
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk  # noqa: E402

import discovery  # noqa: E402
import hub  # noqa: E402
import plain_session  # noqa: E402
import switch_system  # noqa: E402
import theme  # noqa: E402
import wake  # noqa: E402
from device_window import duration_text, mirror_line  # noqa: E402
from workspaces import (  # noqa: E402
    Page, capability_group, confirm, connect_db, iso_now, list_row, run_quiet, stat_strip,
    tool_path,
)


def device_art(first_letter="P", width=112, height=182):
    """The shared drawn phone (theme.phone_mockup), not an image asset."""
    return theme.phone_mockup(width, height, "" if first_letter == "P" else first_letter)


class DevicesPage(Page):
    """Cross-Screen Collaboration: every known phone, its link and its pairing.

    Lists connected phones and trusted phones that are offline (from
    trusted.json), shows the selected phone's live link quality and opens any
    phone in its own window. Below 1360 px the pairing column moves under the
    main column instead of forcing the window wider."""

    module_id = "devices"

    def __init__(self, window):
        super().__init__(
            window,
            "Devices",
            "Pair once, then PhoneLink reconnects to your phones on their own.",
            theme.button("Pair a device", "view-grid-symbolic", css="suggested-action",
                         on_click=lambda _b: window.show_pairing()),
        )
        self._rows_signature = None
        self._status = {}
        self.selected_key = None
        self.current = None
        self.compact = False

        self.columns = Gtk.Box(spacing=16, vexpand=True)

        # ------------------------------------------------------------ left
        self.left = theme.panel(vexpand=True, width=260)
        self.left.append(theme.panel_header(
            "My devices", theme.button(icon_name="bluetooth-symbolic", css="flat",
                                       tooltip="Phones paired in Bluetooth settings",
                                       on_click=self._scan_paired)))
        self.device_list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2,
                                   margin_start=6, margin_end=6, margin_bottom=8)
        self.left.append(theme.scroll(self.device_list))
        self.columns.append(self.left)

        # ---------------------------------------------------------- centre
        self.centre = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14, hexpand=True)

        self.hero = theme.card(spacing=16)
        hero_top = Gtk.Box(spacing=18)
        hero_top.append(device_art())
        hero_text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5,
                            hexpand=True, valign=Gtk.Align.CENTER)
        self.device_name = Gtk.Label(label="No phone yet", xalign=0,
                                     css_classes=["title-2"], wrap=True)
        self.device_state = Gtk.Label(label="Pair a phone to begin", xalign=0,
                                      css_classes=["pl-page-sub"], wrap=True)
        self.hero_pill_row = Gtk.Box(spacing=6)
        hero_text.append(self.device_name)
        hero_text.append(self.device_state)
        hero_text.append(self.hero_pill_row)
        hero_top.append(hero_text)
        self.hero.append(hero_top)

        self.battery_stat = theme.stat("Battery", "—")
        self.signal_stat = theme.stat("Signal", "—")
        self.quality_stat = theme.stat("Link quality", "—")
        self.rtt_stat = theme.stat("Round trip", "—")
        self.hero.append(theme.separator())
        self.hero.append(stat_strip(self.battery_stat, self.signal_stat,
                                    self.quality_stat, self.rtt_stat))

        action_row = Gtk.Box(spacing=8, margin_top=2)
        self.open_button = theme.button("Open window", "window-new-symbolic",
                                        css="suggested-action",
                                        tooltip="This phone in its own window",
                                        on_click=lambda _b: self._open_window())
        self.mirror_button = theme.button("Mirror", "video-display-symbolic",
                                          on_click=lambda _b: self.command(
                                              {"cmd": "phone_screen", "phone": self.phone()},
                                              "Approve the screen-sharing request on the phone"))
        self.files_button = theme.button("Send files", "document-send-symbolic",
                                         on_click=lambda _b: self.window.send_files(self.phone()))
        action_row.append(self.open_button)
        action_row.append(self.mirror_button)
        action_row.append(self.files_button)
        action_row.append(Gtk.Box(hexpand=True))
        self.more_button = Gtk.MenuButton(icon_name="view-more-symbolic", css_classes=["flat"],
                                          tooltip_text="More actions", valign=Gtk.Align.CENTER)
        self.more_button.set_popover(self._more_popover())
        action_row.append(self.more_button)
        self.hero.append(action_row)
        self.centre.append(self.hero)

        controls = theme.panel()
        controls.append(theme.panel_header("Phone controls"))
        self.control_rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0,
                                    margin_bottom=8)
        controls.append(self.control_rows)
        self.centre.append(controls)

        capabilities = theme.panel()
        capabilities.append(theme.panel_header("Reported by the phone"))
        self.report_rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0,
                                   margin_bottom=8)
        capabilities.append(self.report_rows)
        self.centre.append(capabilities)
        self.columns.append(self.centre)

        # ----------------------------------------------------------- right
        self.right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, width_request=320)
        pairing_panel = theme.panel()
        pairing_panel.append(theme.panel_header("Pair a device"))
        pairing = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10,
                          margin_start=14, margin_end=14, margin_bottom=14)
        pairing.append(theme.label(
            "The code carries a 256-bit session key, so later reconnects are "
            "authenticated as well as address-checked. Pair once in Bluetooth too.",
            "pl-dim", wrap=True))
        pairing.append(theme.button("Show pairing QR code", "view-grid-symbolic",
                                    css="suggested-action",
                                    on_click=lambda _b: self.window.show_pairing()))
        pairing_panel.append(pairing)
        self.right.append(pairing_panel)
        self.right.append(self._build_computer())
        methods_panel = theme.panel()
        methods_panel.append(theme.panel_header("Connection methods"))
        self.methods = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0,
                               margin_bottom=8)
        methods_panel.append(self.methods)
        self.right.append(methods_panel)
        self.columns.append(self.right)

        self.body.append(self.columns)

        self._build_controls()
        self._build_methods()
        self.set_compact(window.compact)
        self.on_tick(hub.status())

    # ------------------------------------------------------------- layout
    def set_compact(self, compact):
        """Narrow windows: the pairing column goes under the main column."""
        if compact == self.compact and self.right.get_parent() is not None:
            return
        self.compact = compact
        parent = self.right.get_parent()
        if parent is not None:
            parent.remove(self.right)
        if compact:
            self.right.set_size_request(-1, -1)
            self.centre.append(self.right)
        else:
            self.right.set_size_request(320, -1)
            self.columns.append(self.right)

    def _more_popover(self):
        popover = Gtk.Popover()
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, margin_top=6,
                      margin_bottom=6, margin_start=6, margin_end=6)
        self.more_items = []
        for text, icon, handler in (
                ("Ring phone", "audio-volume-high-symbolic",
                 lambda: self.command({"cmd": "ring", "phone": self.phone()}, "Ringing your phone")),
                ("Stop ringing", "audio-volume-muted-symbolic",
                 lambda: self.command({"cmd": "stop_ring", "phone": self.phone()}, "Stopped ringing")),
                ("Turn hotspot on", "network-wireless-hotspot-symbolic",
                 lambda: self.command({"cmd": "hotspot", "on": True, "phone": self.phone()},
                                      "Asked the phone to turn its hotspot on")),
                ("Turn hotspot off", "network-wireless-offline-symbolic",
                 lambda: self.command({"cmd": "hotspot", "on": False, "phone": self.phone()},
                                      "Asked the phone to turn its hotspot off")),
                ("Reconnect", "view-refresh-symbolic",
                 lambda: self.command({"cmd": "reconnect_phone", "phone": self.phone()},
                                      "Asked the phone to reconnect")),
                ("Disconnect", "network-offline-symbolic",
                 lambda: self.command({"cmd": "disconnect_phone", "phone": self.phone()},
                                      "Phone disconnected")),
                ("Rename on this computer", "document-edit-symbolic", self._rename),
                ("Remove pairing", "user-trash-symbolic", self._remove)):
            item = theme.button(text, icon, css="flat",
                                on_click=lambda _b, h=handler: (popover.popdown(), h()))
            item.get_child().set_halign(Gtk.Align.START)
            self.more_items.append((text, item))
            box.append(item)
        popover.set_child(box)
        return popover

    # ------------------------------------------------------------- building
    def _build_controls(self):
        buttons = Gtk.Box(spacing=4, valign=Gtk.Align.CENTER)
        self.online_controls = []
        for icon, action, tip in (
            ("media-skip-backward-symbolic", "previous", "Previous"),
            ("media-playback-start-symbolic", "play_pause", "Play or pause"),
            ("media-skip-forward-symbolic", "next", "Next"),
        ):
            button = theme.button(icon_name=icon, css="flat", tooltip=tip,
                                  on_click=lambda _b, a=action: self.command(
                                      {"cmd": "phone_media", "action": a,
                                       "phone": self.phone()}, "Media command sent"))
            self.online_controls.append(button)
            buttons.append(button)
        self.control_rows.append(list_row(
            "Phone media", "Control the active media session on the phone",
            "audio-x-generic-symbolic", "accent", buttons))

        link_row = Gtk.Box(spacing=8, css_classes=["pl-row"])
        link_row.append(theme.icon_tile("mail-send-symbolic", "accent", 18, 34))
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
        text.append(Gtk.Label(label="Open a link on the phone", xalign=0))
        text.append(Gtk.Label(label="HTTP and HTTPS only", xalign=0,
                              css_classes=["pl-dim"]))
        link_row.append(text)
        self.link_entry = Gtk.Entry(placeholder_text="https://", width_chars=14, hexpand=True)
        self.link_entry.connect("activate", self._open_link)
        link_row.append(self.link_entry)
        open_button = theme.button("Open", on_click=self._open_link)
        self.online_controls.extend([self.link_entry, open_button])
        link_row.append(open_button)
        self.control_rows.append(link_row)

        clip = theme.button("Send", css="flat", on_click=lambda _b: self._send_clipboard())
        self.online_controls.append(clip)
        self.control_rows.append(list_row(
            "Send clipboard", "Put this computer's clipboard text on the phone",
            "edit-paste-symbolic", "accent", clip))

    def _build_computer(self):
        """Adapter state and discovery actions for this computer, read live."""
        self.computer = theme.panel()
        self.computer.append(theme.panel_header("This computer"))
        self.computer_rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0,
                                     margin_bottom=8)
        self.computer.append(self.computer_rows)
        actions = Gtk.Box(spacing=6, margin_start=12, margin_end=12, margin_bottom=12)
        self.discover_button = theme.button("Make discoverable", "bluetooth-symbolic",
                                           css="flat", on_click=self._toggle_discoverable)
        actions.append(self.discover_button)
        actions.append(theme.button("Scan network", "network-wireless-symbolic", css="flat",
                                    on_click=self._scan_network))
        actions.append(theme.button("USB", "media-removable-symbolic", css="flat",
                                    on_click=self._scan_usb))
        self.computer.append(actions)
        return self.computer

    def on_show(self):
        self._load_computer()

    def _load_computer(self):
        info, error = discovery.adapter_state()
        while (child := self.computer_rows.get_first_child()) is not None:
            self.computer_rows.remove(child)
        mdns = (self._status or {}).get("mdns") or {}
        if mdns.get("running"):
            lan = f"Advertising {mdns.get('service')} on port {mdns.get('port')}"
        elif mdns.get("error"):
            lan = mdns["error"]
        else:
            lan = "Not advertised (receiver not running)"
        powered = info.get("powered")
        rows = (
            ("Adapter", info.get("alias") or info.get("name") or error or "Not available"),
            ("Bluetooth address", info.get("address") or "Unknown"),
            ("Bluetooth power", "On" if powered else ("Off" if powered is False else "Unknown")),
            ("Discoverable", "Yes" if info.get("discoverable") else "No"),
            ("LAN discovery", lan),
        )
        for title, value in rows:
            self.computer_rows.append(list_row(title, value, "bluetooth-symbolic", "accent"))
        self.discover_button.set_label(
            "Stop being discoverable" if info.get("discoverable") else "Make discoverable")
        self.discover_button.set_sensitive(bool(info.get("address")) and powered is not False)

    def _toggle_discoverable(self, _button):
        info, _error = discovery.adapter_state()
        ok, message = discovery.set_discoverable(not info.get("discoverable"))
        self.toast(message if ok else (message or "Could not change discoverability"))
        self._load_computer()

    def _scan_network(self, _button):
        services, error = discovery.browse()
        if error:
            self.toast(error)
            return
        own = (discovery.adapter_state()[0] or {}).get("address")
        found = [service for service in discovery.merge_services(services)
                 if (service.get("bt") or "").upper() != (own or "").upper()]
        dialog = Adw.MessageDialog(
            transient_for=self.window, modal=True,
            heading=f"{len(found)} PhoneLink computer{'s' if len(found) != 1 else ''} on this network",
            body="Discovered over mDNS (_phonelink._tcp). Bluetooth still carries the "
                 "connection and its pairing.")
        dialog.add_response("close", "Close")
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_top=8)
        if not found:
            body.append(theme.empty_state(
                "network-wireless-symbolic", "Nothing found",
                "Start PhoneLink on another computer on this network, or use the QR code."))
        for service in found:
            body.append(list_row(
                service["name"],
                f"{service.get('address')}:{service.get('port')} · "
                f"{service.get('bt') or 'no Bluetooth address'}",
                "computer-symbolic", "accent"))
        dialog.set_extra_child(body)
        dialog.present()

    def _scan_usb(self, _button):
        devices, error = discovery.usb_devices()
        if error:
            self.toast(error)
            return
        dialog = Adw.MessageDialog(
            transient_for=self.window, modal=True,
            heading=f"{len(devices)} USB device{'s' if len(devices) != 1 else ''} reported by adb",
            body="Informational only: PhoneLink connects over Bluetooth and Wi-Fi, and "
                 "this build has no USB/adb transfer bridge.")
        dialog.add_response("close", "Close")
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_top=8)
        if not devices:
            body.append(theme.empty_state("media-removable-symbolic", "No phone attached",
                                          "Connect a phone with USB debugging enabled."))
        for device in devices:
            body.append(list_row(device.get("model") or device["serial"],
                                 f"{device['serial']} · {device['state']}",
                                 "phone-symbolic", "accent"))
        dialog.set_extra_child(body)
        dialog.present()

    def _build_methods(self):
        methods = (
            ("QR code with session key", "Implemented", True,
             "Installs an HMAC-SHA256 key; every reconnect proves it"),
            ("Bluetooth (paired)", "Implemented", True,
             "The phone connects to this computer's RFCOMM service"),
            ("Automatic reconnection", "Implemented", True,
             "Trusted phones reconnect; each cycle is recorded"),
            ("LAN discovery (mDNS)", "Implemented", True,
             "Advertised as _phonelink._tcp while the receiver runs"),
            ("Wi-Fi Direct transfer", "Implemented", True,
             "Needs the one-time sudo helper from the README"),
            ("USB / ADB", "Detected only", False,
             "adb lists attached phones; no USB bridge exists yet"),
        )
        for name, status, implemented, detail in methods:
            row = Gtk.Box(spacing=10, css_classes=["pl-row"])
            row.append(Gtk.Image(
                icon_name="object-select-symbolic" if implemented else "window-new-symbolic",
                css_classes=["success"] if implemented else ["dim-label"],
            ))
            text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1, hexpand=True)
            text.append(Gtk.Label(label=name, xalign=0))
            text.append(Gtk.Label(label=detail, xalign=0, css_classes=["pl-dim"],
                                  wrap=True, max_width_chars=34))
            row.append(text)
            row.append(theme.pill(status, "good" if implemented else "off"))
            self.methods.append(row)

    def _scan_paired(self, _button):
        devices, error = hub.paired_bluetooth_devices()
        if error:
            self.toast(error)
            return
        if not devices:
            self.toast("No paired phones in Bluetooth yet")
            return
        dialog = Adw.MessageDialog(
            transient_for=self.window, modal=True,
            heading=f"{len(devices)} paired Bluetooth device{'s' if len(devices) != 1 else ''}",
            body="Start PhoneLink on the phone and choose this computer. "
                 "Paired phones appear here; a running app connects on its own.",
        )
        dialog.add_response("close", "Close")
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_top=8)
        for device in devices:
            body.append(list_row(device["name"], device["address"],
                                 "bluetooth-symbolic", "accent"))
        dialog.set_extra_child(body)
        dialog.present()

    def _fill_report(self, report, session_info=None, capabilities=None):
        while (child := self.report_rows.get_first_child()) is not None:
            self.report_rows.remove(child)
        session_info = session_info or {}
        mode = session_info.get("mode")
        session_text = {"session": "Verified session key (HMAC-SHA256)",
                        "address": "Address trust only — pair again to add a key"}.get(
                            mode, "Not authenticated")
        self.report_rows.append(list_row(
            "Session", session_text, "security-high-symbolic",
            "good" if mode == "session" else "warn",
            theme.pill("Secure" if mode == "session" else "Weak",
                       "good" if mode == "session" else "warn")))
        app = session_info.get("app")
        protocol = session_info.get("protocol")
        caps = capabilities or session_info.get("capabilities") or []
        for name, value in (
            ("Phone app", str(app) if app else "Not reported"),
            ("Protocol", f"v{protocol}" if protocol else "Not reported"),
            ("Capabilities", ", ".join(caps) if caps else "Not reported"),
        ):
            self.report_rows.append(list_row(name, value, "phone-symbolic", "accent"))
        known = [
            ("Battery level", report.get("battery")),
            ("Charging", "Yes" if report.get("charging") else
             ("No" if report.get("charging") is False else None)),
            ("Signal", report.get("signal")),
        ]
        for name, value in known:
            reported = value not in (None, "")
            shown = str(value) if reported else "Not reported"
            self.report_rows.append(list_row(
                name, shown,
                "object-select-symbolic" if reported else "help-about-symbolic",
                "good" if reported else "warn",
                theme.pill("Live" if reported else "Unknown",
                           "good" if reported else "off")))
        note = theme.label(
            "Screen resolution and frame rate are measured while mirroring (see the "
            "Screen Mirroring page); battery health is not part of the protocol.",
            "pl-dim", wrap=True)
        note.set_margin_start(16)
        note.set_margin_end(16)
        self.report_rows.append(note)




    # ---------------------------------------------------------------- data
    def _rebuild_devices(self, rows):
        while (child := self.device_list.get_first_child()) is not None:
            self.device_list.remove(child)
        if not rows:
            self.device_list.append(theme.empty_state(
                "phone-symbolic", "No phone yet",
                "Start PhoneLink on the phone, or pair it with the QR code."))
            return
        online = [row for row in rows if row["online"]]
        offline = [row for row in rows if not row["online"]]
        for title, group in (("CONNECTED", online), ("REMEMBERED", offline)):
            if not group:
                continue
            heading = theme.label(title, "pl-overline")
            heading.set_margin_start(10)
            heading.set_margin_top(6)
            heading.set_margin_bottom(2)
            self.device_list.append(heading)
            for row in group:
                self.device_list.append(self._device_button(row))

    def _device_button(self, row):
        selected = row["key"] == self.selected_key
        button = Gtk.Button(css_classes=["pl-row"] + (["pl-row-active"] if selected else []))
        content = Gtk.Box(spacing=10)
        content.append(theme.icon_tile("phone-symbolic", "accent" if row["online"] else "warn",
                                       18, 34))
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1, hexpand=True)
        text.append(Gtk.Label(label=row["name"], xalign=0, ellipsize=3))
        text.append(Gtk.Label(label=self._row_detail(row), xalign=0, css_classes=["pl-dim"],
                              ellipsize=3))
        content.append(text)
        content.append(theme.dot("good" if row["online"] else "off"))
        button.set_child(content)
        button.connect("clicked", lambda _b, r=row: self.select(r))
        gesture = Gtk.GestureClick()
        gesture.connect("released", lambda g, n, *_a, r=row: n == 2 and self._open_window(r))
        button.add_controller(gesture)
        button.set_tooltip_text("Double-click to open in its own window")
        return button

    @staticmethod
    def _row_detail(row):
        if row["online"]:
            phone = row["phone"] or {}
            parts = [hub.route_name(phone)]
            report = phone.get("status") or {}
            if report.get("battery") not in (None, ""):
                parts.append(hub.battery_text(report).split(" ·")[0])
            verdict = (phone.get("link") or {}).get("quality") or {}
            if verdict.get("score") is not None:
                parts.append(f"{verdict['label']} link")
            return " · ".join(parts)
        summary = hub.session_summary(row["address"]) if row.get("address") else {}
        last = hub.when(summary.get("last_at")) if summary.get("last_at") else ""
        return f"Offline · seen {last}" if last else "Offline"

    def select(self, row):
        self.selected_key = row["key"]
        if row["online"] and row.get("id"):
            self.window.select_phone(row["id"])
        self._rows_signature = None
        self.on_tick(hub.status())

    def phone(self):
        current = self.current or {}
        return current.get("id") if current.get("online") else None

    def _open_window(self, row=None):
        row = row or self.current
        if row:
            self.window.open_device_window(row["key"], row["name"])

    def _open_link(self, *_args):
        url = self.link_entry.get_text().strip()
        if not url:
            self.toast("Enter a link first")
            return
        if self.command({"cmd": "open_url", "url": url, "phone": self.phone()},
                        "Opening the link on your phone").get("ok"):
            self.link_entry.set_text("")

    def _send_clipboard(self):
        text, error = hub.clip_read()
        if error or not text.strip():
            self.toast(error or "The clipboard has no text")
            return
        self.command({"cmd": "clipboard", "text": text[:100_000], "phone": self.phone()},
                     "Clipboard sent to the phone")

    def _rename(self):
        current = self.current or {}
        address = current.get("address")
        if not address:
            self.toast("This phone has not reported a Bluetooth address yet")
            return
        dialog = Adw.MessageDialog(transient_for=self.window, modal=True,
                                   heading="Rename phone",
                                   body="Kept on this computer only. Leave empty to use the "
                                        "phone's own name.")
        entry = Gtk.Entry(text=current.get("name") or "", activates_default=True)
        dialog.set_extra_child(entry)
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("save", "Rename")
        dialog.set_response_appearance("save", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("save")

        def responded(_dialog, response):
            if response == "save":
                try:
                    hub.set_display_name(address, entry.get_text())
                except (OSError, ValueError) as error:
                    self.toast(str(error))
                    return
                self.toast("Phone renamed")
                self._rows_signature = None
                self.on_tick(hub.status())

        dialog.connect("response", responded)
        dialog.present()

    def _remove(self):
        current = self.current or {}
        address = current.get("address")
        if not address:
            self.toast("This phone has no pairing record on this computer")
            return

        def remove():
            if current.get("online"):
                hub.control({"cmd": "forget_phone", "phone": current.get("id")})
            hub.remove_trusted(address)
            self.toast("Pairing removed; the phone must scan a new code to connect")
            self.selected_key = None
            self._rows_signature = None
            self.on_tick(hub.status())

        confirm(self.window, "Remove this phone?",
                "Its pairing and session key are deleted from this computer. It cannot "
                "reconnect until it pairs again.", remove)

    # --------------------------------------------------------------- tick
    def on_tick(self, data):
        self._status = data
        rows = hub.known_devices(data)
        keys = {row["key"] for row in rows}
        if self.selected_key not in keys:
            wanted = self.window.selected_phone()
            match = next((row for row in rows if row.get("id") == wanted), None)
            self.selected_key = (match or (rows[0] if rows else {})).get("key")
        signature = tuple((row["key"], row["name"], row["online"], self._row_detail(row))
                          for row in rows) + (self.selected_key,)
        if signature != self._rows_signature:
            self._rows_signature = signature
            self._rebuild_devices(rows)

        current = next((row for row in rows if row["key"] == self.selected_key), None)
        self.current = current
        online = bool(current and current["online"])
        for widget in [self.mirror_button, self.files_button] + self.online_controls:
            widget.set_sensitive(online)
        self.open_button.set_sensitive(current is not None)
        self.more_button.set_sensitive(current is not None)
        for text, item in self.more_items:
            item.set_sensitive(online or text in ("Rename on this computer", "Remove pairing"))
        self._clear_pills()
        if current is None:
            self.device_name.set_label("No phone yet")
            self.device_state.set_label(
                "Pair a phone with the QR code. After that it reconnects by itself.")
            for widget in (self.battery_stat, self.signal_stat, self.quality_stat, self.rtt_stat):
                widget.value.set_label("—")
            self._fill_report({}, {}, [])
            return

        self.device_name.set_label(current["name"])
        if not online:
            self.device_state.set_label(self._row_detail(current))
            self.hero_pill_row.append(theme.pill("Offline", "off"))
            mode = "session" if (current.get("trust") or {}).get("secret") else "address"
            self.hero_pill_row.append(theme.pill("Session key" if mode == "session"
                                                 else "Address trust",
                                                 "good" if mode == "session" else "warn"))
            for widget in (self.battery_stat, self.signal_stat, self.quality_stat, self.rtt_stat):
                widget.value.set_label("—")
            self._fill_report({}, {}, [])
            return

        phone = current["phone"]
        report = phone["status"]
        session_info = phone.get("session") or {}
        link = phone.get("link") or {}
        self.device_state.set_label(hub.route_text(phone)
                                    + (f" · {current['phone_name']}"
                                       if current["phone_name"] != current["name"] else ""))
        self.hero_pill_row.append(theme.pill("Connected", "good"))
        mode = session_info.get("mode")
        if mode == "session":
            self.hero_pill_row.append(theme.pill("Session key", "good"))
        elif mode == "address":
            self.hero_pill_row.append(theme.pill("Address trust", "warn"))
        if report.get("charging"):
            self.hero_pill_row.append(theme.pill("Charging", "accent"))
        if (phone.get("mirror") or {}).get("running"):
            self.hero_pill_row.append(theme.pill("Mirroring", "accent"))
        if data.get("wifi_direct"):
            self.hero_pill_row.append(theme.pill("Wi-Fi Direct", "accent"))

        self.battery_stat.value.set_label(hub.battery_text(report))
        signal = report.get("signal")
        self.signal_stat.value.set_label(str(signal) if signal not in (None, "") else "—")
        verdict = link.get("quality") or {}
        self.quality_stat.value.set_label(verdict.get("label") or "—")
        self.quality_stat.set_tooltip_text("\n".join(verdict.get("reasons") or []) or None)
        rtt = link.get("rtt_ms")
        self.rtt_stat.value.set_label(f"{rtt} ms" if rtt is not None else "—")
        self._fill_report(report, session_info, phone.get("capabilities") or [])

    def _clear_pills(self):
        while (child := self.hero_pill_row.get_first_child()) is not None:
            self.hero_pill_row.remove(child)


class MirrorPage(Page):
    """Screen Mirroring: start a session per phone and watch its measured stream."""

    module_id = "mirror"

    def __init__(self, window):
        super().__init__(
            window,
            "Screen Mirroring",
            "A live H.264 stream from each phone, in its own window with touch and keys.",
        )
        self._signature = None
        columns = Gtk.Box(spacing=16, vexpand=True)

        stage = theme.panel(vexpand=True, hexpand=True)
        stage.append(theme.panel_header("Sessions"))
        self.sessions = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6,
                                margin_start=8, margin_end=8, margin_bottom=10)
        stage.append(self.sessions)
        self.idle = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                            vexpand=True, valign=Gtk.Align.CENTER,
                            halign=Gtk.Align.CENTER, margin_bottom=24)
        self.idle.append(device_art("P", 150, 270))
        self.preview_state = Gtk.Label(label="No session running", css_classes=["pl-empty-title"])
        self.idle.append(self.preview_state)
        self.idle.append(Gtk.Label(
            label="Starting asks for approval on the phone. The picture opens in its own "
                  "window you can move, resize, record or take screenshots from; several "
                  "phones can be mirrored at once.",
            wrap=True, justify=Gtk.Justification.CENTER, max_width_chars=50,
            css_classes=["pl-dim"]))
        self.start_button = theme.button("Mirror the selected phone", "video-display-symbolic",
                                         css="suggested-action",
                                         on_click=lambda _b: self._start())
        self.start_button.set_halign(Gtk.Align.CENTER)
        self.idle.append(self.start_button)
        stage.append(self.idle)
        columns.append(stage)

        side = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14, width_request=320)
        window_tools = theme.panel()
        window_tools.append(theme.panel_header("In the mirror window"))
        tools = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0, margin_bottom=8)
        for icon, title, detail in (
                ("input-mouse-symbolic", "Touch and keys",
                 "Click, drag, scroll and type; right-click is Back"),
                ("applets-screenshooter-symbolic", "Screenshot",
                 "Ctrl+S saves a PNG to Pictures/PhoneLink"),
                ("media-record-symbolic", "Record",
                 "The phone's own H.264 stream into MP4, no re-encoding"),
                ("media-playback-pause-symbolic", "Freeze picture",
                 "Hold the picture while the stream keeps running"),
                ("power-profile-performance-symbolic", "Live statistics",
                 "Resolution, frame rate, bitrate and decoder"),
                ("view-fullscreen-symbolic", "Fullscreen", "F11")):
            tools.append(list_row(title, detail, icon, "accent"))
        window_tools.append(tools)
        side.append(window_tools)

        side.append(self._build_quality())
        columns.append(side)

        self.body.append(columns)
        self.on_tick(hub.status())

    # ------------------------------------------------------------ quality
    PRESETS = (("smooth", "Smooth", "720p · 60 fps · 4 Mb/s"),
               ("balanced", "Balanced", "1080p · 60 fps · 8 Mb/s"),
               ("sharp", "Sharp", "Native · 60 fps · 16 Mb/s"),
               ("custom", "Custom", "Your own resolution, frame rate and bitrate"))
    RESOLUTIONS = (("480p", 480), ("720p", 720), ("1080p", 1080), ("1440p", 1440),
                   ("Native", 0))
    RATES = (30, 60)

    def _build_quality(self):
        from notification_policy import load_settings
        saved = dict(load_settings().get("mirror") or {})
        panel = theme.panel()
        panel.append(theme.panel_header("Streaming quality"))
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10,
                       margin_start=14, margin_end=14, margin_bottom=14)
        self.preset_buttons = {}
        presets = Gtk.Box(spacing=0, css_classes=["linked"], homogeneous=True)
        first = None
        for key, label, tip in self.PRESETS:
            button = Gtk.ToggleButton(label=label, tooltip_text=tip)
            if first is None:
                first = button
            else:
                button.set_group(first)
            button.connect("toggled", self._preset_toggled, key)
            self.preset_buttons[key] = button
            presets.append(button)
        body.append(presets)
        self.preset_hint = theme.label("", "pl-dim", wrap=True)
        body.append(self.preset_hint)

        self.custom_box = Gtk.Grid(column_spacing=10, row_spacing=8)
        self.res_choice = Gtk.DropDown.new_from_strings([label for label, _v in self.RESOLUTIONS])
        self.fps_choice = Gtk.DropDown.new_from_strings([f"{rate} fps" for rate in self.RATES])
        self.rate_choice = Gtk.SpinButton.new_with_range(1, 40, 1)
        values = [value for _l, value in self.RESOLUTIONS]
        self.res_choice.set_selected(values.index(saved.get("max_short", 1080))
                                     if saved.get("max_short", 1080) in values else 2)
        self.fps_choice.set_selected(1 if int(saved.get("fps", 60)) >= 60 else 0)
        self.rate_choice.set_value(max(1, int(saved.get("bitrate", 8_000_000)) // 1_000_000))
        for row, (text, widget) in enumerate((("Resolution", self.res_choice),
                                               ("Frame rate", self.fps_choice),
                                               ("Bitrate, Mb/s", self.rate_choice))):
            self.custom_box.attach(theme.label(text, "pl-dim"), 0, row, 1, 1)
            widget.set_hexpand(True)
            self.custom_box.attach(widget, 1, row, 1, 1)
        body.append(self.custom_box)

        adaptive_row = Gtk.Box(spacing=8)
        adaptive_row.append(theme.label("Adaptive bitrate", None))
        adaptive_row.append(Gtk.Box(hexpand=True))
        self.adaptive_switch = Gtk.Switch(active=bool(saved.get("adaptive", True)),
                                          valign=Gtk.Align.CENTER)
        adaptive_row.append(self.adaptive_switch)
        body.append(adaptive_row)
        body.append(theme.label("Lowers the bitrate live when the link can't keep up, and "
                                "raises it again when it can.", "pl-dim", wrap=True))
        body.append(theme.button("Apply", "object-select-symbolic", css="suggested-action",
                                 on_click=lambda _b: self._apply_quality()))
        panel.append(body)
        self.preset_buttons.get(saved.get("preset"), self.preset_buttons["balanced"]).set_active(True)
        self._preset_toggled(None, None)
        return panel

    def _current_preset(self):
        return next((key for key, button in self.preset_buttons.items() if button.get_active()),
                    "balanced")

    def _preset_toggled(self, button, _key):
        if button is not None and not button.get_active():
            return
        preset = self._current_preset()
        self.custom_box.set_visible(preset == "custom")
        self.preset_hint.set_label(next(tip for key, _l, tip in self.PRESETS if key == preset))

    def _quality_request(self):
        preset = self._current_preset()
        request = {"preset": preset, "adaptive": self.adaptive_switch.get_active()}
        if preset == "custom":
            request.update(max_short=self.RESOLUTIONS[self.res_choice.get_selected()][1],
                           fps=self.RATES[self.fps_choice.get_selected()],
                           bitrate=int(self.rate_choice.get_value()) * 1_000_000)
        return request

    def _apply_quality(self):
        from notification_policy import load_settings, save_settings
        request = self._quality_request()
        settings = load_settings()
        mirror = dict(settings.get("mirror") or {})
        mirror.update(request)
        settings["mirror"] = mirror
        try:
            save_settings(settings)
        except OSError as error:
            self.toast(f"Could not save: {error}")
            return
        live = [phone for phone in hub.phones(hub.status())
                if (phone.get("mirror") or {}).get("running")]
        failed = []
        for phone in live:
            response = hub.control({"cmd": "mirror_config", "phone": phone["id"],
                                    "quality": request})
            if not response.get("ok"):
                failed.append(response.get("error") or phone["name"])
        if failed:
            self.toast("Saved, but not applied: " + "; ".join(failed))
        elif live:
            self.toast(f"Applied to {len(live)} live session{'s' if len(live) != 1 else ''}; "
                       "saved for new ones")
        else:
            self.toast("Saved; new sessions start at this quality")

    def _start(self, phone=None):
        self.command({"cmd": "phone_screen", "phone": phone or self.phone(),
                      "quality": self._quality_request()},
                     "Approve the screen-sharing request on the phone")

    def on_tick(self, data):
        phones = hub.phones(data)
        connected = bool(phones)
        self.start_button.set_sensitive(connected)
        signature = tuple((phone["id"], phone["name"], str(phone.get("mirror")))
                          for phone in phones)
        if signature == self._signature:
            return
        self._signature = signature
        while (child := self.sessions.get_first_child()) is not None:
            self.sessions.remove(child)
        running = [phone for phone in phones if (phone.get("mirror") or {}).get("running")]
        self.idle.set_visible(not running)
        self.preview_state.set_label("No session running" if connected
                                     else "No phone connected")
        for phone in phones:
            mirror = phone.get("mirror") or {}
            live = bool(mirror.get("running"))
            if live:
                detail = (f"Live for {duration_text(mirror.get('seconds'))} · "
                          f"{mirror_line(mirror)}")
                if mirror.get("dropped"):
                    detail += f" · {mirror['dropped']} pictures skipped"
                action = theme.button("Stop", "media-playback-stop-symbolic", css="flat",
                                      on_click=lambda _b, p=phone["id"]: self.command(
                                          {"cmd": "stop_mirror", "phone": p}, "Mirroring stopped"))
            else:
                detail = "Not mirroring"
                action = theme.button("Mirror", "video-display-symbolic", css="flat",
                                      on_click=lambda _b, p=phone["id"]: self._start(p))
            row = list_row(phone["name"], detail, "video-display-symbolic",
                           "good" if live else "accent", action)
            self.sessions.append(row)
        if not phones:
            self.sessions.append(theme.label("Connect a phone to mirror its screen.", "pl-dim"))
            self.sessions.get_last_child().set_margin_start(8)


def _session_type():
    if os.environ.get("WAYLAND_DISPLAY"):
        return "wayland"
    return "x11" if os.environ.get("DISPLAY") else ""


def _screen_sharing():
    if "GNOME" in _desktop():
        return True, "GNOME"
    if plain_session.can_screen(Gio.bus_get_sync(Gio.BusType.SESSION)):
        return True, "The desktop asks once whether PhoneLink may show the screen"
    return False, "This desktop doesn't share its screen with apps"


def _desktop():
    return (os.environ.get("XDG_CURRENT_DESKTOP") or "").upper()


def _save_setting(key, value):
    from notification_policy import load_settings, save_settings
    settings = load_settings()
    settings[key] = value
    save_settings(settings)


class ExtensionPage(Page):
    """Screen Extension: the phone becomes a real second monitor (GNOME virtual monitor)."""

    module_id = "extension"
    SIZES = (("Fit the phone", 0, 0), ("1920 × 1080", 1920, 1080), ("1600 × 900", 1600, 900),
             ("1280 × 720", 1280, 720), ("2400 × 1080 (wide)", 2400, 1080))
    RATES = (30, 60)

    def __init__(self, window):
        super().__init__(
            window,
            "Screen Extension",
            "Extend this desktop onto the phone: drag windows to it like a second display.",
        )
        from notification_policy import load_settings
        saved = load_settings().get("extension") or {}
        self._signature = None
        columns = Gtk.Box(spacing=16, vexpand=True)

        stage = theme.panel(hexpand=True, vexpand=True)
        stage.append(theme.panel_header("Second screen"))
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_start=14,
                      margin_end=14, margin_bottom=14, vexpand=True, valign=Gtk.Align.CENTER)
        arrangement = Gtk.Box(spacing=14, halign=Gtk.Align.CENTER)
        pc = Gtk.Box(css_classes=["pl-device-shell"], width_request=220, height_request=136,
                     valign=Gtk.Align.CENTER)
        pc_screen = Gtk.Box(css_classes=["pl-device-screen"], hexpand=True, vexpand=True,
                            margin_top=6, margin_bottom=6, margin_start=6, margin_end=6)
        pc_screen.append(Gtk.Label(label="This computer", hexpand=True, css_classes=["pl-overline"]))
        pc.append(pc_screen)
        arrangement.append(pc)
        self.phone_box = device_art("+", 150, 92)
        arrangement.append(self.phone_box)
        box.append(arrangement)
        self.state_title = Gtk.Label(label="Not extended", css_classes=["title-2"])
        self.state_detail = Gtk.Label(label="", wrap=True, justify=Gtk.Justification.CENTER,
                                      max_width_chars=64, css_classes=["pl-dim"])
        buttons = Gtk.Box(spacing=8, halign=Gtk.Align.CENTER)
        self.start_button = theme.button("Extend to the phone", "video-display-symbolic",
                                         css="suggested-action", on_click=lambda _b: self._start())
        self.stop_button = theme.button("Disconnect display", "media-playback-stop-symbolic",
                                        css="flat", on_click=lambda _b: self._stop())
        self.display_button = theme.button("Arrange displays", "preferences-desktop-display-symbolic",
                                           css="flat", on_click=lambda _b: self._settings())
        for widget in (self.start_button, self.stop_button, self.display_button):
            buttons.append(widget)
        for widget in (self.state_title, self.state_detail, buttons):
            box.append(widget)
        stage.append(box)
        columns.append(stage)

        side = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14, width_request=330)
        options = theme.panel()
        options.append(theme.panel_header("Display"))
        form = Adw.PreferencesGroup(margin_start=12, margin_end=12, margin_bottom=12)
        self.size_row = Adw.ComboRow(title="Resolution",
                                     model=Gtk.StringList.new([label for label, _w, _h in self.SIZES]))
        width = int(saved.get("width") or 0)
        self.size_row.set_selected(next((i for i, (_l, w, _h) in enumerate(self.SIZES) if w == width), 0))
        self.orientation_row = Adw.ComboRow(title="Orientation",
                                            model=Gtk.StringList.new(["Landscape", "Portrait"]))
        self.orientation_row.set_selected(1 if saved.get("portrait") else 0)
        self.rate_row = Adw.ComboRow(title="Refresh rate",
                                     model=Gtk.StringList.new([f"{r} Hz" for r in self.RATES]))
        self.rate_row.set_selected(1 if int(saved.get("fps") or 30) >= 60 else 0)
        for row in (self.size_row, self.orientation_row, self.rate_row):
            row.connect("notify::selected", lambda *_a: self._save())
            form.add(row)
        options.append(form)
        side.append(options)

        support = theme.panel()
        support.append(theme.panel_header("This session"))
        rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0, margin_bottom=8)
        session = _session_type()
        gnome = "GNOME" in _desktop()
        checks = (
            ("GNOME / Mutter", gnome, "Virtual monitors come from Mutter's ScreenCast "
                                      "RecordVirtual" if gnome else f"{_desktop() or 'Unknown'}: "
                                      "not supported (KWin, wlroots and X11 window managers lack "
                                      "this API in PhoneLink)"),
            ("Wayland session", session == "wayland",
             "Required: Mutter only creates virtual monitors in its Wayland (native) backend"
             if session == "wayland" else "X11 session: Mutter cannot add virtual monitors here"),
            ("GStreamer PipeWire", bool(tool_path("gst-inspect-1.0")),
             "pipewiresrc carries the monitor's picture"),
        )
        for name, ok, detail in checks:
            rows.append(list_row(name, detail, "object-select-symbolic" if ok else "dialog-warning-symbolic",
                                 "good" if ok else "warn", theme.pill("Yes" if ok else "No",
                                                                      "good" if ok else "warn")))
        support.append(rows)
        side.append(support)
        side.append(theme.label(
            "Touch the phone to click, drag and scroll on the extended display; a long press is a "
            "right click. Disconnecting removes the display and GNOME moves its windows back.",
            "pl-dim", wrap=True))
        columns.append(side)
        self.body.append(columns)
        self.on_tick(hub.status())

    def _config(self):
        _label, width, height = self.SIZES[self.size_row.get_selected()]
        portrait = self.orientation_row.get_selected() == 1
        if portrait and width:
            width, height = height, width
        return {"width": width, "height": height, "portrait": portrait,
                "fps": self.RATES[self.rate_row.get_selected()]}

    def _save(self):
        try:
            _save_setting("extension", self._config())
        except OSError as error:
            self.toast(f"Could not save: {error.strerror}")

    def _start(self):
        if _session_type() != "wayland" or "GNOME" not in _desktop():
            self.toast("Screen Extension needs GNOME on Wayland")
            return
        self._save()
        self.command({"cmd": "extension_start", "phone": self.phone(), **self._config()},
                     "Confirm on the phone to use it as a second screen")

    def _stop(self):
        self.command({"cmd": "extension_stop", "phone": self.phone()}, "Extended display disconnected")

    def _settings(self):
        try:
            subprocess.Popen(["gnome-control-center", "display"], start_new_session=True)
        except OSError:
            self.toast("GNOME Settings is not installed")

    def on_tick(self, data):
        extension = (data or {}).get("extension") or {}
        phones = hub.phones(data)
        signature = (bool(phones), str(extension))
        if signature == self._signature:
            return
        self._signature = signature
        running = bool(extension.get("running"))
        self.start_button.set_sensitive(bool(phones) and not running)
        self.stop_button.set_visible(running)
        self.display_button.set_visible(running)
        if running:
            self.state_title.set_label(f"Extended · {extension['width']} × {extension['height']}")
            self.state_detail.set_label("The phone is a second display. Move windows onto it, or "
                                        "arrange its position in GNOME's display settings.")
        elif phones:
            self.state_title.set_label("Not extended")
            self.state_detail.set_label("Starting asks once on the phone (or opens directly when "
                                        "“Control from computer” is on).")
        else:
            self.state_title.set_label("No phone connected")
            self.state_detail.set_label("Connect a phone to extend the desktop onto it.")


def _probe(name, args=None):
    path = tool_path(name)
    if not path:
        return False, f"{name} is not installed"
    if args:
        code, out, err = run_quiet(path, *args)
        return code == 0, (out or err or "")[:120]
    return True, path


class InfinitePage(Page):
    """Infinite Collaboration: one mouse and keyboard for the computer and the phone."""

    module_id = "infinite"

    def __init__(self, window):
        super().__init__(
            window,
            "Infinite Collaboration",
            "Move the pointer off the screen edge to control the phone with this mouse and keyboard.",
        )
        from notification_policy import load_settings
        self.collab = {"side": "right", "edge": False, **(load_settings().get("collab") or {})}
        self._signature = None
        columns = Gtk.Box(spacing=16, vexpand=True)

        stage = theme.panel(hexpand=True, vexpand=True)
        stage.append(theme.panel_header("Arrangement"))
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14, margin_start=14,
                      margin_end=14, margin_bottom=14, vexpand=True, valign=Gtk.Align.CENTER)
        self.arrangement = Gtk.Box(spacing=18, halign=Gtk.Align.CENTER)
        box.append(self.arrangement)
        side_switch = Gtk.Box(css_classes=["linked"], halign=Gtk.Align.CENTER)
        self.side_buttons = {}
        first = None
        for key, label in (("left", "Phone on the left"), ("right", "Phone on the right")):
            button = Gtk.ToggleButton(label=label, active=self.collab["side"] == key)
            if first is None:
                first = button
            else:
                button.set_group(first)
            button.connect("toggled", lambda b, k=key: b.get_active() and self._set_side(k))
            self.side_buttons[key] = button
            side_switch.append(button)
        box.append(side_switch)
        self.state_title = Gtk.Label(label="", css_classes=["title-2"])
        self.state_detail = Gtk.Label(label="", wrap=True, justify=Gtk.Justification.CENTER,
                                      max_width_chars=64, css_classes=["pl-dim"])
        buttons = Gtk.Box(spacing=8, halign=Gtk.Align.CENTER)
        self.start_button = theme.button("Control the phone now", "input-mouse-symbolic",
                                         css="suggested-action",
                                         on_click=lambda _b: self.command(
                                             {"cmd": "collab_enter", "phone": self.phone()}))
        buttons.append(self.start_button)
        for widget in (self.state_title, self.state_detail, buttons):
            box.append(widget)
        stage.append(box)
        columns.append(stage)

        side = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14, width_request=340)
        options = theme.panel()
        options.append(theme.panel_header("How to switch"))
        form = Adw.PreferencesGroup(margin_start=12, margin_end=12, margin_bottom=12)
        self.edge_row = Adw.SwitchRow(title="Switch at the screen edge",
                                      subtitle="Push the pointer against the phone's side for a "
                                               "moment (needs the PhoneLink top-bar extension)")
        self.edge_row.set_active(bool(self.collab.get("edge")))
        self.edge_row.connect("notify::active", lambda *_a: self._save())
        form.add(self.edge_row)
        shortcut = Adw.ActionRow(title="Keyboard shortcut", subtitle="Super + Alt + P switches either way")
        form.add(shortcut)
        options.append(form)
        side.append(options)
        how = theme.panel()
        how.append(theme.panel_header("While controlling the phone"))
        rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0, margin_bottom=8)
        for icon, title, detail in (
                ("input-mouse-symbolic", "Pointer", "The whole screen maps onto the phone; a cursor "
                                                    "shows on the phone"),
                ("input-keyboard-symbolic", "Keyboard", "Typing goes to the focused text field; "
                                                        "Esc is Back, Ctrl+V pastes this clipboard"),
                ("document-send-symbolic", "Drag and drop", "Drop files on the screen to send them "
                                                            "to the phone"),
                ("go-previous-symbolic", "Coming back", "Push past the other edge, or Ctrl+Alt+Esc")):
            rows.append(list_row(title, detail, icon, "accent"))
        how.append(rows)
        side.append(how)
        side.append(theme.alert("The phone needs “Control from computer” turned on (PhoneLink → "
                                "Computer access) so clicks and typing reach it.", "info"))
        columns.append(side)
        self.body.append(columns)
        self._draw_arrangement()
        self.on_tick(hub.status())

    def _draw_arrangement(self):
        while (child := self.arrangement.get_first_child()) is not None:
            self.arrangement.remove(child)
        pc = Gtk.Box(css_classes=["pl-device-shell"], width_request=230, height_request=144,
                     valign=Gtk.Align.CENTER)
        screen = Gtk.Box(css_classes=["pl-device-screen"], hexpand=True, vexpand=True,
                         margin_top=6, margin_bottom=6, margin_start=6, margin_end=6)
        screen.append(Gtk.Label(label="This computer", hexpand=True, css_classes=["pl-overline"]))
        pc.append(screen)
        phone = device_art("P", 92, 160)
        arrow = Gtk.Image(icon_name="media-playlist-consecutive-symbolic", pixel_size=28, opacity=0.6)
        parts = [phone, arrow, pc] if self.collab["side"] == "left" else [pc, arrow, phone]
        for widget in parts:
            self.arrangement.append(widget)

    def _set_side(self, side):
        self.collab["side"] = side
        self._save()
        self._draw_arrangement()

    def _save(self):
        self.collab["edge"] = self.edge_row.get_active()
        try:
            _save_setting("collab", dict(self.collab))
        except OSError as error:
            self.toast(f"Could not save: {error.strerror}")

    def on_tick(self, data):
        collab = (data or {}).get("collab") or {}
        phones = hub.phones(data)
        signature = (bool(phones), str(collab))
        if signature == self._signature:
            return
        self._signature = signature
        running = bool(collab.get("running"))
        self.start_button.set_sensitive(bool(phones))
        self.start_button.get_child().set_label("Back to the computer" if running
                                                else "Control the phone now")
        if running:
            self.state_title.set_label("Controlling the phone")
            self.state_detail.set_label("Mouse and keyboard are on the phone now.")
        elif phones:
            self.state_title.set_label("Ready")
            away = "right" if self.collab["side"] == "right" else "left"
            self.state_detail.set_label(f"Push the pointer past the {away} edge"
                                        if self.collab.get("edge") else
                                        "Use the button or Super + Alt + P")
        else:
            self.state_title.set_label("No phone connected")
            self.state_detail.set_label("Connect a phone to share this mouse and keyboard with it.")


class RemotePage(Page):
    """Remote PC: what the phone may do on this computer, and its live session."""

    module_id = "remote"
    PERMISSIONS = (("pointer", "Pointer", "Touchpad, clicks and scrolling", "input-mouse-symbolic"),
                   ("keyboard", "Keyboard", "Keys and typed text", "input-keyboard-symbolic"),
                   ("screen", "Screen viewing", "The phone may watch this screen",
                    "video-display-symbolic"),
                   ("media", "Media, volume and brightness", "Playback and sound",
                    "audio-volume-high-symbolic"),
                   ("power", "Power", "Lock, sleep, restart (also in Windows), shut down, sign out",
                    "system-shutdown-symbolic"),
                   ("links", "Open links", "Web pages the phone continues here open in the browser",
                    "web-browser-symbolic"),
                   ("commands", "Your commands", "Commands from ~/.config/phone-notify/commands.json",
                    "system-run-symbolic"),
                   ("terminal", "Terminal", "A shell on this computer, typed from the phone",
                    "utilities-terminal-symbolic"),
                   ("files", "Computer files", "Browse and download this computer's files; "
                    "upload, rename and Trash inside your home folder", "folder-symbolic"))
    TIMEOUTS = ((60, "1 minute"), (180, "3 minutes"), (600, "10 minutes"), (1800, "30 minutes"))

    def __init__(self, window):
        super().__init__(
            window,
            "Remote PC",
            "Control this computer from the phone: pointer, keyboard, screen, media and power.",
        )
        from notification_policy import load_settings
        self.policy = {"pointer": True, "keyboard": True, "screen": True, "media": True,
                       "power": True, "commands": True, "terminal": True, "files": True,
                       "privacy": False,
                       "timeout_s": 180,
                       "confirm_power": False, **(load_settings().get("remote") or {})}
        self.policy.setdefault("links", self.policy["power"])     # was part of Power until 1.2.7
        self._signature = None
        columns = Gtk.Box(spacing=16, vexpand=True)

        left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14, hexpand=True)
        card = theme.card(spacing=12)
        top = Gtk.Box(spacing=16)
        top.append(theme.icon_tile("computer-symbolic", "accent", 30, 64))
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, hexpand=True,
                       valign=Gtk.Align.CENTER)
        import socket
        text.append(Gtk.Label(label=socket.gethostname(), xalign=0, css_classes=["title-2"]))
        self.session_label = theme.label("", "pl-page-sub", wrap=True)
        text.append(self.session_label)
        top.append(text)
        card.append(top)
        card.append(theme.separator())
        self.stats = {key: theme.stat(label, "—") for key, label in
                      (("power", "Power"), ("remote", "Remote session"), ("viewers", "Watching"),
                       ("idle", "Last input"))}
        card.append(stat_strip(*self.stats.values()))
        actions = Gtk.Box(spacing=8)
        self.end_button = theme.button("End remote session", "process-stop-symbolic",
                                       css="destructive-action",
                                       on_click=lambda _b: self.command({"cmd": "remote_end"},
                                                                        "Remote session ended"))
        actions.append(self.end_button)
        card.append(actions)
        left.append(card)

        perms = theme.panel()
        perms.append(theme.panel_header("What the phone may do"))
        form = Adw.PreferencesGroup(margin_start=12, margin_end=12, margin_bottom=12)
        self.switches = {}
        for key, title, detail, icon in self.PERMISSIONS:
            row = Adw.SwitchRow(title=title, subtitle=detail)
            row.add_prefix(theme.icon_tile(icon, "accent", 17, 34))
            row.set_active(bool(self.policy.get(key, True)))
            row.connect("notify::active", lambda *_a: self._save())
            self.switches[key] = row
            form.add(row)
        perms.append(form)
        left.append(perms)
        columns.append(left)

        right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14, width_request=340)
        privacy = theme.panel()
        privacy.append(theme.panel_header("Privacy and safety"))
        form2 = Adw.PreferencesGroup(margin_start=12, margin_end=12, margin_bottom=12)
        self.privacy_row = Adw.SwitchRow(title="Privacy mode",
                                         subtitle="Nobody may watch this screen, whatever is allowed above")
        self.privacy_row.set_active(bool(self.policy.get("privacy")))
        self.confirm_row = Adw.SwitchRow(title="Confirm power actions here",
                                         subtitle="Restart, shut down, sleep and sign out wait for "
                                                  "a Yes on this computer (30 s)")
        self.confirm_row.set_active(bool(self.policy.get("confirm_power")))
        self.timeout_row = Adw.ComboRow(title="End an idle session after",
                                        model=Gtk.StringList.new([label for _s, label in self.TIMEOUTS]))
        values = [seconds for seconds, _l in self.TIMEOUTS]
        timeout = int(self.policy.get("timeout_s") or 180)
        self.timeout_row.set_selected(values.index(timeout) if timeout in values else 1)
        for row in (self.privacy_row, self.confirm_row, self.timeout_row):
            row.connect("notify::active" if isinstance(row, Adw.SwitchRow) else "notify::selected",
                        lambda *_a: self._save())
            form2.add(row)
        privacy.append(form2)
        right.append(privacy)
        away = Adw.PreferencesGroup(margin_start=12, margin_end=12, margin_bottom=12)
        self.wake_row = Adw.SwitchRow(title="Wake from the phone", subtitle=self._wake_text())
        self.wake_row.set_active(bool(load_settings().get("wake_from_phone")))
        self.wake_row.set_sensitive(bool(wake.cards()))
        self.wake_row.connect("notify::active", self._wake)
        away.add(self.wake_row)
        if hub.has_windows() or switch_system.other():
            row = Adw.ActionRow(title="Restart in Windows", subtitle=(
                "The phone can do it: Remote PC › Power" if switch_system.allowed() else
                "Lets the phone restart this computer in Windows. Asks for your password once"))
            if not switch_system.allowed():
                row.add_suffix(theme.button("Set up", css="pl-soft", on_click=lambda _b: self.window.set_up_dualboot()))
            away.add(row)
        panel = theme.panel()
        panel.append(theme.panel_header("From the phone"))
        panel.append(away)
        right.append(panel)
        right.append(capability_group(
            "This session", "What remote control relies on",
            (("Pointer and keyboard", lambda: (
                "GNOME" in _desktop() or plain_session.can_input(),
                f"{_session_type() or 'none'} · {_desktop() or 'unknown'}"
                + ("" if "GNOME" in _desktop() or plain_session.can_input()
                   else ": run ./setup.sh control in the PhoneLink folder"))),
             ("Screen on the phone", _screen_sharing),
             ("Power control", lambda: _probe("systemctl")),
             ("Confirmation dialogs", lambda: _probe("zenity")),
             ("Volume control", lambda: _probe("pactl") if tool_path("pactl") else _probe("wpctl")))))
        columns.append(right)
        self.body.append(columns)
        self.on_tick(hub.status())

    @staticmethod
    def _wake_text():
        cards = wake.cards()
        if not cards:
            return "This computer's network cards can't wake it"
        if any(card["on"] for card in cards):
            return "Ready: the phone can wake it from sleep on the same network"
        return "From sleep, on the same Wi-Fi or cable network. Connect to the network again once after turning it on"

    def _wake(self, row, _param):
        on = row.get_active()
        try:
            _save_setting("wake_from_phone", on)
        except OSError as error:
            self.toast(f"Could not save: {error.strerror}")
            return

        def work():
            try:
                changed = wake.switch(on)
                text = f"Connect to {changed[0]} again once: it counts from then on" if changed and on else None
            except RuntimeError as error:
                text = f"Couldn't change it: {error}"
            if text:
                GLib.idle_add(self.toast, text)
        threading.Thread(target=work, name="wake", daemon=True).start()

    def _save(self):
        self.policy.update({key: row.get_active() for key, row in self.switches.items()})
        self.policy["privacy"] = self.privacy_row.get_active()
        self.policy["confirm_power"] = self.confirm_row.get_active()
        self.policy["timeout_s"] = self.TIMEOUTS[self.timeout_row.get_selected()][0]
        from notification_policy import load_settings
        saved = dict(load_settings().get("remote") or {})
        saved.update(self.policy)
        self.policy.update(saved)
        try:
            _save_setting("remote", saved)
        except OSError as error:
            self.toast(f"Could not save: {error.strerror}")

    def on_tick(self, data):
        remote = (data or {}).get("remote") or {}
        signature = str(remote) + str(bool(hub.phones(data)))
        if signature == self._signature:
            return
        self._signature = signature
        phones = hub.phones(data)
        open_ = bool(remote.get("session_open"))
        self.session_label.set_label(
            (f"{phones[0]['name']} is connected" if phones else "No phone connected")
            + (" · remote session open" if open_ else ""))
        self.stats["remote"].value.set_label("Open" if open_ else "Closed")
        self.stats["viewers"].value.set_label(str(remote.get("viewers", 0)))
        idle = remote.get("idle_s")
        self.stats["idle"].value.set_label(f"{idle} s ago" if idle is not None and open_ else "—")
        self.end_button.set_sensitive(open_ or bool(remote.get("viewers")))
        self.stats["power"].value.set_label(_power_text())


def _power_text():
    base = "/sys/class/power_supply"
    try:
        for name in sorted(os.listdir(base)):
            path = os.path.join(base, name)
            try:
                with open(os.path.join(path, "type"), encoding="ascii") as handle:
                    if handle.read().strip() != "Battery":
                        continue
                with open(os.path.join(path, "capacity"), encoding="ascii") as handle:
                    capacity = handle.read().strip()
                with open(os.path.join(path, "status"), encoding="ascii") as handle:
                    state = handle.read().strip().lower()
                return f"{capacity}% · {state}"
            except OSError:
                continue
    except OSError:
        pass
    return "Mains power"
