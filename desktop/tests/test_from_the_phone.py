"""Restart in Windows, waking from sleep, and this computer's sound on the phone."""
import array
import http.client
import http.server
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

import pytest

import pc_sound
import remote
import switch_system
import wake
from remote import remote_policy

ROOT = Path(__file__).parents[2]
DUAL = """BootCurrent: 0001
Timeout: 2 seconds
BootOrder: 0001,0003,0000
Boot0000  Windows Boot Manager\tHD(1,GPT,1)/File(\\EFI\\Microsoft\\Boot\\bootmgfw.efi)
Boot0001* debian\tHD(1,GPT,44fb)/File(\\EFI\\debian\\shimx64.efi)
Boot0003* Windows Boot Manager\tHD(1,GPT,44fb)/File(\\EFI\\Microsoft\\Boot\\bootmgfw.efi)57494e
"""


# ---------------------------------------------------------------- switch --

def test_windows_is_found_by_its_file_and_only_when_it_is_on():
    assert switch_system.windows_entry(DUAL) == "0003"
    assert switch_system.windows_entry(DUAL.replace("Windows Boot Manager", "Start Windows")) == "0003"
    assert switch_system.windows_entry(DUAL.replace("Boot0003*", "Boot0003 ")) is None
    assert switch_system.windows_entry("Boot0001* debian\tHD(1)/File(\\EFI\\debian\\shimx64.efi)\n") is None


def test_the_root_part_sets_only_windows(monkeypatch):
    calls = []
    monkeypatch.setattr(switch_system, "_efibootmgr", lambda *a: calls.append(a) or DUAL)
    assert switch_system.main(["--set"]) == 0 and calls[-1] == ("--bootnext", "0003")
    assert switch_system.main(["--cancel"]) == 0 and len(calls) == 3      # nothing chosen: nothing to take back
    monkeypatch.setattr(switch_system, "_efibootmgr", lambda *a: calls.append(a) or DUAL + "BootNext: 0003\n")
    assert switch_system.main(["--cancel"]) == 0 and calls[-1] == ("--delete-bootnext",)
    assert switch_system.main(["--set", "0001"]) == 2                     # takes no entry from anyone


def _power(monkeypatch, reboot_works):
    done = []
    r = remote.Remote.__new__(remote.Remote)
    r.log = lambda _m: None

    class System:
        def call_sync(self, *args):
            done.append(args[3])
            if not reboot_works:
                raise remote.GLib.Error("no")
    r.system = System()
    monkeypatch.setattr(switch_system, "choose", lambda cancel=False: done.append("cancel" if cancel else "choose"))
    return r, done


def test_it_restarts_only_after_windows_is_chosen(monkeypatch):
    r, done = _power(monkeypatch, True)
    r._power("switch_system")
    assert done == ["choose", "Reboot"]


def test_a_refused_restart_takes_the_choice_back(monkeypatch):
    r, done = _power(monkeypatch, False)
    with pytest.raises(remote.GLib.Error):
        r._power("switch_system")
    assert done == ["choose", "Reboot", "cancel"]


def test_the_rule_allows_exactly_the_two_units():
    rule = (ROOT / "packaging/60-phonelink-switch.rules").read_text()
    assert set(re.findall(r'"(phonelink-switch@\w+\.service)"', rule)) == {
        switch_system.UNIT.format("set"), switch_system.UNIT.format("cancel")}
    assert "--%i" in (ROOT / "packaging/phonelink-switch@.service").read_text()


# ------------------------------------------------------------------ wake --

def _card(root, name, mac, state=None, wifi=False):
    (root / name / "device/power").mkdir(parents=True)
    (root / name / "address").write_text(mac + "\n")
    if state is not None:
        (root / name / "device/power/wakeup").write_text(state + "\n")
    if wifi:
        (root / name / "wireless").mkdir()


def test_only_cards_that_can_wake_count(tmp_path):
    _card(tmp_path, "eth0", "AA:BB:CC:DD:EE:01", "enabled")
    _card(tmp_path, "wlan0", "aa:bb:cc:dd:ee:02", "disabled", wifi=True)
    _card(tmp_path, "docker0", "aa:bb:cc:dd:ee:03")
    _card(tmp_path, "usb0", "aa:bb:cc:dd:ee:04", "")
    assert wake.cards(tmp_path) == [{"mac": "aa:bb:cc:dd:ee:01", "wifi": False, "on": True},
                                    {"mac": "aa:bb:cc:dd:ee:02", "wifi": True, "on": False}]
    assert wake.cards(tmp_path / "none") == []


@pytest.mark.parametrize("value, kind, on", [
    ("0x1", "802-11-wireless", False), ("0x8", "802-11-wireless", True), ("0x8 (magic)", "802-11-wireless", True),
    ("0x40", "802-3-ethernet", True), ("0x40", "802-11-wireless", False), ("magic", "802-3-ethernet", True),
    ("default", "802-3-ethernet", False), ("", "802-3-ethernet", False)])
def test_what_networkmanager_says(value, kind, on):
    assert wake.is_magic(value, kind) == on


def test_only_what_differs_is_changed(monkeypatch):
    asked = []

    def nmcli(*args):
        asked.append(args)
        out = {"connection show --active": "802-11-wireless:u1:Home: 5G\nbridge:u2:docker0\n802-3-ethernet:u3:Desk\n",
               "u1": "0x1", "u3": "0x40"}
        text = next((v for k, v in out.items() if k in " ".join(args)), "")
        return subprocess.CompletedProcess(args, 0, text, "")
    monkeypatch.setattr(wake, "_nmcli", nmcli)
    assert wake.switch(True) == ["Home: 5G"]
    assert [a for a in asked if "modify" in a] == [("connection", "modify", "u1", "802-11-wireless.wake-on-wlan", "magic")]


