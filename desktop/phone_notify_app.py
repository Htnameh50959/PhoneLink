#!/usr/bin/env python3
"""Phone Notify — window for the Bluetooth phone-notification receiver.

Shows whether your phone is connected, lets you turn the background receiver
on/off (it also starts at login), and lists recently received notifications.
"""

import datetime
import json
import os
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
        super().__init__(application=app, title="Phone Notify")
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
            subtitle="Open Notify Bridge on your phone and choose this computer")
        how.add_prefix(Gtk.Image(icon_name="phone-symbolic"))
        group.add(how)
        page.append(group)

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
