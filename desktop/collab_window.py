#!/usr/bin/env python3
"""
Infinite Collaboration: this computer's mouse and keyboard drive the phone.

Started by the receiver (fastlink.Bridge.collab_enter) when the pointer is
pushed past the screen edge the phone sits on (the GNOME extension watches
for that) or the shortcut is pressed. A translucent fullscreen window takes
the pointer and keyboard; the whole screen maps onto the phone's screen and
the phone shows a cursor (PhoneControlService's overlay).

Out on stdout, one JSON object per line (the receiver forwards each to the
phone as "phone_input"):
  {"e": "cursor", x, y}          pointer position, 0..1 on the phone
  {"e": "stroke", "pts": […]}    click / drag / long-press
  {"e": "scroll", x, y, dx, dy}  wheel
  {"e": "back" | "home" | "recents"}
  {"e": "text", text} / {"e": "key", key}
  {"e": "files", "paths": […]}   files dropped here go to the phone
  {"e": "exit"}                  back to the computer

Back to the computer: push the pointer past the opposite screen edge (the
side away from the phone), press Ctrl+Alt+Esc, or the shortcut again.
"""

import json
import sys
import time

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk  # noqa: E402

import theme  # noqa: E402

CSS = b"""
window.pl-collab { background-color: rgba(16, 20, 30, 0.18); }
.pl-collab-bar { background-color: rgba(28, 28, 30, 0.88); color: white;
                 border-radius: 999px; padding: 10px 20px; margin-top: 16px;
                 font-weight: 600; box-shadow: 0 8px 24px rgba(0, 0, 0, 0.30); }
"""
EDGE_PX = 2
EDGE_HOLD_S = 0.3
CURSOR_HZ = 30

KEYS = {Gdk.KEY_BackSpace: "BackSpace", Gdk.KEY_Delete: "Delete", Gdk.KEY_Return: "Return",
        Gdk.KEY_KP_Enter: "Return", Gdk.KEY_Left: "Left", Gdk.KEY_Right: "Right",
        Gdk.KEY_Home: "Home", Gdk.KEY_End: "End"}


def send(obj):
    try:
        sys.stdout.write(json.dumps(obj) + "\n")
        sys.stdout.flush()
    except (BrokenPipeError, ValueError):
        pass


def normalise(x, y, width, height):
    """Window point → (0..1, 0..1) on the phone."""
    if width <= 0 or height <= 0:
        return 0.5, 0.5
    return min(max(x / width, 0.0), 1.0), min(max(y / height, 0.0), 1.0)


