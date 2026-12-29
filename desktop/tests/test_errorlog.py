"""The error logs of both apps: what gets in, and what never does."""
import ast
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import errorlog

ROOT = Path(__file__).parents[2]


@pytest.fixture
def log(tmp_path, monkeypatch):
    monkeypatch.setattr(errorlog, "PATH", str(tmp_path / "x" / "errors.log"))
    return tmp_path / "x" / "errors.log"


def test_problems_and_what_was_around_them(log):
    errorlog.note("Connected: Pixel (AA:BB:CC:DD:EE:FF)")
    errorlog.note("Network changed (10.0.0.1): telling the phone")
    errorlog.note("Rejected Pixel (AA:BB:CC:DD:EE:FF): wrong session key")
    lines = errorlog.read().splitlines()
    assert len(lines) == 2 and " · Connected" in lines[0] and " ⚠ Rejected" in lines[1]
    assert "AA:BB" not in errorlog.read() and "…FF" in lines[0]
    assert log.stat().st_mode & 0o777 == 0o600
    errorlog.clear()
    assert errorlog.read() == "" and "No problems recorded" in errorlog.report("1.0")


def test_no_web_addresses(log):
    errorlog.note("Internet: a call failed (Cannot connect to wss://x.me.workers.dev/a?key=abc ssl)")
    errorlog.note("Internet: error host='relay.example.org', port=443")
    text = errorlog.read()
    assert "workers" not in text and "abc" not in text and "example" not in text and text.count("(link)") == 2


def test_it_stays_small(log):
    log.parent.mkdir()
    log.write_text("old\n" * 60_000)
    errorlog.add("Error: new")
    assert len(errorlog.read().splitlines()) == errorlog.MOST and "Error: new" in errorlog.read()
    assert log.stat().st_size < 10_000


def test_lines_with_personal_text_are_marked_private():
    """The notification's text and unreadable input: an "error" in them must not let them in."""
    tree = ast.parse((ROOT / "desktop/phone_notify_receiver.py").read_text())
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "log"]
    for call in calls:
        source = ast.unparse(call)
        if "safe_text" in source or "raw[" in source:
            assert "private=True" in source, source
    assert sum("private=True" in ast.unparse(c) for c in calls) == 2


def test_crashes_are_written_down(log):
    code = ("import sys, threading; sys.path.insert(0, sys.argv[1]); import errorlog; errorlog.PATH = sys.argv[2]\n"
            "errorlog.catch_crashes('Test')\n"
            "t = threading.Thread(target=lambda: 1 / 0); t.start(); t.join()\nraise ValueError('boom')")
    done = subprocess.run([sys.executable, "-c", code, str(ROOT / "desktop"), str(log)], capture_output=True, text=True)
    assert done.returncode == 1 and "boom" in done.stderr
    assert "ZeroDivisionError" in errorlog.read() and "ValueError: boom" in errorlog.read()


@pytest.mark.skipif(not shutil.which("javac"), reason="needs a JDK")
def test_phone_log_text(tmp_path):
    source = ROOT / "android/app/src/main/java/com/notifybridge/LogText.java"
    main = tmp_path / "Ask.java"
    main.write_text('''package com.notifybridge; class Ask { public static void main(String[] a) {
        String s = LogText.add("", "10:00", "Couldn't reach AA:BB:CC:DD:EE:FF\\n    why");
        s = LogText.add(s, "10:01", "Couldn't reach AA:BB:CC:DD:EE:FF\\n    why");
        s = LogText.add(s, "10:02", "Couldn't reach AA:BB:CC:DD:EE:FF\\n    why");
        s = LogText.add(s, "10:03", "opened");
        System.out.print(s);
        String t = LogText.add("", "9:00", "Crash in main");
        for (int i = 0; i < 3000; i++) { t = LogText.add(t, "9:01", "Bluetooth: no"); t = LogText.add(t, "9:02", "Internet: no"); }
        System.out.print(t);
        System.out.println(LogText.clean("Unable to resolve host \\"x.me.workers.dev\\": No address wss://a.b/c?k=1 Unable to resolve host \\"my.example.org\\": x"));
        for (int i = 0; i < 9000; i++) s = LogText.add(s, "11:00", "problem " + i);
        System.out.println(s.length() <= LogText.MOST && s.startsWith("\\u2022 ") && s.endsWith("problem 8999\\n"));
        System.out.println(LogText.explain("read failed, socket might closed or timeout, read ret: -1").contains("pair again"));
        System.out.println(LogText.explain(null).isEmpty());
    } }''', encoding="utf-8")
    subprocess.run(["javac", "-encoding", "UTF-8", "-d", tmp_path, source, main], check=True)
    out = subprocess.run(["java", "-Dstdout.encoding=UTF-8", "-cp", tmp_path, "com.notifybridge.Ask"],
                         check=True, capture_output=True, encoding="utf-8").stdout
    assert out == ("• 10:00 | Couldn't reach …FF\n    why (×3, last 10:02)\n• 10:03 | opened\n"
                   "• 9:00 | Crash in main\n• 9:01 | Bluetooth: no (×3000, last 9:01)\n"
                   "• 9:02 | Internet: no (×3000, last 9:02)\n"
                   'Unable to resolve host "(link)": No address (link) Unable to resolve host "(link)": x\n'
                   "true\ntrue\ntrue\n")
