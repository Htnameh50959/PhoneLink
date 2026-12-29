"""Two systems on one computer: the phone's spare keys, and Windows' Bluetooth keys in Linux."""
import shutil
import struct
import subprocess
from pathlib import Path

import pytest

import dualboot_bluetooth as dual

SOURCE = Path(__file__).parents[2] / "android/app/src/main/java/com/notifybridge/SpareKeys.java"
PC, PHONE, MOUSE = "11:22:33:44:55:66", "AA:BB:CC:DD:EE:FF", "77:88:99:AA:BB:CC"
OLD, NEW = "0F" * 16, "00112233445566778899AABBCCDDEEFF"
INFO = f"[General]\nName=Pixel\nTrusted=true\n\n[LinkKey]\nKey={OLD}\nType=8\nPINLength=0\n\n[DeviceID]\nKey=keep\n"


@pytest.mark.skipif(not shutil.which("javac"), reason="needs a JDK")
def test_phone_keeps_a_key_for_each_system(tmp_path):
    cases = {
        'SpareKeys.keep("lin", "win", "")': "win",
        'SpareKeys.keep("win", "lin", "win")': "lin",       # back in Windows: they change places
        'SpareKeys.keep("a", null, "")': "",
        'SpareKeys.keep("a", "a", "b")': "b",
        'SpareKeys.keep("f", "e", "d,c,b,a")': "e,d,c,b",
        'SpareKeys.next("win", java.util.Set.of("lin"))': "win",
        'SpareKeys.next("win", java.util.Set.of("lin", "win"))': "null",    # both refused: stop
        'SpareKeys.next("", java.util.Set.of())': "null",
    }
    main = tmp_path / "Ask.java"
    main.write_text("package com.notifybridge; class Ask { public static void main(String[] a) { "
                    + "".join(f"System.out.println({c});" for c in cases) + " } }")
    subprocess.run(["javac", "-d", tmp_path, SOURCE, main], check=True)
    out = subprocess.run(["java", "-cp", tmp_path, "com.notifybridge.Ask"], check=True, capture_output=True, text=True)
    assert out.stdout.split("\n")[:-1] == list(cases.values())


def test_only_the_link_key_changes():
    assert dual.with_key(INFO, NEW) == INFO.replace(OLD, NEW)
    assert dual.with_key("[General]\nName=Mouse\n\n[DeviceID]\nKey=1\n", NEW) is None


def test_plan_and_backup(tmp_path):
    info = tmp_path / "bluez" / PC / PHONE / "info"
    info.parent.mkdir(parents=True)
    info.write_text(INFO)
    keys = {PC: {PHONE: NEW, MOUSE: NEW}, "00:00:00:00:00:01": {PHONE: OLD}}
    changes, said = dual.plan(keys, tmp_path / "bluez")
    assert list(changes) == [info] and len(said) == 2
    kept = dual.write(changes, tmp_path / "backup")
    assert info.read_text() == INFO.replace(OLD, NEW) and info.stat().st_mode & 0o777 == 0o600
    assert (kept / PC / PHONE / "info").read_text() == INFO
    assert dual.plan(keys, tmp_path / "bluez")[0] == {}


def test_by_itself_only_new_windows_keys(tmp_path):
    seen, first, second = tmp_path / "x" / "seen.json", {PC: {PHONE: OLD}}, {PC: {PHONE: NEW}}
    assert dual.news(first, dual.load_seen(seen)) == first
    assert dual.news(first, {}, working={PHONE}) == {PC: {}}     # it works in Linux now: leave it
    dual.save_seen(first, seen)
    assert dual.news(first, dual.load_seen(seen)) == {PC: {}}    # paired in Linux since: not undone
    assert dual.news(second, dual.load_seen(seen)) == second     # paired in Windows anew
    assert OLD not in seen.read_text() and seen.stat().st_mode & 0o777 == 0o600


def test_notices_windows(monkeypatch):
    import hub
    said = {}
    monkeypatch.setattr(hub.subprocess, "run", lambda c, **_: subprocess.CompletedProcess(c, 0, said.get(c[0], ""), ""))
    assert not hub.has_windows()
    said["efibootmgr"] = "Boot0000* Windows Boot Manager\n"
    assert hub.has_windows()
    said.clear()
    said["lsblk"] = hub.MICROSOFT_RESERVED + "\n"
    assert hub.has_windows()


def test_reads_a_windows_registry(tmp_path):
    hivex = pytest.importorskip("hivex")
    path = tmp_path / "Windows" / "System32" / "config" / "SYSTEM"
    path.parent.mkdir(parents=True)
    path.write_bytes(empty_hive())
    h = hivex.Hivex(str(path), write=True)

    def add(node, *names):
        for name in names:
            node = h.node_get_child(node, name) or h.node_add_child(node, name)
        return node

    h.node_set_value(add(h.root(), "Select"), {"key": "Current", "t": 4, "value": struct.pack("<I", 2)})
    tail = ("Services", "BTHPORT", "Parameters", "Keys", "112233445566")
    for number, key in ((1, OLD), (2, NEW)):
        h.node_set_values(add(h.root(), f"ControlSet00{number}", *tail), [
            {"key": "aabbccddeeff", "t": 3, "value": bytes.fromhex(key)},
            {"key": "CentralIRK", "t": 3, "value": bytes(16)}])
    h.commit(None)
    assert dual.windows_keys(dual.find_hive(tmp_path)) == {PC: {PHONE: NEW}}


def empty_hive():
    """A registry file with nothing but its root."""
    none = 0xFFFFFFFF
    name = b"root"
    SK = 32 + 88        # the security record, right after the root's
    nk = struct.pack("<2sHQIIIIIIIIIIIIIIIHH", b"nk", 0x2C, 0, 0, none, 0, 0, none, none, 0, none, SK, none,
                     0, 0, 0, 0, 0, len(name), 0) + name
    cell = struct.pack("<i", -((len(nk) + 4 + 7) // 8 * 8)) + nk
    cell = cell.ljust(88, b"\0")
    sk = struct.pack("<2sHIIII", b"sk", 0, SK, SK, 1, 20) + bytes(20)
    cell += struct.pack("<i", -48) + sk.ljust(44, b"\0")
    free = 4096 - 32 - len(cell)
    block = struct.pack("<4sII8sQI", b"hbin", 0, 4096, bytes(8), 0, 0) + cell + struct.pack("<i", free) + bytes(free - 4)
    head = struct.pack("<4sIIQIIIIIII", b"regf", 1, 1, 0, 1, 3, 0, 1, 32, 4096, 1).ljust(508, b"\0")
    total = 0
    for (word,) in struct.iter_unpack("<I", head):
        total ^= word
    return (head + struct.pack("<I", total)).ljust(4096, b"\0") + block
