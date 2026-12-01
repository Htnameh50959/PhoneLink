"""Calls: dial a number through the phone, and the call in progress, inside the suite.

The dialpad sends "call_dial" to the receiver; the phone places the call. On
the right, the call in progress (while there is one: the same buttons as the
call pop-up, call_window.py) and the phone's recent calls, which the receiver
fetches over Bluetooth ("call_log") when this page opens and after each call.
"""

import datetime
import time

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Gdk, Gtk  # noqa: E402

import hub  # noqa: E402
import theme  # noqa: E402
from call_window import KEYPAD, QUICK_REPLIES, initials, install_css, round_action  # noqa: E402
from workspaces import Page, list_row  # noqa: E402

KINDS = {   # call log "kind" → (label, icon, tone)
    "incoming": ("Incoming", "call-incoming-symbolic", "good"),
    "outgoing": ("Outgoing", "call-outgoing-symbolic", "accent"),
    "missed": ("Missed", "call-missed-symbolic", "error"),
    "declined": ("Declined", "call-stop-symbolic", "warn"),
    "blocked": ("Blocked", "call-stop-symbolic", "warn"),
    "voicemail": ("Voicemail", "call-incoming-symbolic", "accent"),
}


def when_text(ms):
    """'14:05' today, 'Yesterday 14:05', or '28 Nov 14:05'."""
    try:
        at = datetime.datetime.fromtimestamp(int(ms) / 1000)
    except (TypeError, ValueError, OverflowError, OSError):
        return ""
    today = datetime.date.today()
    clock = at.strftime("%H:%M")
    if at.date() == today:
        return clock
    if at.date() == today - datetime.timedelta(days=1):
        return f"Yesterday {clock}"
    return f"{at.day} {at.strftime('%b')} {clock}"


def length_text(seconds):
    try:
        seconds = int(seconds)
    except (TypeError, ValueError):
        return ""
    if seconds <= 0:
        return ""
    if seconds < 60:
        return f"{seconds} s"
    return f"{seconds // 60} min {seconds % 60:02d} s" if seconds < 3600 else f"{seconds // 3600} h {seconds % 3600 // 60} min"


