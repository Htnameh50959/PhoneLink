from remote import command_allowed, input_allowed, remote_policy


def test_defaults_allow_everything_but_privacy():
    policy = remote_policy({})
    assert input_allowed(policy, "move") and input_allowed(policy, "text")
    assert command_allowed(policy, "power") and not policy["privacy"]


def test_switches_are_enforced():
    policy = remote_policy({"remote": {"keyboard": False, "power": False, "timeout_s": 5}})
    assert input_allowed(policy, "abs") and not input_allowed(policy, "key")
    assert not command_allowed(policy, "power") and command_allowed(policy, "media")
    assert command_allowed(policy, "status")            # status replies are never blocked
    assert policy["timeout_s"] == 30                     # clamped


def _remote(monkeypatch, policy):
    import remote as remote_module

    sent, powered = [], []
    r = remote_module.Remote.__new__(remote_module.Remote)
    r.log = lambda _m: None
    r.send = lambda message, _phone=None: sent.append(message) or True
    r.policy = lambda: remote_policy({"remote": policy})
    r.status = lambda: {"volume": 0.5}
    r._power = lambda action, value=None: powered.append(action)
    started = []
    class FakeThread:
        def __init__(self, target, args=(), **_kwargs):
            started.append((target, args))

        def start(self):
            pass

    monkeypatch.setattr(remote_module.threading, "Thread", FakeThread)
    return r, sent, powered, started


def test_confirmation_does_not_block_other_commands(monkeypatch):
    r, sent, powered, started = _remote(monkeypatch, {"confirm_power": True})
    r._command({"cmd": "power", "action": "suspend"}, "phone")
    assert started and not powered            # asked on its own thread, nothing done yet
    r._confirm_here = lambda _action: False   # nobody at the computer
    target, args = started[0]
    target(*args)
    assert not powered
    assert "waiting for a Yes" in sent[0]["notice"]
    assert "wasn't allowed" in sent[-1]["error"] and sent[-1]["volume"] == 0.5


def test_confirmed_power_runs(monkeypatch):
    r, sent, powered, started = _remote(monkeypatch, {"confirm_power": True})
    r._command({"cmd": "power", "action": "reboot"}, "phone")
    r._confirm_here = lambda _action: True
    target, args = started[0]
    target(*args)
    assert powered == ["reboot"]


def test_power_errors_reach_the_phone(monkeypatch):
    r, sent, powered, started = _remote(monkeypatch, {"confirm_power": False})

    def fail(action, value=None):
        raise OSError("Interactive authentication required.")

    r._power = fail
    r._command({"cmd": "power", "action": "poweroff"}, "phone")
    assert not started
    assert sent[-1]["error"] == "Shut down didn't work: Interactive authentication required."


def test_terminal_permission_defaults_on():
    assert remote_policy({})["terminal"] is True
    assert remote_policy({"remote": {"terminal": False}})["terminal"] is False


def test_older_phone_apps_are_told_that_unlocking_is_gone():
    from types import SimpleNamespace

    import pytest
    from remote import Remote
    with pytest.raises(RuntimeError, match="no longer unlocks"):
        Remote._power(SimpleNamespace(log=lambda _m: None), "unlock")


def _session_open(viewers=0):
    import threading
    import types

    import remote as remote_module
    r = remote_module.Remote.__new__(remote_module.Remote)
    r.lock, r.viewers, r.last_input = threading.Lock(), viewers, 1.0
    stopped = threading.Event()
    r.session = types.SimpleNamespace(stop=stopped.set, closed=False)
    return r, stopped


def test_leaving_on_the_phone_ends_the_session_at_once():
    r, stopped = _session_open()
    r._command({"cmd": "leave"}, "phone")
    assert stopped.wait(2) and r.session is None


def test_leaving_waits_for_the_picture_to_hang_up():
    r, stopped = _session_open(viewers=1)
    r.leave()
    assert not stopped.wait(0.6)
    r.viewers = 0
    assert stopped.wait(2)


def test_coming_straight_back_keeps_the_session():
    import time
    r, stopped = _session_open(viewers=1)
    r.leave()
    r.last_input = time.time() + 1
    r.viewers = 0
    assert not stopped.wait(0.8) and r.session is not None