class Window(Adw.ApplicationWindow):
    def __init__(self, app, name, side, entry_y):
        super().__init__(application=app, title=f"Controlling {name}",
                         css_classes=["pl-collab"], decorated=False)
        self.side = side                 # where the phone is: "right" or "left"
        self.pointer = (0.5, entry_y if entry_y is not None else 0.5)
        self.pending_cursor = None
        self.stroke = None
        self.edge_since = None
        self.leaving = False

        provider = Gtk.CssProvider()
        provider.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), provider,
                                                  Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        away = "left" if side == "right" else "right"
        bar = Gtk.Label(label=f"Controlling {name} · push the pointer past the {away} edge or "
                              "press Ctrl+Alt+Esc to come back · drop files to send them",
                        halign=Gtk.Align.CENTER, valign=Gtk.Align.START,
                        css_classes=["pl-collab-bar"])
        self.area = Gtk.Overlay(child=Gtk.Box(hexpand=True, vexpand=True))
        self.area.add_overlay(bar)
        self.area.set_focusable(True)
        self.set_content(self.area)

        motion = Gtk.EventControllerMotion()
        motion.connect("motion", self._moved)
        self.area.add_controller(motion)
        drag = Gtk.GestureDrag(button=Gdk.BUTTON_PRIMARY)
        drag.connect("drag-begin", self._drag_begin)
        drag.connect("drag-update", self._drag_update)
        drag.connect("drag-end", self._drag_end)
        self.area.add_controller(drag)
        for button, event in ((Gdk.BUTTON_SECONDARY, "back"), (Gdk.BUTTON_MIDDLE, "home")):
            click = Gtk.GestureClick(button=button)
            click.connect("pressed", lambda *_a, e=event: send({"e": e}))
            self.area.add_controller(click)
        scroll = Gtk.EventControllerScroll(flags=Gtk.EventControllerScrollFlags.BOTH_AXES)
        scroll.connect("scroll", self._scrolled)
        self.area.add_controller(scroll)
        keys = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self._key)
        self.add_controller(keys)
        drop = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
        drop.connect("drop", self._dropped)
        self.area.add_controller(drop)
        GLib.timeout_add(int(1000 / CURSOR_HZ), self._flush_cursor)
        GLib.timeout_add(50, self._check_edge)
        self.connect("close-request", lambda *_a: self._leave() or False)

    # ---------------------------------------------------------------- pointer
    def _size(self):
        return self.area.get_width(), self.area.get_height()

    def _moved(self, _controller, x, y):
        width, height = self._size()
        self.pointer = normalise(x, y, width, height)
        self.raw = (x, y, width)
        self.pending_cursor = self.pointer
        if self.stroke is not None:
            self._extend_stroke(*self.pointer)

    def _flush_cursor(self):
        if self.pending_cursor is not None:
            x, y = self.pending_cursor
            send({"e": "cursor", "x": round(x, 4), "y": round(y, 4)})
            self.pending_cursor = None
        return not self.leaving

    def _check_edge(self):
        raw = getattr(self, "raw", None)
        if raw is None or self.stroke is not None:
            return not self.leaving
        x, _y, width = raw
        at_far_edge = x <= EDGE_PX if self.side == "right" else x >= width - 1 - EDGE_PX
        now = time.monotonic()
        if at_far_edge:
            self.edge_since = self.edge_since or now
            if now - self.edge_since >= EDGE_HOLD_S:
                self._leave()
                return False
        else:
            self.edge_since = None
        return not self.leaving

    # ---------------------------------------------------------------- strokes
    def _drag_begin(self, _gesture, x, y):
        width, height = self._size()
        nx, ny = normalise(x, y, width, height)
        self.stroke = ([[round(nx, 4), round(ny, 4), 0]], time.monotonic())

    def _extend_stroke(self, nx, ny):
        points, started = self.stroke
        ms = int((time.monotonic() - started) * 1000)
        last = points[-1]
        if ms - last[2] >= 16 and (abs(nx - last[0]) > 0.002 or abs(ny - last[1]) > 0.002):
            points.append([round(nx, 4), round(ny, 4), ms])

    def _drag_update(self, _gesture, _dx, _dy):
        pass   # motion events already extend the stroke

    def _drag_end(self, _gesture, _dx, _dy):
        if self.stroke is None:
            return
        points, started = self.stroke
        self.stroke = None
        ms = int((time.monotonic() - started) * 1000)
        nx, ny = self.pointer
        if len(points) > 1 or ms >= 400:
            points.append([round(nx, 4), round(ny, 4), max(ms, points[-1][2] + 1)])
        else:
            points[0][2] = 0
            points.append([points[0][0], points[0][1], 60])
        if len(points) > 60:
            step = len(points) / 60
            points = [points[int(i * step)] for i in range(60)] + [points[-1]]
        send({"e": "stroke", "pts": points})

    def _scrolled(self, controller, dx, dy):
        unit = 1.0 if controller.get_unit() == Gdk.ScrollUnit.WHEEL else 1 / 40
        x, y = self.pointer
        send({"e": "scroll", "x": round(x, 4), "y": round(y, 4), "dx": round(dx * unit, 2),
              "dy": round(dy * unit, 2)})
        return True

    # --------------------------------------------------------------- keyboard
    def _key(self, _controller, keyval, _code, state):
        ctrl = state & Gdk.ModifierType.CONTROL_MASK
        alt = state & Gdk.ModifierType.ALT_MASK
        if keyval == Gdk.KEY_Escape and ctrl and alt:
            self._leave()
            return True
        if keyval == Gdk.KEY_Escape:
            send({"e": "back"})
            return True
        if ctrl and keyval in (Gdk.KEY_v, Gdk.KEY_V):
            self.get_clipboard().read_text_async(None, self._paste)
            return True
        if ctrl or alt:
            return False
        if keyval in KEYS:
            send({"e": "key", "key": KEYS[keyval]})
            return True
        char = Gdk.keyval_to_unicode(keyval)
        if char and char >= 32:
            send({"e": "text", "text": chr(char)})
            return True
        return False

    def _paste(self, clipboard, result):
        try:
            text = clipboard.read_text_finish(result)
        except GLib.Error:
            return
        if text:
            send({"e": "text", "text": text[:5000]})

    def _dropped(self, _target, value, _x, _y):
        paths = [f.get_path() for f in value.get_files() if f.get_path()]
        if paths:
            send({"e": "files", "paths": paths})
        return True

    def _leave(self):
        if self.leaving:
            return
        self.leaving = True
        send({"e": "exit"})
        self.get_application().quit()


class App(Adw.Application):
    def __init__(self, name, side, entry_y):
        super().__init__(application_id="com.notifybridge.Collab",
                         flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.args = (name, side, entry_y)
        self.win = None

    def do_activate(self):
        theme.apply_saved_scheme()  # light by default, like the suite
        if self.win is None:
            self.win = Window(self, *self.args)
        self.win.fullscreen()
        self.win.present()
        self.win.area.grab_focus()


def main():
    name = sys.argv[1] if len(sys.argv) > 1 else "Phone"
    side = sys.argv[2] if len(sys.argv) > 2 and sys.argv[2] in ("left", "right") else "right"
    try:
        entry_y = float(sys.argv[3]) if len(sys.argv) > 3 else None
    except ValueError:
        entry_y = None
    App(name, side, entry_y).run([sys.argv[0]])
    try:
        sys.stdout.flush()
    except (OSError, ValueError):
        pass


if __name__ == "__main__":
    main()
