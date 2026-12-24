"""The phone's hotspot, switched from the computer."""
import threading

import pytest

import fastlink


class FakeJoiner:
    def __init__(self):
        self.calls = []

    def expect(self, phone, _name):
        self.calls.append(("expect", phone))

    def expect_off(self, phone, _name):
        self.calls.append(("expect off", phone))

    def cancel(self):
        self.calls.append(("cancel",))

    def is_on(self, phone):
        self.calls.append(("on", phone))


def bridge(capabilities=("hotspot",), sent_ok=True):
    b = next(c for c in vars(fastlink).values() if isinstance(c, type) and hasattr(c, "set_hotspot"))
    b = b.__new__(b)
    b.lock = threading.Lock()
    b.phone_status, b.sent, b.notes, b.hotspot = {}, [], [], FakeJoiner()
    b.hotspot_failed, b.phone_devices = {}, {"p1": {}}
    b.log = lambda _m: None
    b._device = lambda phone=None: {"id": "p1", "hello": {"capabilities": list(capabilities)}}
    b._bt_send = lambda message, phone=None: b.sent.append((message, phone)) or sent_ok
    b._notify = lambda title, body: b.notes.append(body)
    return b


def test_asks_the_phone():
    b = bridge()
    assert b.set_hotspot(True) is True
    assert b.sent == [({"type": "hotspot", "on": True}, "p1")]


def test_without_a_direction_it_toggles():
    b = bridge()
    b.phone_status["p1"] = {"hotspot": True}
    assert b.set_hotspot() is False


def test_old_app_and_no_phone():
    with pytest.raises(RuntimeError, match="Update"):
        bridge(capabilities=()).set_hotspot(True)
    with pytest.raises(RuntimeError, match="not connected"):
        bridge(sent_ok=False).set_hotspot(True)


def test_result():
    b = bridge()
    b._hotspot_result({"ok": True, "on": True}, "p1")
    assert b.phone_status["p1"]["hotspot"] is True and not b.notes
    b._hotspot_result({"ok": False, "on": True, "error": "Unlock the phone, then try again"}, "p1")
    assert b.notes == ["Unlock the phone, then try again"]
    assert b.phone_status["p1"]["hotspot"] is True


def test_status_without_the_hotspot_keeps_the_last_one():
    b = bridge()
    b._hotspot_result({"ok": True, "on": True}, "p1")
    link = type("Link", (), {"phone_id": "p1"})()
    b.on_bt_message({"type": "phone_status", "battery": 50}, "phone", link)
    assert b.phone_status["p1"]["hotspot"] is True
    b.on_bt_message({"type": "phone_status", "battery": 50, "hotspot": False}, "phone", link)
    assert b.phone_status["p1"]["hotspot"] is False


def test_asking_for_the_hotspot_also_joins_it():
    b = bridge()
    b.set_hotspot(True)
    b._hotspot_result({"ok": False, "error": "Tap the notification"}, "p1")
    link = type("Link", (), {"phone_id": "p1"})()
    b.on_bt_message({"type": "phone_status", "hotspot": True}, "phone", link)   # tapped, and on after all
    assert b.hotspot.calls == [("expect", "p1"), ("on", "p1")]
    b.set_hotspot(False)
    assert b.hotspot.calls[-1] == ("expect off", "p1")


def test_a_request_that_was_not_sent_joins_nothing():
    b = bridge(sent_ok=False)
    with pytest.raises(RuntimeError):
        b.set_hotspot(True)
    assert b.hotspot.calls[-1] == ("cancel",)


def test_a_failure_is_remembered_so_the_button_stops_waiting():
    b = bridge()
    b._hotspot_result({"ok": False, "on": True, "error": "Tap the notification"}, "p1")
    assert b.hotspot_failed["p1"] > 0
    b._hotspot_seen("p1", False)            # tapped: this computer fell off the hotspot
    assert b.phone_status["p1"]["hotspot"] is False
    b._hotspot_seen("gone", True)
    assert "gone" not in b.phone_status
