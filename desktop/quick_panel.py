#!/usr/bin/env python3
"""The panel under PhoneLink's top-bar icon on desktops without GNOME (top_bar.py): what the GNOME
extension's menu shows, and looking like it. A second click on the icon closes it.

GTK 3 through X11 where there is one: a Wayland window can't choose its place on the screen."""
import json
import os
import subprocess
import sys
import threading
import time

if os.environ.get("DISPLAY"):
    os.environ["GDK_BACKEND"] = "x11"

import gi  # noqa: E402

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk, Pango  # noqa: E402

import top_bar  # noqa: E402
from notification_policy import load_settings, save_settings  # noqa: E402

WIDTH = 372
STATE = os.path.join(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}", "phonelink-panel")
# id: label, icon. The same ones, in the same order, as the extension's (gnome-extension/shortcuts.js).
TILES = {
    "ring": ("Find phone", "find-location-symbolic"), "hotspot": ("Turn on hotspot", "network-wireless-hotspot-symbolic"),
    "mirror": ("Mirror", "phone-symbolic"), "send-files": ("Send files", "document-send-symbolic"),
    "calls": ("Calls", "call-start-symbolic"), "share-mouse": ("Share mouse", "input-mouse-symbolic"),
    "webcam": ("Camera & Mic", "camera-web-symbolic"), "phone-files": ("Phone files", "folder-remote-symbolic"),
    "open-link": ("Open link", "web-browser-symbolic"), "clipboard": ("Clipboard", "edit-paste-symbolic"),
    "continue": ("Continue", "mail-send-symbolic"), "mute": ("Mute alerts", "notifications-disabled-symbolic"),
    "received": ("Received", "folder-download-symbolic"),
}
PAGES = {"calls": "calls", "webcam": "camera", "phone-files": "files"}
OFFLINE_OK = {"received", "mute", "calls"}      # what works without a phone
CSS = b"""
window { background: transparent; }
* { outline: none; -gtk-icon-shadow: none; text-shadow: none; box-shadow: none; }
.sheet { background: #1c1c1e; border: 1px solid #3a3a3c; border-radius: 26px; padding: 14px 12px; color: #fff; }
.module { background: rgba(255,255,255,.09); border-radius: 22px; padding: 12px 14px; }
.module label, .sheet label { color: #fff; }
.sheet .title { font-weight: 700; font-size: 15px; }
.sheet .dim { color: #98989f; font-size: 12px; }
.badge { background: #0a84ff; border-radius: 99px; min-width: 44px; min-height: 44px; color: #fff; }
.badge.off { background: rgba(255,255,255,.16); }
button { background: transparent; border: none; padding: 0; color: #fff; min-width: 0; min-height: 0; }
button.pill { background: rgba(118,118,128,.28); border-radius: 99px; padding: 5px 16px; }
.sheet button.pill label { color: #0a84ff; font-weight: 800; }
button.pill:hover { background: rgba(118,118,128,.45); }
.tile .circle { background: rgba(255,255,255,.16); border-radius: 99px; min-width: 48px; min-height: 48px; color: #fff; }
.tile:hover .circle, .tile:focus .circle { background: rgba(255,255,255,.27); }
.tile label { font-size: 11px; color: rgba(255,255,255,.86); }
.tile:disabled { opacity: .42; }
.tile.on .circle { background: #0a84ff; } .tile.ring.on .circle { background: #ff9f0a; }
.tile.mute.on .circle { background: #5e5ce6; } .tile.hotspot.on .circle { background: #30d158; }
button.round { border-radius: 99px; min-width: 38px; min-height: 38px; }
button.round:hover { background: rgba(255,255,255,.14); }
button.answer, button.decline, button.soft { border-radius: 99px; min-width: 44px; min-height: 44px; }
button.answer { background: #30d158; } button.decline { background: #ff453a; } button.soft { background: rgba(255,255,255,.18); }
button.line { border-radius: 14px; padding: 8px 12px; } button.line:hover { background: rgba(255,255,255,.1); }
entry { background: rgba(255,255,255,.12); color: #fff; border: none; border-radius: 12px; padding: 8px 12px; }
"""


