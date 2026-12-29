"""Optional Ayatana system-tray controls for the PhoneLink receiver."""

import datetime
import json
import os
import socket
import subprocess
import sys

from notification_policy import load_settings, save_settings


class Tray:
    def __init__(self, receiver_path):
        self.receiver_path = receiver_path
        import gi

        gi.require_version("Gtk", "3.0")
        gi.require_version("AyatanaAppIndicator3", "0.1")
        from gi.repository import AyatanaAppIndicator3, GLib, Gtk

        self.GLib = GLib
        self.Gtk = Gtk
        Gtk.init()
        self.indicator = AyatanaAppIndicator3.Indicator.new(
            "com.notifybridge.PhoneNotify", "phone", AyatanaAppIndicator3.IndicatorCategory.COMMUNICATIONS)
        self.indicator.set_status(AyatanaAppIndicator3.IndicatorStatus.ACTIVE)
        self.menu = Gtk.Menu()
        self.status = Gtk.MenuItem(label="Waiting for phone")
        self.status.set_sensitive(False)
        self.menu.append(self.status)

        phone = self._submenu("Phone controls")
        self._item("Ring selected phone", self._ring, phone)
        self._item("Stop phone ringing", self._stop_ringing, phone)
        self._item("Show phone screen", self._show_phone_screen, phone)
        self._item("Open a link on phone…", self._open_phone_link, phone)
        self._item("Phone media: Previous", lambda: self._phone_media("previous"), phone)
        self._item("Phone media: Play / Pause", lambda: self._phone_media("play_pause"), phone)
        self._item("Phone media: Next", lambda: self._phone_media("next"), phone)
        self._item("Phone status and selection…", self._open_app, phone)

        transfers = self._submenu("File transfer")
        self._item("Send files to phone…", self._send_files, transfers)
        self._item("Open received files", self._open_received, transfers)
        self._item("Cancel active transfer", self._cancel_transfer, transfers)

        notifications = self._submenu("Notifications and calls")
        self._item("Mute notifications for one hour", self._mute, notifications)
        self._item("Notification rules and history…", self._open_app, notifications)

        clipboard = self._submenu("Clipboard sync")
        self._item("Continue what I copied on the phone", self._continue, clipboard)
        self._item("Clipboard settings…", self._open_app, clipboard)

        computer = self._submenu("Computer controls")
        self._item("Control and feature settings…", self._open_app, computer)

        self.menu.append(Gtk.SeparatorMenuItem())
        self._item("Continue what I copied on the phone", self._continue)
        self._item("Open a link on phone…", self._open_phone_link)
        self._item("Open PhoneLink", self._open_app)
        self._item("Quit receiver", self._quit_receiver)
        self.menu.show_all()
        self.indicator.set_menu(self.menu)
        GLib.timeout_add_seconds(2, self._refresh)

    def _submenu(self, label):
        item = self.Gtk.MenuItem(label=label)
        submenu = self.Gtk.Menu()
        item.set_submenu(submenu)
        self.menu.append(item)
        return submenu

    def _item(self, label, callback, menu=None):
        item = self.Gtk.MenuItem(label=label)
        item.connect("activate", lambda *_args: callback())
        (menu or self.menu).append(item)

    def _refresh(self):
        status = self._request({"cmd": "status"})
        phones = status.get("phones") or []
        self.status.set_label(", ".join(p["name"] + (" · " + {"internet": "Internet", "wifi": "Wi-Fi"}.get(p.get("route"), "Bluetooth"))
                                        for p in phones) if phones else "Waiting for phone")
        return self.GLib.SOURCE_CONTINUE

    def _open_app(self):
        app = os.path.join(os.path.dirname(self.receiver_path), "phone_notify_app.py")
        try:
            subprocess.Popen([sys.executable, app])
        except OSError as error:
            self._report(f"Couldn't open PhoneLink window: {error}")

    def _ring(self):
        self._request({"cmd": "ring"})

    def _stop_ringing(self):
        self._request({"cmd": "stop_ring"})

    def _show_phone_screen(self):
        self._request({"cmd": "phone_screen"})

    def _phone_media(self, action):
        self._request({"cmd": "phone_media", "action": action})

    def _continue(self):
        """The copied link, text, picture or files, on the phone."""
        response = self._request({"cmd": "continue"})
        if response.get("ok"):
            self._report(f"Continued on the phone: {response.get('sent')}")

    def _open_phone_link(self):
        dialog = self.Gtk.Dialog(title="Open a link on phone", flags=self.Gtk.DialogFlags.MODAL)
        dialog.add_button(self.Gtk.STOCK_CANCEL, self.Gtk.ResponseType.CANCEL)
        dialog.add_button("Open", self.Gtk.ResponseType.OK)
        entry = self.Gtk.Entry()
        entry.set_placeholder_text("https://example.com")
        entry.set_activates_default(True)
        dialog.get_content_area().pack_start(entry, True, True, 12)
        dialog.set_default_response(self.Gtk.ResponseType.OK)
        dialog.show_all()
        response = dialog.run()
        url = entry.get_text().strip()
        dialog.destroy()
        if response == self.Gtk.ResponseType.OK:
            self._request({"cmd": "open_url", "url": url})

    def _send_files(self):
        dialog = self.Gtk.FileChooserDialog(
            title="Send files to phone", parent=None, action=self.Gtk.FileChooserAction.OPEN)
        dialog.add_buttons(self.Gtk.STOCK_CANCEL, self.Gtk.ResponseType.CANCEL,
                           "Send", self.Gtk.ResponseType.ACCEPT)
        dialog.set_select_multiple(True)
        response = dialog.run()
        paths = dialog.get_filenames() if response == self.Gtk.ResponseType.ACCEPT else []
        dialog.destroy()
        if paths:
            self._request({"cmd": "send_files", "paths": paths})

    @staticmethod
    def _open_received():
        path = os.path.expanduser("~/Downloads/Phone")
        try:
            os.makedirs(path, exist_ok=True)
            subprocess.Popen(["xdg-open", path])
        except OSError as error:
            Tray._report(f"Couldn't open received files folder: {error}")

    def _mute(self):
        settings = load_settings()
        settings["mute_until"] = datetime.datetime.now().timestamp() + 3600
        try:
            save_settings(settings)
        except OSError as error:
            self._report(f"Couldn't mute notifications from tray: {error}")

    def _cancel_transfer(self):
        self._request({"cmd": "cancel_transfer"})

    @staticmethod
    def _request(payload):
        run_dir = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
                connection.settimeout(15 if payload.get("cmd") == "continue" else 3)   # reads the clipboard first
                connection.connect(os.path.join(run_dir, "phone-notify.sock"))
                connection.sendall((json.dumps(payload) + "\n").encode())
                response = json.loads(connection.makefile("rb").readline() or b"{}")
                if not response.get("ok", False):
                    Tray._report(response.get("error") or "Receiver rejected the request")
                return response
        except (OSError, ValueError) as error:
            Tray._report(f"Receiver request failed: {error}")
            return {"ok": False}

    def _quit_receiver(self):
        try:
            subprocess.run(["systemctl", "--user", "stop", "phone-notify.service"],
                           check=True, timeout=10)
        except (OSError, subprocess.SubprocessError) as error:
            self._report(f"Couldn't stop receiver: {error}")

    @staticmethod
    def _report(message):
        print(f"PhoneLink tray: {message}", file=sys.stderr, flush=True)


def main():
    try:
        tray = Tray(os.path.realpath(__file__))
    except (ImportError, ValueError, RuntimeError) as error:
        print(f"PhoneLink tray unavailable: {error}", file=sys.stderr, flush=True)
        return 1
    tray.GLib.MainLoop().run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
