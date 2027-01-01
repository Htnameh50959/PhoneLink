"""When the phone stays reachable and which notifications wait (Delivery.java), and a desktop app that hangs up early."""
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent))
SOURCE = HERE.parents[1] / "android/app/src/main/java/com/notifybridge/Delivery.java"
CASES = {
    "stayAlive(true, true, false, false)": True,
    "stayAlive(true, true, true, false)": False,
    "stayAlive(false, true, false, false)": False,
    "stayAlive(true, false, false, false)": False,
    "stayAlive(true, true, false, true)": False,
    # the computer calls, in use, alone for: never rest for a computer that wouldn't call
    "rest(true, false, 90000)": True,
    "rest(true, false, 60000)": False,
    "rest(true, true, 900000)": False,
    "rest(false, false, 900000)": False,
    # connecting ourselves, since our last attempt: our own attempt isn't the computer calling
    "called(true, 60000)": False,
    "called(false, 200)": False,
    "called(false, 3000)": True,
    "called(false, Long.MAX_VALUE)": True,
    # only in memory, waiting for a computer, connected, in use
    "leave(true, false, false, false)": True,
    "leave(false, false, false, false)": False,
    "leave(true, true, false, false)": False,
    "leave(true, false, true, false)": False,
    "leave(true, false, false, true)": False,
    # another linked computer calls: linked, "Disconnect" was tapped, connected, in use
    "switchTo(true, false, false, false)": True,
    "switchTo(false, false, false, false)": False,
    "switchTo(true, true, false, false)": False,
    "switchTo(true, false, true, false)": False,
    "switchTo(true, false, false, true)": False,
    # notification, test, internet, bluetooth
    "waitsForBluetooth(true, false, true, false)": True,
    "waitsForBluetooth(true, false, true, true)": False,
    "waitsForBluetooth(true, false, false, false)": False,
    "waitsForBluetooth(true, true, true, false)": False,
    "waitsForBluetooth(false, false, true, false)": False,
    # challenged, key accepted, greeted, waited
    "open(true, false, true, 9000)": False,
    "open(true, true, false, 0)": True,
    "open(false, false, true, 0)": True,
    "open(false, false, false, 100)": False,
    "open(false, false, false, 4000)": True,
    "missed(200, 100)": True,
    "missed(100, 100)": False,
    "missed(200, 0)": False,
}


@pytest.mark.skipif(not shutil.which("javac"), reason="needs a JDK")
def test_rules(tmp_path):
    calls = "".join(f"System.out.println(Delivery.{c});" for c in CASES)
    main = tmp_path / "Ask.java"
    main.write_text(f"package com.notifybridge; class Ask {{ public static void main(String[] a) {{ {calls} }} }}")
    subprocess.run(["javac", "-d", tmp_path, SOURCE, main], check=True)
    out = subprocess.run(["java", "-cp", tmp_path, "com.notifybridge.Ask"], check=True, capture_output=True, text=True)
    assert dict(zip(CASES, out.stdout.split())) == {c: str(v).lower() for c, v in CASES.items()}


def test_app_that_hangs_up():
    from fastlink import Bridge

    class Reset:
        def __enter__(self): return self
        def __exit__(self, *_): return False
        def makefile(self, _mode): return self
        def __iter__(self): raise ConnectionResetError(104, "Connection reset by peer")

    Bridge._control_client(object.__new__(Bridge), Reset())


@pytest.mark.parametrize("right_key", [True, False])
def test_sent_before_the_key(right_key):
    """What the phone sends before its key was checked arrives after it, or never."""
    import ast, datetime, json, os, socket, threading
    from unittest.mock import MagicMock
    import session
    address, secret = "AA:BB:CC:DD:EE:FF", "ab" * 32
    # Only this function: importing the receiver would start its bridge.
    tree = ast.parse((HERE.parent / "phone_notify_receiver.py").read_text())
    body = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "handle_connection"]
    got = []

    class Link:
        def __init__(self, sock, name): self.sock, self.name = sock, name
        def send(self, message): self.sock.sendall(json.dumps(message).encode() + b"\n")

    computer = "11:22:33:44:55:66"      # signs with the computer's address, is known by its own
    names = dict(os=os, socket=socket, json=json, datetime=datetime, session_layer=session, BtLink=Link, connected={},
                 bridge=MagicMock(), session_ledger=MagicMock(), write_state=lambda: None, log=lambda *_: None,
                 mark_verified=lambda *_: None, deliver=lambda message, *_: got.append(message["title"]))
    exec(compile(ast.Module(body, []), "receiver", "exec"), names)
    ours, phone = socket.socketpair()
    worker = threading.Thread(target=names["handle_connection"], args=(ours.detach(), "Phone", address, [(secret, computer)]), daemon=True)
    worker.start()
    phone.settimeout(5)
    with phone, phone.makefile("rb") as lines:
        nonce = json.loads(lines.readline())["nonce"]
        say = lambda **m: phone.sendall(json.dumps(m).encode() + b"\n")
        say(type="notification", title="early")
        say(type="auth_response", nonce=nonce, mac=session.response_mac(secret if right_key else "cd" * 32, nonce, computer))
        assert json.loads(lines.readline())["type"] == ("auth_ok" if right_key else "auth_failed")
        if right_key:
            say(type="notification", title="late")
    worker.join(5)
    assert not worker.is_alive()
    assert got == (["early", "late"] if right_key else [])
