#!/usr/bin/env python3
"""
The call window: answer, decline, silence or reply to a phone call from the
computer, hang up, or call a number through the phone.

  call_window.py --call KEY [--phone ID]   a call the phone reported
  call_window.py [--phone ID]              the dialpad ("Call a number")

Opened by the receiver when the phone rings or makes a call, or a call notification is
clicked (calls.Calls.open_window); the suite's Calls page (modules/calls.py)
has the same dialpad inside the main window. It talks to the receiver over its control socket
("calls", "call_action", "call_dial") and follows the call by polling, so it
shows the call once it is answered and closes itself when it ends. A number
dialled here turns into that call as soon as the phone reports it.
"""

import argparse
import time

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk  # noqa: E402

import hub  # noqa: E402
import theme  # noqa: E402

QUICK_REPLIES = (
    "Can't talk now. I'll call you back.",
    "I'm in a meeting. Can you text me?",
    "On my way.",
    "Call you later.",
)
KEYPAD = (("1", ""), ("2", "ABC"), ("3", "DEF"), ("4", "GHI"), ("5", "JKL"), ("6", "MNO"),
          ("7", "PQRS"), ("8", "TUV"), ("9", "WXYZ"), ("*", ""), ("0", "+"), ("#", ""))

CSS = """
.pl-call-avatar { border-radius: 999px; min-width: 104px; min-height: 104px;
                  background-image: linear-gradient(180deg, #A5ABB8, #858994); color: white;
                  font-size: 42px; font-weight: 600; margin-top: 10px; }
.pl-call-name { font-size: 28px; font-weight: 600; letter-spacing: 0.2px; }
.pl-call-state { font-size: 15px; opacity: 0.7; }
button.pl-round { border-radius: 999px; min-width: 68px; min-height: 68px; padding: 0;
                  color: white; background-image: none; box-shadow: none; }
button.pl-round image { -gtk-icon-size: 28px; }
button.pl-answer { background-color: #34C759; }
button.pl-answer:hover { background-color: #2DB14F; }
button.pl-decline { background-color: #FF3B30; }
button.pl-decline:hover { background-color: #E5352B; }
button.pl-key { border-radius: 999px; min-width: 66px; min-height: 66px; padding: 0;
                background-color: #E5E5EA; background-image: none; box-shadow: none; }
button.pl-key:hover { background-color: #D8D8DE; }
button.pl-key:active { background-color: #C7C7CC; }
.pl-key-digit { font-size: 26px; font-weight: 400; }
.pl-key-letters { font-size: 9px; font-weight: 700; letter-spacing: 1.5px; opacity: 0.6; }
entry.pl-dial-number { font-size: 30px; font-weight: 500; min-height: 56px;
                       background: transparent; box-shadow: none; outline: none; }
.pl-call-title { font-size: 22px; font-weight: 700; }
"""
DARK_CSS = """
button.pl-key { background-color: #333333; }
button.pl-key:hover { background-color: #3D3D3D; }
button.pl-key:active { background-color: #4A4A4A; }
"""


_css_installed = False


def install_css():
    """The call styles (round buttons, keypad), once per process; the suite's Calls page uses them too."""
    global _css_installed
    if _css_installed or Gdk.Display.get_default() is None:
        return
    provider = Gtk.CssProvider()
    style_manager = Adw.StyleManager.get_default()

    def apply(*_args):
        provider.load_from_string(CSS + (DARK_CSS if style_manager.get_dark() else ""))

    apply()
    style_manager.connect("notify::dark", apply)
    Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), provider,
                                              Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1)
    _css_installed = True


PRESS_AGAIN_S = 3


class Presses:
    """One press is enough: a double-click mustn't send a button twice. Only that same
    button waits, and only briefly: Decline still works after Answer, and Answer can be
    pressed again if the phone didn't pick up."""

    def __init__(self):
        self.last = None      # (call key, state, action)
        self.at = 0.0

    def repeated(self, call, action):
        return (action != "silence" and self.last == (call.get("key"), call.get("state"), action)
                and time.monotonic() - self.at < PRESS_AGAIN_S)

    def sent(self, call, action):
        self.last = (call.get("key"), call.get("state"), action)
        self.at = time.monotonic()