class CallsPage(Page):
    module_id = "calls"

    def __init__(self, window):
        super().__init__(window, "Calls", "Call a number from here; your phone places the call.")
        install_css()
        self.call = None
        self.started = None
        self._sent = None
        self._log_at = None

        row = Gtk.Box(spacing=18, vexpand=True)
        row.append(self._build_dialpad())
        right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18, hexpand=True)
        right.append(self._build_current())
        right.append(self._build_recent())
        row.append(right)
        self.body.append(row)

        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._on_key)
        self.add_controller(keys)
        self.refresh()

    # ---------------------------------------------------------------- views --
    def _build_dialpad(self):
        panel = theme.panel(width=380)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14, margin_top=18, margin_bottom=18,
                      margin_start=22, margin_end=22)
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
        actions = Gtk.Box(spacing=40, halign=Gtk.Align.CENTER, margin_top=4)
        actions.append(Gtk.Box(width_request=48))
        call, _ = round_action("call-start-symbolic", "Call", "pl-answer", lambda _b: self._dial())
        actions.append(call)
        erase = theme.button(icon_name="edit-clear-symbolic", css="flat circular", tooltip="Delete",
                             on_click=lambda _b: self._erase())
        erase.set_size_request(48, 48)
        actions.append(erase)
        box.append(actions)
        panel.append(box)
        return panel

    def _build_current(self):
        panel = theme.panel(hexpand=True)
        self.current_panel = panel
        panel.set_visible(False)   # only while a call rings or is on
        panel.append(theme.panel_header("Current call"))
        self.views = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE)

        live = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_top=18, margin_bottom=18,
                       margin_start=22, margin_end=22, valign=Gtk.Align.CENTER)
        self.avatar = Gtk.Label(label="?", css_classes=["pl-call-avatar"], halign=Gtk.Align.CENTER)
        self.name_label = Gtk.Label(css_classes=["pl-call-name"], wrap=True, margin_top=8)
        self.detail_label = Gtk.Label(css_classes=["dim-label"], wrap=True)
        self.state_label = Gtk.Label(css_classes=["pl-call-state"])
        for widget in (self.avatar, self.name_label, self.detail_label, self.state_label):
            live.append(widget)

        self.ring_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14, margin_top=18)
        buttons = Gtk.Box(spacing=72, halign=Gtk.Align.CENTER)
        decline, _ = round_action("call-stop-symbolic", "Decline", "pl-decline", lambda _b: self._act("decline"))
        answer, self.answer_button = round_action("call-start-symbolic", "Answer", "pl-answer",
                                                  lambda _b: self._act("answer"))
        buttons.append(decline)
        buttons.append(answer)
        self.ring_box.append(buttons)
        self.silence_button = theme.button("Silence", "audio-volume-muted-symbolic", css="pl-soft",
                                           on_click=lambda _b: self._act("silence"))
        self.silence_button.set_halign(Gtk.Align.CENTER)
        self.ring_box.append(self.silence_button)
        self.replies = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, max_children_per_line=2,
                                   column_spacing=8, row_spacing=8, halign=Gtk.Align.CENTER)
        for text in QUICK_REPLIES:
            self.replies.append(theme.button(text, css="pl-soft", on_click=lambda _b, t=text: self._act("reply", t)))
        self.replies_label = Gtk.Label(label="Decline and text:", css_classes=["caption", "dim-label"],
                                       margin_top=6)
        self.ring_box.append(self.replies_label)
        self.ring_box.append(self.replies)
        live.append(self.ring_box)

        self.active_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_top=18,
                                  halign=Gtk.Align.CENTER)
        hangup, _ = round_action("call-stop-symbolic", "Hang up", "pl-decline", lambda _b: self._act("hangup"))
        self.active_box.append(hangup)
        self.active_box.append(Gtk.Label(label="Talk on the phone: its audio stays on the phone.",
                                         css_classes=["caption", "dim-label"], margin_top=8))
        live.append(self.active_box)
        self.views.add_named(live, "live")
        panel.append(self.views)
        return panel

    def _build_recent(self):
        panel = theme.panel(hexpand=True, vexpand=True)
        refresh = theme.button(icon_name="view-refresh-symbolic", css="flat", tooltip="Fetch from the phone",
                               on_click=lambda _b: self._refresh_log(ask=True))
        panel.append(theme.panel_header("Recent calls", refresh))
        self.log_status = theme.label("Asking your phone…", "pl-dim")
        self.log_status.set_margin_start(18)
        self.log_status.set_margin_bottom(6)
        panel.append(self.log_status)
        self.log_list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, margin_start=10,
                                margin_end=10, margin_bottom=10)
        panel.append(theme.scroll(self.log_list))
        return panel

    # ---------------------------------------------------------- following --
    def refresh(self):
        reply = hub.control({"cmd": "calls"}, timeout=1.0)
        calls = reply.get("calls") or [] if reply.get("ok") else []
        call = next((c for c in calls if c.get("state") == "ringing"), None) or (calls[0] if calls else None)
        self._show(call)

    def on_tick(self, _data):
        self.refresh()
        self._refresh_log()

    def on_show(self):
        self.refresh()
        self._refresh_log(ask=True)
        self.number.grab_focus()

    # ------------------------------------------------------------ call log --
    def _refresh_log(self, ask=False):
        reply = hub.control({"cmd": "call_log", "refresh": ask}, timeout=1.5)
        if not reply.get("ok"):
            self.log_status.set_label(reply.get("error") or "PhoneLink isn't running")
            return
        if ask and not reply.get("at"):
            self.log_status.set_label("Asking your phone…")
        if reply.get("at") == self._log_at:
            return   # nothing new
        self._log_at = reply.get("at")
        while (child := self.log_list.get_first_child()) is not None:
            self.log_list.remove(child)
        entries = reply.get("calls") or []
        if reply.get("error"):
            self.log_status.set_label(reply["error"])
        elif not entries:
            self.log_status.set_label("No calls on the phone yet")
        else:
            fetched = datetime.datetime.fromtimestamp(reply["at"]).strftime("%H:%M")
            self.log_status.set_label(f"{len(entries)} calls · from your phone at {fetched}")
        for entry in entries:
            self.log_list.append(self._log_row(entry))

    def _log_row(self, entry):
        label, icon, tone = KINDS.get(entry.get("kind"), ("Call", "call-start-symbolic", "accent"))
        number = str(entry.get("number") or "")
        name = str(entry.get("name") or "") or number or "Unknown"
        details = [label, when_text(entry.get("at"))]
        if entry.get("name") and number:
            details.insert(0, number)
        if entry.get("kind") in ("incoming", "outgoing"):
            details.append(length_text(entry.get("seconds")))
        back = None
        if number:
            back = theme.button(icon_name="call-start-symbolic", css="flat circular", tooltip=f"Call {name}",
                                on_click=lambda _b, n=number: self._dial(n))
        row = list_row(name, " · ".join(d for d in details if d), icon, tone, back)
        if entry.get("kind") == "missed":
            row.get_first_child().get_next_sibling().get_first_child().add_css_class("error")
        return row

    def _show(self, call):
        self.call = call
        self.current_panel.set_visible(bool(call))
        if not call:
            self.started = None
            return
        self.views.set_visible_child_name("live")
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
            self.silence_button.set_visible(bool(call.get("can_silence")) and not call.get("silenced"))
            self.replies.set_visible(bool(call.get("can_reply")))
            self.replies_label.set_visible(bool(call.get("can_reply")))
        else:
            self.started = self.started or time.monotonic()
            seconds = int(time.monotonic() - self.started)
            self.state_label.set_label(f"On a call · {seconds // 60:02d}:{seconds % 60:02d}")

    # -------------------------------------------------------------- actions --
    def _act(self, action, text=""):
        call = self.call
        if not call:
            return
        once = (call.get("key"), call.get("state"))
        if action in ("answer", "decline", "hangup", "reply") and self._sent == once:
            return  # a double-click mustn't send it twice
        reply = hub.control({"cmd": "call_action", "phone": call.get("phone"), "key": call.get("key"),
                             "action": action, "text": text})
        if not reply.get("ok"):
            self.toast(reply.get("error") or "That didn't work")
            return
        if action in ("answer", "decline", "hangup", "reply"):
            self._sent = once
        if action == "reply":
            self.toast("Declined; sending your message")
        self.refresh()

    def _type(self, digit):
        self.number.set_text(self.number.get_text() + digit)
        self.number.set_position(-1)

    def _erase(self):
        self.number.set_text(self.number.get_text()[:-1])
        self.number.set_position(-1)

    def _dial(self, number=None):
        reply = hub.control({"cmd": "call_dial", "number": number or self.number.get_text()})
        if not reply.get("ok"):
            self.toast(reply.get("error") or "That didn't work")
            return
        self.toast(f"Calling {reply.get('number')} on your phone…")

    def _on_key(self, _controller, keyval, _code, _state):
        if self.number.has_focus():
            return False
        char = chr(Gdk.keyval_to_unicode(keyval) or 0)
        if char and char in "0123456789*#+":
            self._type(char)
            return True
        if keyval == Gdk.KEY_BackSpace:
            self._erase()
            return True
        if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            self._dial()
            return True
        return False
