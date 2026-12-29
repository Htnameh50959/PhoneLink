"""Touchpad gestures from the phone, handed to the Laptop Gestures extension."""
from gi.repository import GLib

import remote as remote_module
from remote import KEYSYMS, remote_policy


class Bus:
    def __init__(self, reply=None):
        self.calls, self.reply = [], reply

    def call(self, dest, path, iface, method, args, _type, _flags, _timeout, _cancel, done):
        self.calls.append((method, args.unpack()))
        if done:
            done(self, None)

    def call_finish(self, _result):
        if self.reply is None:
            raise GLib.Error("No such object path")
        return GLib.Variant("(s)", (self.reply,))

    def call_sync(self, *_args):
        raise GLib.Error("No such object path")


class Session:
    closed = False

    def __init__(self):
        self.sent = []

    def input(self, method, args):
        self.sent.append((method, args.unpack()))


def make(policy=None, reply="overview"):
    r = remote_module.Remote.__new__(remote_module.Remote)
    r.logged = []
    r.log = r.logged.append
    r.policy = lambda: remote_policy({"remote": policy or {}})
    r.screen_off, r.input_error_at = False, 0.0
    r.bus, r.s, r.opened = Bus(reply), Session(), []
    r.can_control = lambda: True
    r._session = lambda: r.opened.append(1) or r.s
    return r


def test_gesture_goes_to_the_extension_without_a_control_session():
    r = make()
    r.on_input({"e": "gesture", "id": "S01"})
    r.on_input({"e": "gesture", "id": "A08", "detail": "in"})
    r.on_input({"e": "window", "a": "move", "dx": 3, "dy": -2.5})
    assert r.bus.calls == [("Gesture", ("S01", "")), ("Gesture", ("A08", "in")), ("DragWindow", ("move", 3.0, -2.5))]
    assert not r.opened


def test_pointer_switch_covers_gestures():
    r = make({"pointer": False})
    for e in ("gesture", "window", "zoom"):
        r.on_input({"e": e, "id": "S01", "a": "begin", "steps": 1})
    assert not r.bus.calls and not r.opened


def test_without_the_extension():
    r = make(reply=None)
    r.on_input({"e": "gesture", "id": "S01"})
    r.on_input({"e": "gesture", "id": "S01"})
    assert len(r.logged) == 1               # said once, not for every step
    assert r._active_gestures() == []


def test_display_sleep_can_be_woken_by_the_next_touch(monkeypatch):
    class Now:
        def __init__(self, _seconds, fn):
            self.fn = fn

        def start(self):
            self.fn()

    monkeypatch.setattr(remote_module.threading, "Timer", Now)
    r = make(reply="display-sleep")
    r.on_input({"e": "gesture", "id": "T08"})
    assert r.screen_off


def test_zoom_is_ctrl_and_the_wheel():
    r = make()
    r.on_input({"e": "zoom", "steps": 2})
    ctrl = KEYSYMS["Control"]
    wheel = ("NotifyPointerAxisDiscrete", (0, -1))
    assert r.s.sent == [("NotifyKeyboardKeysym", (ctrl, True)), wheel, wheel, ("NotifyKeyboardKeysym", (ctrl, False))]
