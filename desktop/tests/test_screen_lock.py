import threading

import screen_lock


class FakeBus:
    def __init__(self):
        self.calls = []

    def call_sync(self, dest, path, iface, method, params, reply, flags, timeout, cancel):
        self.calls.append(method)
        if method == "Inhibit":
            return FakeReply((41,))
        return None


class FakeReply:
    def __init__(self, value):
        self.value = value

    def unpack(self):
        return self.value


def test_stay_awake_takes_and_releases_one_inhibitor(monkeypatch):
    bus = FakeBus()
    monkeypatch.setattr(screen_lock, "_session_bus", lambda: bus)
    awake = screen_lock.StayAwake(log=lambda message: None)

    awake.update(lambda: True)
    awake.update(lambda: True)       # already held: no second inhibitor
    assert bus.calls == ["Inhibit"]
    assert awake.cookie == 41

    awake.update(lambda: False)
    assert bus.calls == ["Inhibit", "Uninhibit"]
    assert awake.cookie is None


def test_stay_awake_reads_wanted_state_under_its_lock(monkeypatch):
    bus = FakeBus()
    monkeypatch.setattr(screen_lock, "_session_bus", lambda: bus)
    awake = screen_lock.StayAwake(log=lambda message: None)
    seen = []

    def wanted():
        seen.append(awake.lock.locked())
        return False

    awake.update(wanted)
    assert seen == [True]
    assert isinstance(awake.lock, type(threading.Lock()))


def test_stay_awake_uses_logind_without_gnome(monkeypatch, tmp_path):
    class NoGnome:
        def call_sync(self, *_args):
            raise screen_lock.GLib.Error("no such service")
    held = open(tmp_path / "held", "wb")
    monkeypatch.setattr(screen_lock, "_session_bus", lambda: NoGnome())
    monkeypatch.setattr(screen_lock, "_logind_inhibit", lambda what, why: held)
    awake = screen_lock.StayAwake(log=lambda message: None)
    awake.update(lambda: True)
    assert awake.cookie is held and not held.closed
    awake.update(lambda: False)
    assert held.closed and awake.cookie is None