def notify(title, body=""):
    subprocess.Popen(["notify-send", "--app-name=PhoneLink", "--icon=phone", title, body], stderr=subprocess.DEVNULL)


def describe(status, now):
    """What the panel says: title, line under it, whether a phone is there, its report."""
    if status is None:
        return "PhoneLink", "The receiver isn't running", None
    phones = status.get("phones") or []
    phone = next((p for p in phones if p.get("link")), phones[0] if phones else None)
    if phone is None:
        return "No phone connected", "Open the app on your phone", None
    parts = [{"internet": "Internet", "wifi": "Wi-Fi"}.get(phone.get("route"), "Bluetooth")]
    report = phone.get("status") or {}
    if isinstance(report.get("battery"), (int, float)):
        parts.append(f"{round(report['battery'])}%" + (" · charging" if report.get("charging") else ""))
    quality = ((phone.get("link") or {}).get("quality") or {}).get("label")
    if quality:
        parts.append(f"{quality.lower()} link")
    return phone.get("name") or "Phone", " · ".join(parts), phone


class Panel(Gtk.Window):
    def __init__(self, request=top_bar.request, shown=True):
        super().__init__(title="PhoneLink", decorated=False, resizable=False, skip_taskbar_hint=True, skip_pager_hint=True,
                         type_hint=Gdk.WindowTypeHint.DIALOG, accept_focus=True, focus_on_map=True)
        self.request, self.busy, self.asked, self.wanted, self.was_active, self.gone = request, False, set(), None, False, False
        visual = self.get_screen().get_rgba_visual()
        if visual:
            self.set_visual(visual)
        self.set_app_paintable(True)
        self.set_keep_above(True)
        self.sheet = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.sheet.get_style_context().add_class("sheet")
        self.sheet.set_size_request(WIDTH, -1)
        self.add(self.sheet)
        self._build()
        self.show_status(None, [])
        if shown:
            self.connect("key-press-event", lambda _w, e: e.keyval == Gdk.KEY_Escape and self.leave())
            self.connect("focus-in-event", self._focused)
            self.connect("focus-out-event", lambda *_: self.leave() if self.was_active else None)
            self.connect("size-allocate", lambda *_: self.place())
            self.connect("destroy", lambda *_: self.leave())
            self.refresh()
            GLib.timeout_add(1500, self.refresh)

    # building -------------------------------------------------------------
    @staticmethod
    def _styled(widget, *names):
        for name in names:
            widget.get_style_context().add_class(name)
        return widget

    @staticmethod
    def _label(text, *names, **more):
        # It asks for no room of its own: a long line would make the whole panel wider while it's open
        return Panel._styled(Gtk.Label(label=text, xalign=0, ellipsize=Pango.EllipsizeMode.END, max_width_chars=1,
                                       hexpand=True, **more), *names)

    def _icon_button(self, icon, size, names, run, name):
        button = self._styled(Gtk.Button(valign=Gtk.Align.CENTER), *names)
        image = Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.BUTTON)
        image.set_pixel_size(size)
        button.add(image)
        button.get_accessible().set_name(name)
        button.connect("clicked", lambda _b: run())
        return button

    def _module(self, vertical=False, spacing=12):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL if vertical else Gtk.Orientation.HORIZONTAL, spacing=spacing)
        self.sheet.pack_start(self._styled(box, "module"), False, False, 0)
        return box

    def _build(self):
        card = self._module()
        self.badge = self._styled(Gtk.Box(valign=Gtk.Align.CENTER), "badge")
        image = Gtk.Image.new_from_icon_name("phone-symbolic", Gtk.IconSize.BUTTON)
        image.set_pixel_size(20)
        self.badge.pack_start(image, True, True, 0)
        words = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.CENTER)
        self.name, self.detail = self._label("", "title"), self._label("", "dim")
        words.add(self.name)
        words.add(self.detail)
        self.open_button = self._styled(Gtk.Button(label="Open", valign=Gtk.Align.CENTER), "pill")
        self.open_button.connect("clicked", lambda _b: self.page("home" if self.phone or self.status is None else "devices"))
        card.pack_start(self.badge, False, False, 0)
        card.pack_start(words, True, True, 0)
        card.pack_start(self.open_button, False, False, 0)

        self.call = self._module(spacing=10)
        self.call.set_no_show_all(True)

        grid = Gtk.Grid(column_homogeneous=True, row_spacing=10)
        self._module().pack_start(grid, True, True, 0)
        self.tiles, self.labels = {}, {}
        for i, (key, (label, icon)) in enumerate(TILES.items()):
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            circle = self._styled(Gtk.Box(halign=Gtk.Align.CENTER), "circle")
            image = Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.BUTTON)
            image.set_pixel_size(18)
            circle.pack_start(image, True, True, 0)
            text = Gtk.Label(label=label, ellipsize=Pango.EllipsizeMode.END, max_width_chars=1, hexpand=True)
            box.add(circle)
            box.add(text)
            button = self._styled(Gtk.Button(hexpand=True), "tile", key)
            button.add(box)
            button.connect("clicked", lambda _b, k=key: self.tile(k))
            self.tiles[key], self.labels[key] = button, text
            grid.attach(button, i % 4, i // 4, 1, 1)

        self.media = self._module(spacing=4)
        self.media.pack_start(self._label("Phone media", "title"), True, True, 0)
        for action, icon, name in (("previous", "media-skip-backward-symbolic", "Previous"), ("play_pause", "media-playback-start-symbolic", "Play or pause"),
                                   ("next", "media-skip-forward-symbolic", "Next")):
            self.media.pack_start(self._icon_button(icon, 16, ["round"], lambda a=action: self.ask({"cmd": "phone_media", "action": a}), name), False, False, 0)

        line = self._styled(Gtk.Button(), "line")
        row = Gtk.Box(spacing=10)
        row.add(Gtk.Image.new_from_icon_name("emblem-system-symbolic", Gtk.IconSize.BUTTON))
        row.add(Gtk.Label(label="PhoneLink settings"))
        line.add(row)
        line.connect("clicked", lambda _b: self.page("settings"))
        self.sheet.pack_start(line, False, False, 0)

    # what it shows --------------------------------------------------------
    def show_status(self, status, calls):
        self.status = status
        title, detail, self.phone = describe(status, time.time())
        self.name.set_text(title)
        self.detail.set_text(detail)
        self.open_button.set_label("Open" if self.phone or status is None else "Connect")
        self._mark(self.badge, "off", not self.phone)
        report = (self.phone or {}).get("status") or {}
        ringing, hotspot = bool((self.phone or {}).get("ringing")), bool(report.get("hotspot"))
        muted = time.time() < float(load_settings().get("mute_until") or 0)
        if self.wanted and (self.wanted[0] == hotspot or time.time() > self.wanted[1] + 25
                            or float(report.get("hotspot_failed_at") or 0) >= self.wanted[1]):
            self.wanted = None
        for key, button in self.tiles.items():
            button.set_sensitive((bool(self.phone) or key in OFFLINE_OK) and not (key == "hotspot" and self.wanted))
        for key, on, yes, no in (("ring", ringing, "Stop ringing", "Find phone"), ("mute", muted, "Muted 1 h", "Mute alerts"),
                                 ("hotspot", hotspot, "Turn off hotspot", "Turn on hotspot")):
            self._mark(self.tiles[key], "on", on)
            self.labels[key].set_text(yes if on else no)
        if self.wanted:
            self.labels["hotspot"].set_text("Switching…")
        self.media.set_visible(bool(self.phone))
        self.show_call(next((c for c in calls if c.get("state") == "ringing"), calls[0] if calls else None))

    def show_call(self, call):
        now = json.dumps(call, sort_keys=True, default=str) if call else None
        if now == getattr(self, "call_shown", ""):
            return
        self.call_shown = now
        for child in self.call.get_children():
            child.destroy()
        self.call.set_visible(bool(call))
        if not call:
            return
        ringing = call.get("state") == "ringing"
        words = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.CENTER)
        words.add(self._label(f"{call['name']} is calling" if ringing else f"On a call with {call['name']}", "title"))
        words.add(self._label(" · ".join(x for x in (call.get("detail"), call.get("app")) if x), "dim"))
        self.call.pack_start(words, True, True, 0)

        def button(icon, style, action, name):
            self.call.pack_start(self._icon_button(icon, 18, [style], lambda: self.ask(
                {"cmd": "call_action", "phone": call.get("phone"), "key": call.get("key"), "action": action}), name), False, False, 0)
        if not ringing:
            button("call-stop-symbolic", "decline", "hangup", "Hang up")
        else:
            if call.get("can_silence") and not call.get("silenced"):
                button("audio-volume-muted-symbolic", "soft", "silence", "Silence")
            button("call-stop-symbolic", "decline", "decline", "Decline")
            if call.get("can_answer") is not False:
                button("call-start-symbolic", "answer", "answer", "Answer")
        for child in self.call.get_children():
            child.show_all()

    def _mark(self, widget, name, on):
        context = widget.get_style_context()
        context.add_class(name) if on else context.remove_class(name)

    # what it does ---------------------------------------------------------
    def refresh(self):
        if self.gone:
            return GLib.SOURCE_REMOVE
        if self.busy:
            return GLib.SOURCE_CONTINUE
        self.busy = True

        def run():
            answers = []
            for command in ("status", "calls"):
                try:
                    answers.append(self.request({"cmd": command}))
                except (OSError, ValueError, RuntimeError):
                    answers.append(None)

            def done():
                self.busy = False
                self.show_status(answers[0], (answers[1] or {}).get("calls") or [])
            GLib.idle_add(done)
        threading.Thread(target=run, daemon=True).start()
        return GLib.SOURCE_CONTINUE

    def ask(self, payload, close=False, done=None):
        """Ask the receiver; what went wrong becomes a notification. The program ends after its last answer."""
        if close:
            self.hide()
        token = object()
        self.asked.add(token)

        def run():
            error = answer = None
            try:
                answer = self.request(payload)
            except (OSError, ValueError, RuntimeError) as failed:
                error = str(failed)

            def after():
                self.asked.discard(token)
                if error is not None:
                    self.wanted = None
                    notify("PhoneLink", error[:300])
                elif done:
                    done(answer)
                self.leave() if close or self.gone else self.refresh()
            GLib.idle_add(after)
        threading.Thread(target=run, daemon=True).start()

    def page(self, name):
        self.hide()
        top_bar.launch("phone_notify_app.py", "--page", name)
        self.leave()

    def tile(self, key):
        if key in PAGES:
            self.page(PAGES[key])
        elif key == "ring":
            self.ask({"cmd": "stop_ring" if (self.phone or {}).get("ringing") else "ring"})
        elif key == "hotspot":
            on = not ((self.phone or {}).get("status") or {}).get("hotspot")
            self.wanted = (on, time.time())
            self.tiles["hotspot"].set_sensitive(False)
            self.labels["hotspot"].set_text("Switching…")
            self.ask({"cmd": "hotspot", "on": on})
        elif key == "mirror":
            self.ask({"cmd": "phone_screen"}, close=True)
        elif key == "share-mouse":
            self.ask({"cmd": "collab_enter"}, close=True)
        elif key == "send-files":
            self.hide()
            top_bar.launch("top_bar.py", "--send-files")
            self.leave()
        elif key == "open-link":
            self.link_field()
        elif key == "clipboard":
            text = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).wait_for_text()
            if not text:
                notify("PhoneLink", "The clipboard has no text to send")
            else:
                self.ask({"cmd": "clipboard", "text": text[:100000]}, close=True, done=lambda _a: notify("PhoneLink", "Clipboard sent to your phone"))
        elif key == "continue":
            self.ask({"cmd": "continue"}, close=True, done=lambda a: notify("PhoneLink", f"Continued on your phone: {a.get('sent')}"))
        elif key == "mute":
            settings = load_settings()
            settings["mute_until"] = 0 if time.time() < float(settings.get("mute_until") or 0) else time.time() + 3600
            save_settings(settings)
            self.refresh()
        elif key == "received":
            path = os.path.expanduser("~/Downloads/Phone")
            os.makedirs(path, exist_ok=True)
            subprocess.Popen(["xdg-open", path], start_new_session=True)
            self.leave()

    def link_field(self):
        if getattr(self, "field", None):
            self.field.grab_focus()
            return
        self.field = Gtk.Entry(placeholder_text="Web address to open on the phone")
        self.field.connect("activate", lambda e: e.get_text().strip() and self.ask(
            {"cmd": "open_url", "url": e.get_text().strip()}, close=True))
        self.sheet.pack_start(self.field, False, False, 0)
        self.sheet.reorder_child(self.field, 3)
        self.field.show()
        self.field.grab_focus()

    # its place ------------------------------------------------------------
    def place(self):
        """Under the bar, on the right, where these icons are."""
        display = Gdk.Display.get_default()
        monitor = display.get_primary_monitor() or display.get_monitor(0)
        area, whole = monitor.get_workarea(), monitor.get_geometry()
        width, _height = self.get_size()
        top = max(area.y, whole.y + 28)     # a bar that doesn't say it takes room
        self.move(area.x + area.width - width - 8, top + 6)

    def _focused(self, *_args):
        self.was_active = True

    def leave(self):
        """Closes it; the program itself ends once the receiver has answered what was asked."""
        if not self.gone:
            self.gone = True        # said once: by the next time, another panel may be open
            self.hide()
            try:
                with open(STATE, "w", encoding="utf-8") as f:
                    f.write(f"closed {time.time()}")
            except OSError:
                pass
        if not self.asked:
            Gtk.main_quit()
        return True

    def present_now(self):
        """In front and with the keyboard. It's started by the receiver, so it needs the time of now for that."""
        now = Gdk.CURRENT_TIME
        if type(self.get_window()).__name__ == "X11Window":
            gi.require_version("GdkX11", "3.0")
            from gi.repository import GdkX11
            self.get_window().set_events(self.get_window().get_events() | Gdk.EventMask.PROPERTY_CHANGE_MASK)
            now = GdkX11.x11_get_server_time(self.get_window())
            self.get_window().set_user_time(now)
        self.present_with_time(now)


