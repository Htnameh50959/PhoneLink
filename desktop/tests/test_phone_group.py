from types import SimpleNamespace

import pytest

from phone_group import CON_NAME, PhoneGroup


class FakeNmcli:
    """Answers the nmcli calls PhoneGroup makes; records them."""

    def __init__(self, up_ok=True, address="192.168.49.23/24"):
        self.calls = []
        self.up_ok = up_ok
        self.address = address

    def __call__(self, *args, timeout=20):
        self.calls.append(args)
        out, code = "", 0
        if args[-1] == "device" and "DEVICE,TYPE,STATE" in args:
            out = "wlp0s20f3:wifi:connected\np2p-dev-wlp0s20f3:wifi-p2p:disconnected\nlo:loopback:connected\n"
        elif "--active" in args:
            out = "4ec0-uuid:Home Wi\\:Fi:wlp0s20f3\nc0d6:lo:lo\n"
        elif "up" in args and "id" in args:
            code = 0 if self.up_ok else 4
        elif args[:2] == ("-g", "IP4.ADDRESS"):
            out = self.address + "\n"
        return SimpleNamespace(returncode=code, stdout=out,
                               stderr="" if code == 0 else "Error: Connection activation failed: timeout\n")


def test_join_uses_an_unsaved_connection_and_returns_our_address():
    nm = FakeNmcli()
    group = PhoneGroup(lambda _m: None, run=nm)
    assert group.join("DIRECT-ab-PhoneLink", "secretpass123") == "192.168.49.23"
    add = next(c for c in nm.calls if c[:2] == ("connection", "add"))
    assert ("save", "no") == add[2:4]
    assert "DIRECT-ab-PhoneLink" in add and CON_NAME in add
    assert add[add.index("ipv4.never-default") + 1] == "yes"
    assert group.joined and group.previous == ("4ec0-uuid", "Home Wi:Fi")


def test_leave_goes_back_to_the_previous_network():
    nm = FakeNmcli()
    group = PhoneGroup(lambda _m: None, run=nm)
    group.join("DIRECT-ab-PhoneLink", "secretpass123")
    nm.calls.clear()
    group.leave()
    assert ("connection", "delete", "id", CON_NAME) in nm.calls
    assert nm.calls[-1][-3:] == ("up", "uuid", "4ec0-uuid")
    assert not group.joined


def test_failed_join_cleans_up_and_rejoins():
    nm = FakeNmcli(up_ok=False)
    group = PhoneGroup(lambda _m: None, run=nm)
    with pytest.raises(RuntimeError, match="activation failed"):
        group.join("DIRECT-ab-PhoneLink", "secretpass123")
    assert not group.joined
    assert not any(c[-3:] == ("up", "uuid", "4ec0-uuid") for c in nm.calls)  # not yet: maybe another band
    group.leave()
    assert nm.calls[-1][-3:] == ("up", "uuid", "4ec0-uuid")


def test_wifi_off():
    group = PhoneGroup(lambda _m: None,
                       run=lambda *a, **k: SimpleNamespace(returncode=0, stdout="lo:loopback:connected\n",
                                                           stderr=""))
    with pytest.raises(RuntimeError, match="Wi-Fi is off"):
        group.join("DIRECT-ab", "secretpass123")
