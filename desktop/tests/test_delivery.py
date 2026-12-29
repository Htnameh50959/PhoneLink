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
    # the computer being away isn't in it: that must not end the service
    "stayAlive(true, true, false)": True,
    "stayAlive(true, true, true)": False,
    "stayAlive(false, true, false)": False,
    "stayAlive(true, false, false)": False,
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