def initials(name):
    words = [w for w in str(name or "").replace("+", "").split() if w[:1].isalnum()]
    if not words:
        return "?"
    if words[0][0].isdigit():
        return "#"
    return "".join(w[0] for w in words[:2]).upper()


def round_action(icon_name, text, css, on_click):
    """A big round call button with its name under it."""
    button = Gtk.Button(icon_name=icon_name, css_classes=["pl-round", css], halign=Gtk.Align.CENTER,
                        tooltip_text=text)
    button.connect("clicked", on_click)
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
    box.append(button)
    box.append(Gtk.Label(label=text, css_classes=["caption"]))
    return box, button


class CallWindow(Adw.ApplicationWindow):
    def __init__(self, app, key=None, phone=None):
        super().__init__(application=app, title="PhoneLink call", default_width=380,
                         default_height=600, resizable=False)
        self.add_css_class("pl-root")
        self.key = key
        self.phone = phone
        self.call = None
        self.presses = Presses()
        self.started = None        # when the call became active
        self.dialled_at = 0.0      # a dial request is waiting for its call to show up
        self.seen = False          # the call was there at least once
        self.ended_at = None

        self.toast = Adw.ToastOverlay()
        view = Adw.ToolbarView()
        header = Adw.HeaderBar(title_widget=Gtk.Label(label="Phone", css_classes=["heading"]),
                               css_classes=["pl-headerbar"])
        view.add_top_bar(header)
        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE)
        self.stack.add_named(self._build_call(), "call")
        self.stack.add_named(self._build_dial(), "dial")
        view.set_content(self.stack)
        self.toast.set_child(view)
        self.set_content(self.toast)

        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._on_key)
        self.add_controller(keys)

        self.stack.set_visible_child_name("call" if key else "dial")
        self._poll()
        GLib.timeout_add(1000, self._poll)

    # ---------------------------------------------------------------- views --
    def _build_call(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, margin_top=28,
                      margin_bottom=24, margin_start=24, margin_end=24)
        self.avatar = Gtk.Label(label="?", css_classes=["pl-call-avatar"], halign=Gtk.Align.CENTER)
        box.append(self.avatar)
        self.name_label = Gtk.Label(label="", css_classes=["pl-call-name"], wrap=True, justify=Gtk.Justification.CENTER,
                                    margin_top=8)
        self.detail_label = Gtk.Label(label="", css_classes=["dim-label"], wrap=True)
        self.state_label = Gtk.Label(label="", css_classes=["pl-call-state"])
        for widget in (self.name_label, self.detail_label, self.state_label):
            box.append(widget)

        # Ringing: Decline / Answer, then Silence and Reply with message.
        self.ring_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16, margin_top=22,
                                vexpand=True, valign=Gtk.Align.END)
        buttons = Gtk.Box(spacing=72, halign=Gtk.Align.CENTER)
        decline, _ = round_action("call-stop-symbolic", "Decline", "pl-decline",
                                  lambda _b: self._act("decline"))
        answer, self.answer_button = round_action("call-start-symbolic", "Answer", "pl-answer",
                                                  lambda _b: self._act("answer"))
        buttons.append(decline)
        buttons.append(answer)
        self.ring_box.append(buttons)
        extras = Gtk.Box(spacing=10, halign=Gtk.Align.CENTER)
        self.silence_button = theme.button("Silence", "audio-volume-muted-symbolic", css="pl-soft",
                                           on_click=lambda _b: self._act("silence"))
        self.reply_toggle = Gtk.ToggleButton(child=Adw.ButtonContent(label="Reply with message",
                                                                     icon_name="mail-send-symbolic"),
                                             css_classes=["pl-soft"])
        extras.append(self.silence_button)
        extras.append(self.reply_toggle)
        self.ring_box.append(extras)

        self.reply_revealer = Gtk.Revealer(transition_type=Gtk.RevealerTransitionType.SLIDE_DOWN)
        self.reply_toggle.bind_property("active", self.reply_revealer, "reveal-child",
                                        GObject.BindingFlags.SYNC_CREATE)
        replies = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        for text in QUICK_REPLIES:
            row = Gtk.Button(label=text, css_classes=["flat"], halign=Gtk.Align.FILL)
            row.get_child().set_xalign(0)
            row.connect("clicked", lambda _b, t=text: self._act("reply", t))
            replies.append(row)
        own = Gtk.Box(spacing=6)
        self.reply_entry = Gtk.Entry(placeholder_text="Write your own…", hexpand=True)
        self.reply_entry.connect("activate", lambda _e: self._act("reply", self.reply_entry.get_text()))
        own.append(self.reply_entry)
        own.append(theme.button(icon_name="mail-send-symbolic", css="suggested-action", tooltip="Decline and send",
                                on_click=lambda _b: self._act("reply", self.reply_entry.get_text())))
        replies.append(own)
        self.reply_revealer.set_child(replies)
        self.ring_box.append(self.reply_revealer)
        box.append(self.ring_box)

        # On a call: Hang up.
        self.active_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, vexpand=True,
                                  valign=Gtk.Align.END, halign=Gtk.Align.CENTER)
        hangup, _ = round_action("call-stop-symbolic", "Hang up", "pl-decline", lambda _b: self._act("hangup"))
        self.active_box.append(hangup)
        self.active_box.append(Gtk.Label(label="Talk on the phone: its audio stays on the phone.",
                                         css_classes=["caption", "dim-label"], margin_top=10))
        box.append(self.active_box)
        return box

    def _build_dial(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14, margin_top=20,
                      margin_bottom=24, margin_start=28, margin_end=28)
        box.append(Gtk.Label(label="Call a number", css_classes=["pl-call-title"]))
        box.append(Gtk.Label(label="Your phone places the call.", css_classes=["dim-label"]))
        self.number = Gtk.Entry(css_classes=["pl-dial-number"], xalign=0.5, input_purpose=Gtk.InputPurpose.PHONE,
                                placeholder_text="Number")
        self.number.connect("activate", lambda _e: self._dial())
        box.append(self.number)
        grid = Gtk.Grid(row_spacing=10, column_spacing=22, halign=Gtk.Align.CENTER)
        for index, (digit, letters) in enumerate(KEYPAD):
            inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.CENTER)
            inner.append(Gtk.Label(label=digit, css_classes=["pl-key-digit"]))
            inner.append(Gtk.Label(label=letters or " ", css_classes=["pl-key-letters"]))
            key = Gtk.Button(child=inner, css_classes=["pl-key"])
            key.connect("clicked", lambda _b, d=digit: self._type(d))
            grid.attach(key, index % 3, index // 3, 1, 1)
        box.append(grid)
        row = Gtk.Box(spacing=40, halign=Gtk.Align.CENTER, margin_top=6)
        spacer = Gtk.Box(width_request=48)
        call, self.call_button = round_action("call-start-symbolic", "Call", "pl-answer", lambda _b: self._dial())
        erase = theme.button(icon_name="edit-clear-symbolic", css="flat circular", tooltip="Delete",
                             on_click=lambda _b: self._erase())
        erase.set_size_request(48, 48)
        row.append(spacer)
        row.append(call)
        row.append(erase)
        box.append(row)
        return box

    # ---------------------------------------------------------- following --
    def _poll(self):
        reply = hub.control({"cmd": "calls"}, timeout=1.5)
        calls = reply.get("calls") or [] if reply.get("ok") else []
        if self.phone:
            calls = [c for c in calls if c.get("phone") == self.phone] or calls
        call = None
        if self.key:
            call = next((c for c in calls if c.get("key") == self.key), None)
        elif self.dialled_at and time.monotonic() - self.dialled_at < 30:
            call = next((c for c in calls if c.get("state") == "active"), None)
            if call:  # the number we dialled is now a call: follow it
                self.key = call["key"]
                self.phone = call.get("phone")
        if call:
            self.seen = True
            self.ended_at = None
            self._show(call)
        elif self.key and self.stack.get_visible_child_name() == "call":
            if not reply.get("ok"):
                self.state_label.set_label("PhoneLink isn't running")
            elif self.seen or self.ended_at is None:
                self.state_label.set_label("Call ended")
                self.ring_box.set_visible(False)
                self.active_box.set_visible(False)
                self.ended_at = self.ended_at or time.monotonic()
            if self.ended_at and time.monotonic() - self.ended_at > 2.5:
                self.close()
                return False
        return True

    def _show(self, call):
        if self.stack.get_visible_child_name() != "call":
            self.stack.set_visible_child_name("call")
        self.call = call
        name = call.get("name") or "Unknown caller"
        self.avatar.set_label(initials(name))
        self.name_label.set_label(name)
        self.detail_label.set_label(" · ".join(x for x in (call.get("detail"), call.get("app")) if x))
        ringing = call.get("state") == "ringing"
        self.ring_box.set_visible(ringing)
        self.active_box.set_visible(not ringing)
        if ringing:
            self.started = None
            self.state_label.set_label("Incoming call · silenced" if call.get("silenced") else "Incoming call")
            self.answer_button.set_sensitive(call.get("can_answer", True))
            self.silence_button.set_sensitive(bool(call.get("can_silence")) and not call.get("silenced"))
            self.reply_toggle.set_visible(bool(call.get("can_reply")))
        else:
            self.started = self.started or time.monotonic()
            seconds = int(time.monotonic() - self.started)
            self.state_label.set_label(f"On a call · {seconds // 60:02d}:{seconds % 60:02d}")

    # -------------------------------------------------------------- actions --
    def _act(self, action, text=""):
        if not self.call:
            return
        if self.presses.repeated(self.call, action):
            return
        if action == "reply" and not str(text).strip():
            self._say("Type a message first")
            return
        reply = hub.control({"cmd": "call_action", "phone": self.call.get("phone"), "key": self.call.get("key"),
                             "action": action, "text": text})
        if not reply.get("ok"):
            self._say(reply.get("error") or "That didn't work")
            return
        self.presses.sent(self.call, action)
        if action == "reply":
            self._say("Declined; sending your message")
            self.reply_toggle.set_active(False)
        elif action == "silence":
            self.silence_button.set_sensitive(False)
            self.state_label.set_label("Incoming call · silenced")
        self._poll()

    def _type(self, digit):
        self.number.set_text(self.number.get_text() + digit)
        self.number.set_position(-1)

    def _erase(self):
        self.number.set_text(self.number.get_text()[:-1])
        self.number.set_position(-1)

    def _dial(self):
        reply = hub.control({"cmd": "call_dial", "number": self.number.get_text(), "phone": self.phone,
                             "from_window": True})
        if not reply.get("ok"):
            self._say(reply.get("error") or "That didn't work")
            return
        self.dialled_at = time.monotonic()
        self._say(f"Calling {reply.get('number')} on your phone…")

    def _on_key(self, _controller, keyval, _code, _state):
        if self.stack.get_visible_child_name() != "dial" or self.number.has_focus():
            return False
        char = chr(Gdk.keyval_to_unicode(keyval) or 0)
        if char in "0123456789*#+":
            self._type(char)
            return True
        if keyval == Gdk.KEY_BackSpace:
            self._erase()
            return True
        if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            self._dial()
            return True
        return False

    def _say(self, text):
        self.toast.add_toast(Adw.Toast(title=text, timeout=3))


class App(Adw.Application):
    def __init__(self, key, phone):
        super().__init__(application_id="com.notifybridge.Call", flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.key = key
        self.phone = phone
        self.win = None

    def do_activate(self):
        theme.apply_saved_scheme()  # light by default, like the suite
        theme.install()
        install_css()
        if self.win is None:
            self.win = CallWindow(self, self.key, self.phone)
        self.win.present()


def main():
    parser = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    parser.add_argument("--call", dest="key")
    parser.add_argument("--phone")
    args = parser.parse_args()
    App(args.key, args.phone).run([__file__])


if __name__ == "__main__":
    main()
