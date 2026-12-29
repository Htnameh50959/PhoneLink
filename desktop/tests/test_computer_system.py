"""The phone app fits itself to what the computer runs (ComputerSystem.java)."""
import shutil
import subprocess
from pathlib import Path

import pytest

import remote
import setup_guide

JAVA = Path(__file__).parents[2] / "android/app/src/main/java/com/notifybridge"


@pytest.mark.skipif(not shutil.which("javac"), reason="needs a JDK")
def test_every_shortcut_can_be_pressed_on_the_computer(tmp_path):
    main = tmp_path / "Ask.java"
    main.write_text("""package com.notifybridge; class Ask { public static void main(String[] a) {
        for (ComputerSystem s : ComputerSystem.values()) {
            System.out.println("os|" + s.id + "|" + s.guide + "|" + s.keyLabel("Super") + "|" + s.keyLabel("Alt"));
            for (String[] k : s.shortcuts()) System.out.println("key|" + s.id + "|" + String.join("|", k));
        } } }""")
    subprocess.run(["javac", "-encoding", "UTF-8", "-d", tmp_path, JAVA / "ComputerSystem.java", main], check=True)
    out = subprocess.run(["java", "-Dstdout.encoding=UTF-8", "-cp", tmp_path, "com.notifybridge.Ask"], check=True,
                         capture_output=True, text=True, encoding="utf-8").stdout.splitlines()
    rows = [line.split("|") for line in out]
    systems = {r[1]: r[2:] for r in rows if r[0] == "os"}
    assert set(systems) == {"gleamos", "gnome", "linux", "windows"}
    assert systems["gleamos"][1:] == ["⌘ Cmd", "Option"] and "Win" in systems["windows"][1]
    for guide, *_ in systems.values():
        assert setup_guide.for_phone(guide)
    for _, _system, label, key, *mods in (r for r in rows if r[0] == "key"):
        assert label and (len(key) == 1 or key in remote.KEYSYMS), key
        assert set(mods) <= {"Shift", "Control", "Alt", "Super"}
