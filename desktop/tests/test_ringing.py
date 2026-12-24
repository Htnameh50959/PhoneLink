import threading

from gi.repository import GLib

import ringing


class Bus:
    def __init__(self):
        self.shown, self.closed = [], []

    def signal_subscribe(self, *_a):
        pass

    def call_sync(self, _n, _p, _i, method, args, *_rest):
        if method == "CloseNotification":
            self.closed.append(args.unpack()[0])
            return None
        self.shown.append(args.unpack())
        return GLib.Variant("(u)", (40 + len(self.shown),))


def make(monkeypatch, stop=None):
    bus = Bus()
    monkeypatch.setattr(ringing.Gio, "bus_get_sync", lambda *_a: bus)
    stopped = []
    r = ringing.Ringing(lambda _m: None, stop or stopped.append)
    return r, bus, stopped


def press(r, nid, action):
    r._on_action(None, None, None, None, None, GLib.Variant("(us)", (nid, action)))


def test_popup_stops_that_phone(monkeypatch):
    r, bus, stopped = make(monkeypatch)
    r.started("p1", "vivo")
    assert bus.shown[0][3] == "vivo is ringing" and ringing.STOP in bus.shown[0][5]
    press(r, 99, ringing.STOP)
    assert stopped == []            # some other notification
    press(r, 41, ringing.STOP)
    assert stopped == ["p1"]


def test_stopped_on_the_phone_closes_the_popup(monkeypatch):
    r, bus, _ = make(monkeypatch)
    r.started("p1", "vivo")
    assert r.active("p1")
    r.ended("p1")
    r.ended("p1")
    assert bus.closed == [41] and not r.active("p1")


def test_closes_by_itself_and_says_when_it_cannot_stop(monkeypatch):
    monkeypatch.setattr(ringing, "RING_S", -0.9)
    r, bus, _ = make(monkeypatch)
    r.started("p1", "vivo")
    for timer in [t for t in threading.enumerate() if isinstance(t, threading.Timer)]:
        timer.join(2)
    assert bus.closed == [41]

    def refuse(_phone):
        raise RuntimeError("Phone is not connected")
    monkeypatch.setattr(ringing, "RING_S", 20)
    r, bus, _ = make(monkeypatch, refuse)
    r.started("p1", "vivo")
    press(r, 41, ringing.STOP)
    assert "Phone is not connected" in bus.shown[-1][4] and not r.active("p1")
    r.ended("p1")
