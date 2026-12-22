import threading
import fastlink


def test_phone_lock_setting_message_is_saved(monkeypatch):
    saved = []
    bridge = fastlink.Bridge.__new__(fastlink.Bridge)
    bridge.log = lambda message: None
    monkeypatch.setattr(fastlink, "set_lock_on_disconnect", saved.append)

    bridge.on_bt_message(
        {"type": "feature_setting", "name": "lock_on_disconnect", "enabled": True},
        "Test phone",
    )

    assert saved == [True]


def test_disconnect_locks_current_session(monkeypatch):
    calls = []
    bridge = fastlink.Bridge.__new__(fastlink.Bridge)
    bridge.lock = threading.RLock()
    bridge.bt = None
    bridge.connection_epoch = 12
    bridge.log = lambda message: None
    monkeypatch.setattr(fastlink.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(fastlink.screen_lock, "lock", lambda: calls.append("lock"))

    bridge._lock_after_disconnect(12)

    assert calls == ["lock"]


def test_reconnection_cancels_pending_lock(monkeypatch):
    calls = []
    bridge = fastlink.Bridge.__new__(fastlink.Bridge)
    bridge.lock = threading.RLock()
    bridge.bt = object()
    bridge.connection_epoch = 13
    bridge.log = lambda message: None
    monkeypatch.setattr(fastlink.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(fastlink.screen_lock, "lock", lambda: calls.append("lock"))

    bridge._lock_after_disconnect(12)

    assert calls == []


def _away_bridge(monkeypatch, link):
    calls = []
    bridge = fastlink.Bridge.__new__(fastlink.Bridge)
    bridge.lock = threading.RLock()
    bridge.bt = None
    bridge.connection_epoch = 3
    bridge.log = lambda message: None
    bridge.internet = type("Internet", (), {"in_use": lambda self: link is not None})()
    monkeypatch.setattr(fastlink.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(fastlink.screen_lock, "lock", lambda: calls.append("lock"))
    return bridge, calls


def test_no_walk_away_lock_while_used_over_the_internet(monkeypatch):
    bridge, calls = _away_bridge(monkeypatch, object())
    bridge._lock_after_disconnect(3)
    assert calls == []


def test_locks_once_the_internet_session_ends(monkeypatch):
    bridge, calls = _away_bridge(monkeypatch, None)
    monkeypatch.setattr(fastlink, "load_settings", lambda: {"lock_on_disconnect": True})
    monkeypatch.setattr(fastlink.threading, "Thread", lambda target, args, **_k: type(
        "Now", (), {"start": lambda self: target(*args)})())
    bridge._internet_left()
    assert calls == ["lock"]
    bridge.bt = object()      # nearby again: Bluetooth decides
    bridge._internet_left()
    assert calls == ["lock"]


def test_background_internet_link_is_not_being_nearby(monkeypatch):
    bridge, calls = _away_bridge(monkeypatch, None)
    bridge.bt = type("Link", (), {"internet": True})()
    bridge._lock_after_disconnect(3)
    assert calls == ["lock"]
