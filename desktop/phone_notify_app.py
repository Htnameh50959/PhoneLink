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

APP_ID = "com.notifybridge.PhoneNotify"
SERVICE = "phone-notify.service"
DATA_DIR = os.path.expanduser("~/.local/share/phone-notify")
LOG_PATH = os.path.join(DATA_DIR, "notifications.jsonl")
STATE_PATH = os.path.join(DATA_DIR, "state.json")
MAX_ROWS = 50

CSS = b"""
.status-dot { border-radius: 999px; min-width: 12px; min-height: 12px; }
.dot-good { background: @success_color; }
.dot-wait { background: @warning_color; }
.dot-off  { background: alpha(@window_fg_color, 0.35); }
.hero { padding: 18px 6px 6px 6px; }
"""


def systemctl(*args):
    return subprocess.run(["systemctl", "--user", *args], capture_output=True, text=True)


def read_recent():
    """Last MAX_ROWS notifications, newest first (reads only the end of the file)."""
    try:
        with open(LOG_PATH, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - 256 * 1024))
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
        self.set_default_size(440, 680)
        self._log_sig = None
        self._updating = False

        view = Adw.ToolbarView()
        header = Adw.HeaderBar()
        view.add_top_bar(header)

        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24,
                       margin_top=12, margin_bottom=24, margin_start=16, margin_end=16)

        # --- hero: big icon + connection status
        hero = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, css_classes=["hero"])
        icon = Gtk.Image(icon_name=APP_ID, pixel_size=96)
        hero.append(icon)
        self.title = Gtk.Label(css_classes=["title-1"], wrap=True, justify=Gtk.Justification.CENTER)
        hero.append(self.title)
        status_line = Gtk.Box(spacing=8, halign=Gtk.Align.CENTER)
        self.dot = Gtk.Box(css_classes=["status-dot"], valign=Gtk.Align.CENTER)
        self.subtitle = Gtk.Label(css_classes=["dim-label"], wrap=True, justify=Gtk.Justification.CENTER)
        status_line.append(self.dot)
        status_line.append(self.subtitle)
        hero.append(status_line)
        page.append(hero)

        # --- receiver controls
        group = Adw.PreferencesGroup(title="Receiver")
        self.switch = Adw.SwitchRow(
            title="Receive phone notifications",
            subtitle="Runs in the background and starts when you log in")
        self.switch.connect("notify::active", self._on_toggle)
        group.add(self.switch)

        how = Adw.ActionRow(
            title="Phone app",
            subtitle="Open PhoneLink on your phone and choose this computer")
        how.add_prefix(Gtk.Image(icon_name="phone-symbolic"))
        group.add(how)
        page.append(group)

        # --- fast transfers (Wi-Fi Direct)
        files = Adw.PreferencesGroup(
            title="Send to phone",
            description="Files go over Wi-Fi Direct — no shared Wi-Fi needed. "
                        "From the phone, share files to PhoneLink.")
        send = Adw.ActionRow(title="Send files", subtitle="They arrive in Download/PhoneLink on the phone",
                             activatable=True)
        send.add_prefix(Gtk.Image(icon_name="document-send-symbolic"))
        send.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))
        send.connect("activated", self._on_send_files)
        # live progress while files are moving (either way)
        self.xfer = Adw.ActionRow(title="Transfer", visible=False)
        self.xfer_icon = Gtk.Image(icon_name="go-up-symbolic")
        self.xfer.add_prefix(self.xfer_icon)
        self.xfer_bar = Gtk.ProgressBar(valign=Gtk.Align.CENTER, hexpand=True, width_request=140)
        self.xfer.add_suffix(self.xfer_bar)
        files.add(self.xfer)
        files.add(send)
        GLib.timeout_add(600, self._poll_transfer)
        folder = Adw.ActionRow(title="Received files", subtitle="~/Downloads/Phone", activatable=True)
        folder.add_prefix(Gtk.Image(icon_name="folder-download-symbolic"))
        folder.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))
        folder.connect("activated", self._open_received)
        files.add(folder)
        page.append(files)

        # --- the phone's screen in a window
        screen = Adw.PreferencesGroup(
            title="Phone screen",
            description="Over your Wi-Fi, or Wi-Fi Direct when there isn't one. Click, scroll and type "
                        "once “PhoneLink: control from computer” is on in the phone's Accessibility settings.")
        show = Adw.ActionRow(title="Show phone screen", subtitle="Your phone asks before it shares",
                             activatable=True)
        show.add_prefix(Gtk.Image(icon_name="phone-symbolic"))
        show.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))
        show.connect("activated", self._on_phone_screen)
        screen.add(show)
        page.append(screen)

        # --- recent notifications
        self.recent = Adw.PreferencesGroup(title="Recent notifications")
        clear = Gtk.Button(icon_name="user-trash-symbolic", tooltip_text="Clear history",
                           valign=Gtk.Align.CENTER, css_classes=["flat"])
        clear.connect("clicked", self._on_clear)
        self.recent.set_header_suffix(clear)
        self.list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["boxed-list"])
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
            self.subtitle.set_label("Turn it on below to get your phone's notifications")
            self.dot.add_css_class("dot-off")
        elif phones:
            self.title.set_label(", ".join(phones))
            self.subtitle.set_label("Connected — notifications appear in your island")
            self.dot.add_css_class("dot-good")
        else:
            self.title.set_label("Waiting for phone")
            self.subtitle.set_label("Connects when your phone has something to send")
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

        self.list.remove_all()
        items = read_recent()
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
            row = Adw.ActionRow(title=GLib.markup_escape_text(title),
                                subtitle=GLib.markup_escape_text(f"{app} · {text}" if text else app),
                                subtitle_lines=2)
            row.add_prefix(Adw.Avatar(size=36, text=app, show_initials=True))
            row.add_suffix(Gtk.Label(label=when(n.get("received")), css_classes=["dim-label", "caption"]))
            self.list.append(row)

    # ------------------------------------------------------------ actions --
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
        """Show the transfer the receiver is running (asks it over its control socket)."""
        p = None
        try:
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.settimeout(0.3)
            s.connect(os.path.join(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}",
                                   "phone-notify.sock"))
            with s:
                s.sendall(b'{"cmd": "status"}\n')
                p = json.loads(s.makefile("rb").readline() or b"{}").get("progress")
        except (OSError, ValueError):
            p = None
        self.xfer.set_visible(bool(p))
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
        return True

    def _on_phone_screen(self, _row):
        """Ask the receiver to ask the phone; the window opens when the phone starts sharing."""
        try:
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.settimeout(3)
            s.connect(os.path.join(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}",
                                   "phone-notify.sock"))
            with s:
                s.sendall(b'{"cmd": "phone_screen"}\n')
                resp = json.loads(s.makefile("rb").readline() or b"{}")
        except (OSError, ValueError):
            resp = {"ok": False, "error": "The receiver isn't running. Turn on “Receive phone notifications”."}
        msg = "Tap “Start” on your phone to share its screen" if resp.get("ok") \
            else resp.get("error") or "Couldn't reach the phone"
        self.toasts.add_toast(Adw.Toast(title=msg, timeout=6))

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
        r = subprocess.run([sys.executable, sender, *paths], capture_output=True, text=True)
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
        except OSError:
            pass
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
