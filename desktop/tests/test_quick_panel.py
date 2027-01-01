"""The panel under the top-bar icon: what it says, the same tiles as GNOME's, and its second click."""
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]


def run(code):       # GTK 3 can't be loaded where another test has loaded GTK 4
    done = subprocess.run([sys.executable, "-c", "import sys, time, os; sys.path.insert(0, sys.argv[1]); import quick_panel as q\n" + code, str(ROOT)],
                          capture_output=True, text=True, timeout=60, check=False)
    assert done.returncode == 0, done.stderr
    return done.stdout


def test_the_same_tiles_as_the_extension():
    source = (ROOT / "gnome-extension/schemas/org.gnome.shell.extensions.phone-link.gschema.xml").read_text()
    default = re.search(r'name="shortcuts".*?<default>\[(.*?)\]', source, re.S)[1].replace("'", "").split(", ")
    labels = dict(re.findall(r"\['([\w-]+)', ['\"](.*?)['\"],", (ROOT / "gnome-extension/shortcuts.js").read_text()))
    assert eval(run("print({k: v[0] for k, v in q.TILES.items()})")) == {k: labels[k] for k in default}


def test_what_it_says():
    out = run("""
print(q.describe(None, 0)[:2]); print(q.describe({"phones": []}, 0)[0])
print(q.describe({"phones": [{"name": "Y200", "route": "wifi", "link": {"quality": {"label": "Good"}}, "status": {"battery": 71.6, "charging": True}}]}, 0)[:2])
print(q.describe({"phones": [{"name": "Y200", "status": {"battery": None}}]}, 0)[:2])""").splitlines()
    assert out == ["('PhoneLink', \"The receiver isn't running\")", "No phone connected",
                   "('Y200', 'Wi-Fi · 72% · charging · good link')", "('Y200', 'Bluetooth')"]


def test_a_second_click_closes_it(tmp_path):
    code = f"q.STATE = {str(tmp_path / 's')!r}\nw = lambda t: open(q.STATE, 'w').write(t)\n"
    out = run(code + """
now = time.time(); print(q.second_click(now))
w(f"closed {now - .2}"); print(q.second_click(now)); w(f"closed {now - 5}"); print(q.second_click(now))
w(f"open {os.getpid()}"); print(q.second_click(now)); w("rubbish"); print(q.second_click(now))""")
    assert out.split() == ["False", "True", "False", "False", "False"]     # never ends a program that isn't the panel
    other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)", "quick_panel.py"])
    try:
        time.sleep(0.3)
        assert run(code + f"w('open {other.pid}'); print(q.second_click(time.time()))").strip() == "True"
        assert other.wait(5) == -15
    finally:
        other.kill()


@pytest.mark.skipif(not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")), reason="needs a screen")
def test_closed_while_waiting_it_still_ends(tmp_path):
    out = run(f"q.STATE = {str(tmp_path / 's')!r}" + """
def slow(r):
    time.sleep(1 if r["cmd"] == "ring" else 0)
    return {"phones": [{"name": "Y200"}]}
p = q.Panel(request=slow, shown=False)
p.ask({"cmd": "ring"}); p.leave(); said = open(q.STATE).read()
q.GLib.timeout_add(5000, lambda: print("stuck") or q.Gtk.main_quit())
q.Gtk.main(); print(p.gone, not p.asked, open(q.STATE).read() == said, p.refresh())""")
    assert out.split() == ["True", "True", "True", "False"]


@pytest.mark.skipif(not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")), reason="needs a screen")
def test_it_keeps_its_width(tmp_path):
    out = run(f"q.STATE = {str(tmp_path / 's')!r}" + """
q.look()
p = q.Panel(request=lambda r: {}, shown=False)
p.sheet.show_all()
for status, calls in ((None, []), ({"phones": []}, []), ({"phones": [{"name": "A very long name " * 9}]}, []),
                      ({"phones": [{"name": "Y200"}]}, [{"name": "Somebody " * 20, "state": "ringing", "can_silence": True}])):
    p.show_status(status, calls)
    print(p.sheet.get_preferred_width()[1])""")
    assert out.split() == ["372"] * 4