@pytest.mark.skipif(not shutil.which("javac"), reason="needs a JDK")
def test_the_phone_sends_what_a_network_card_waits_for(tmp_path):
    source = ROOT / "android/app/src/main/java/com/notifybridge/WakePacket.java"
    main = tmp_path / "Ask.java"
    main.write_text("package com.notifybridge; class Ask { public static void main(String[] a) { "
                    'System.out.println(java.util.HexFormat.of().formatHex(WakePacket.of("aa:Bb:cc:00:0e:ff"))); '
                    'System.out.println(WakePacket.of("aa:bb:cc:dd:ee")); System.out.println(WakePacket.of(null)); } }')
    subprocess.run(["javac", "-d", tmp_path, source, main], check=True)
    out = subprocess.run(["java", "-cp", tmp_path, "com.notifybridge.Ask"], check=True, capture_output=True, text=True)
    assert out.stdout.split() == ["ff" * 6 + "aabbcc000eff" * 16, "null", "null"]


def test_turned_off_here_the_phone_gets_no_address(monkeypatch):
    monkeypatch.setattr(wake, "cards", lambda: [{"mac": "aa:bb:cc:dd:ee:01", "wifi": False, "on": True}])
    for on, macs in ((True, ["aa:bb:cc:dd:ee:01"]), (False, [])):
        monkeypatch.setattr(wake, "load_settings", lambda on=on: {"wake_from_phone": on})
        assert wake.for_phone() == macs


# ----------------------------------------------------------------- sound --

def test_who_may_listen():
    policy = remote_policy({})
    assert pc_sound.why_not({**policy, "privacy": True}, "192.168.1.5")[0] == 403
    assert pc_sound.why_not({**policy, "media": False}, "192.168.1.5")[0] == 403
    assert "same Wi-Fi" in pc_sound.why_not(policy, "127.0.0.1")[1]


@pytest.fixture
def silent_output():
    """An output of its own with a tone on it, leading nowhere: nobody hears the test."""
    if not (shutil.which("pactl") and shutil.which("gst-launch-1.0") and pc_sound.available()):
        pytest.skip("no sound system here")
    name = "phonelink_test_sound"
    module = subprocess.run(["pactl", "load-module", "module-null-sink", f"sink_name={name}"],
                            capture_output=True, text=True, timeout=5, check=False)
    if module.returncode:
        pytest.skip("no sound system here")
    tone = subprocess.Popen(["gst-launch-1.0", "-q", "audiotestsrc", "is-live=true", "volume=0.5", "freq=440", "!",
                             "audio/x-raw,rate=48000,channels=2", "!", "pulsesink", f"device={name}"])
    # Its own mute would silence the recording too, unlike a real output's, and is remembered.
    subprocess.run(["pactl", "set-sink-mute", name, "0"], timeout=5, check=False)
    time.sleep(1)
    yield name
    tone.kill()
    tone.wait()
    subprocess.run(["pactl", "unload-module", module.stdout.strip()], timeout=5, check=False)


def test_what_plays_here_reaches_the_phone(silent_output, monkeypatch):
    monkeypatch.setattr(pc_sound, "default_sink", lambda: silent_output)
    go = [True]

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            pc_sound.stream(self, lambda: go[0], lambda: None, lambda _m: None, "test")

        def log_message(self, *_args):
            pass
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
        connection.request("GET", "/")
        answer = connection.getresponse()
        assert answer.status == 200 and answer.headers["X-Sound-Rate"] == "48000"
        started = time.monotonic()
        data = answer.read(48000 * 4 * 2)
        assert 1.5 < time.monotonic() - started < 4        # as it plays, not faster and not late
        left = array.array("h", data[48000 * 4:])[::2]
        assert max(left) > 8000
        crossings = sum(1 for a, b in zip(left, left[1:]) if a < 0 <= b)
        assert 430 < crossings < 450                       # the 440 Hz tone, whole
    finally:
        go[0] = False
        server.shutdown()


def test_the_sound_goes_on_after_remote_control_is_closed(silent_output, monkeypatch):
    """The phone leaves the page (or its screen goes off) and goes on listening; Screen viewing isn't needed."""
    monkeypatch.setattr(pc_sound, "default_sink", lambda: silent_output)
    answers = []
    r = remote.Remote(log=lambda _m: None, send=lambda *a, **_k: answers.append(a) or True, touch=lambda: None, set_clipboard=lambda _t: None)
    policy = {**remote_policy({}), "screen": False}
    monkeypatch.setattr(r, "policy", lambda: policy)

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            r.serve_sound(self, {"token": self.path[1:]}, "192.168.1.5")

        def log_message(self, *_args):
            pass
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        r._command({"cmd": "screen", "token": "ab" * 32})
        connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
        connection.request("GET", "/" + "ab" * 32)
        answer = connection.getresponse()
        assert answer.status == 200
        r.leave()
        data = answer.read(48000 * 4 * 2)
        assert len(data) == 48000 * 4 * 2 and any(data[-4000:])
        assert not r.remote_status()["session_open"]
        policy["privacy"] = True        # and privacy mode ends it at once
        assert len(answer.read()) < 48000 * 4
    finally:
        policy["privacy"] = True
        server.shutdown()
