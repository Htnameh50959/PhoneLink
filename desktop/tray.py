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
        self._item("Open PhoneLink", self._open_app)
        self._item("Ring selected phone", self._ring)
        self._item("Mute notifications for one hour", self._mute)
        self._item("Cancel active transfer", self._cancel_transfer)
        self.menu.append(Gtk.SeparatorMenuItem())
        self._item("Quit receiver", self._quit_receiver)
        self.menu.show_all()
        self.indicator.set_menu(self.menu)
        GLib.timeout_add_seconds(2, self._refresh)

    def _item(self, label, callback):
        item = Gtk.MenuItem(label=label)
        item.connect("activate", lambda *_args: callback())
        self.menu.append(item)

    def _refresh(self):
        status = self._request({"cmd": "status"})
        phones = status.get("phones") or []
        self.status.set_label(", ".join(p["name"] for p in phones) if phones else "Waiting for phone")
        return self.GLib.SOURCE_CONTINUE

    def _open_app(self):
        app = os.path.join(os.path.dirname(self.receiver_path), "phone_notify_app.py")
        try:
            subprocess.Popen([sys.executable, app])
        except OSError as error:
            self.log(f"Couldn't open PhoneLink window: {error}")

    def _ring(self):
        self._request({"cmd": "ring"})

    def _mute(self):
        settings = load_settings()
        settings["mute_until"] = datetime.datetime.now().timestamp() + 3600
        try:
            save_settings(settings)
        except OSError as error:
            self.log(f"Couldn't mute notifications from tray: {error}")

    def _cancel_transfer(self):
        self._request({"cmd": "cancel_transfer"})

    @staticmethod
    def _request(payload):
        run_dir = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
                connection.settimeout(3)
                connection.connect(os.path.join(run_dir, "phone-notify.sock"))
                connection.sendall((json.dumps(payload) + "\n").encode())
                return json.loads(connection.makefile("rb").readline() or b"{}")
        except (OSError, ValueError) as error:
            print(f"PhoneLink tray: receiver request failed: {error}", file=sys.stderr, flush=True)
            return {"ok": False}

    def _quit_receiver(self):
        try:
            subprocess.run(["systemctl", "--user", "stop", "phone-notify.service"],
                           check=True, timeout=10)
        except (OSError, subprocess.SubprocessError) as error:
            print(f"PhoneLink tray: couldn't stop receiver: {error}", file=sys.stderr, flush=True)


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
