"""Battery alerts, and what "Fix connection" on the phone concludes."""
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

import fastlink
from battery_rule import BatteryRule

SRC = Path(__file__).parents[2] / "android/app/src/main/java/com/notifybridge"
READINGS = [(30, False), (20, False), (18, False), (22, False), (19, False), (19, True), (100, True), (99, True),
            (100, True), (100, False), (26, False), (20, False)]
SAID = "-,low,-,-,-,-,full,-,-,-,-,low"


def test_once_when_low_and_once_when_full():
    rule = BatteryRule()
    assert ",".join(rule.next(*r) or "-" for r in READINGS) == SAID
    assert BatteryRule().next(None, False) is None and BatteryRule().next(255, False) is None


def bridge(monkeypatch, settings):
    b = fastlink.Bridge.__new__(fastlink.Bridge)
    b.phone_batteries, b.own_battery, b.notes = {}, BatteryRule(), []
    b._notify = lambda *a: b.notes.append(a)
    monkeypatch.setattr(fastlink, "load_settings", lambda: settings)
    return b


def test_the_phones_battery_is_told_here_unless_turned_off(monkeypatch):
    b = bridge(monkeypatch, {})
    b._phone_battery({"battery": 15, "charging": False}, "p1", "Pixel")
    b._phone_battery({"battery": 14, "charging": False}, "p1", "Pixel")
    b._phone_battery({"disabled": True}, "p1", "Pixel")
    assert b.notes == [("Pixel: battery low", "15% left. Charge the phone.")]
    b = bridge(monkeypatch, {"battery_alerts": False})
    b._phone_battery({"battery": 15}, "p1", "Pixel")
    assert not b.notes


def test_this_computers_battery_waits_for_a_phone(monkeypatch):
    import threading
    b, sent = bridge(monkeypatch, {}), []
    b.lock, b.phone_devices = threading.RLock(), {}
    b._tell_battery({"percent": 10, "charging": False})
    b.phone_devices = {"p1": {"link": SimpleNamespace(send=sent.append)}}
    b._tell_battery(None)
    b._tell_battery({"percent": 10, "charging": False})
    b._tell_battery({"percent": 9, "charging": False})
    assert sent == [{"type": "pc_battery", "event": "low", "percent": 10}]


@pytest.mark.skipif(not shutil.which("javac"), reason="needs a JDK")
def test_the_phones_rules(tmp_path):
    main = tmp_path / "Ask.java"
    readings = ",".join(f"{{{p},{int(c)}}}" for p, c in READINGS)
    main.write_text('''package com.notifybridge; class Ask { public static void main(String[] a) {
        BatteryRule r = new BatteryRule(); StringBuilder s = new StringBuilder();
        for (int[] x : new int[][]{%s}) { String n = r.next(x[0], x[1] == 1); s.append(s.length() == 0 ? "" : ",").append(n == null ? "-" : n); }
        System.out.println(s);
        String no = "read failed, socket might closed or timeout, read ret: -1";
        System.out.println(ConnectionCheck.before(false, false, false, false) + " " + ConnectionCheck.before(true, false, true, true) + " "
            + ConnectionCheck.before(true, true, false, true) + " " + ConnectionCheck.before(true, true, true, false) + " " + ConnectionCheck.before(true, true, true, true));
        System.out.println(ConnectionCheck.after("wrong session key (scan again)", true, true) + " " + ConnectionCheck.after(no, false, true) + " "
            + ConnectionCheck.after(no, true, false) + " " + ConnectionCheck.after(no, true, true) + " " + ConnectionCheck.after(null, false, false));
        for (ConnectionCheck.Verdict v : ConnectionCheck.Verdict.values())
            if (ConnectionCheck.title(v).isEmpty() || ConnectionCheck.text(v, "PC").isEmpty() || ConnectionCheck.button(v).isEmpty()) System.out.println("empty " + v);
    } }''' % readings, encoding="utf-8")
    subprocess.run(["javac", "-encoding", "UTF-8", "-d", tmp_path, SRC / "BatteryRule.java", SRC / "ConnectionCheck.java", main], check=True)
    out = subprocess.run(["java", "-cp", tmp_path, "com.notifybridge.Ask"], check=True, capture_output=True, text=True).stdout
    assert out.splitlines() == [SAID, "NO_COMPUTER NO_PERMISSION BLUETOOTH_OFF NOT_PAIRED null",
                                "WRONG_KEY AWAY NOT_RUNNING OLD_PAIRING AWAY"]