def second_click(clicked):
    """The panel is open, or this very click has just closed it by taking the focus away."""
    try:
        with open(STATE, encoding="utf-8") as f:
            what, value = f.read().split()
    except (OSError, ValueError):
        return False
    if what == "closed":
        return 0 <= clicked - float(value) + 0.1 < 0.6
    try:
        with open(f"/proc/{int(value)}/cmdline", "rb") as f:
            if b"quick_panel.py" not in f.read():
                return False
        os.kill(int(value), 15)
    except (OSError, ValueError):
        return False
    return True


def look():
    settings = Gtk.Settings.get_default()
    settings.set_property("gtk-icon-theme-name", "Adwaita")     # has all of these icons
    settings.set_property("gtk-theme-name", "Adwaita")
    provider = Gtk.CssProvider()
    provider.load_from_data(CSS)
    Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_USER)


def main():
    try:
        clicked = float(sys.argv[1])
    except (IndexError, ValueError):
        clicked = time.time()
    if second_click(clicked):
        return
    look()
    with open(STATE, "w", encoding="utf-8") as f:
        f.write(f"open {os.getpid()}")
    panel = Panel()
    panel.sheet.show_all()
    panel.show_status(None, [])
    panel.realize()
    panel.present_now()
    GLib.timeout_add(150, lambda: panel.gone or panel.is_active() or panel.present_now())   # asked again once it's on the screen
    GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, 15, lambda: panel.asked.clear() or panel.leave())
    Gtk.main()


if __name__ == "__main__":
    main()
