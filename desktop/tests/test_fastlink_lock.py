import threading
from types import SimpleNamespace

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
    monkeypatch.setattr(
        fastlink.subprocess,
        "run",
        lambda command, **_kwargs: calls.append(command) or SimpleNamespace(returncode=0, stderr=""),
    )

    bridge._lock_after_disconnect(12)

    assert calls == [["loginctl", "lock-session"]]


def test_reconnection_cancels_pending_lock(monkeypatch):
    calls = []
    bridge = fastlink.Bridge.__new__(fastlink.Bridge)
    bridge.lock = threading.RLock()
    bridge.bt = object()
    bridge.connection_epoch = 13
    bridge.log = lambda message: None
    monkeypatch.setattr(fastlink.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(fastlink.subprocess, "run", lambda *args, **kwargs: calls.append(args))

    bridge._lock_after_disconnect(12)

    assert calls == []
