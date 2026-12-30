"""The top-bar icon, over a real session bus and with a bar like GleamOS's."""
import os
import shutil
import subprocess
import sys
import time

import pytest
from gi.repository import Gio, GLib

import desktop_session
import notification_policy
import top_bar

pytestmark = pytest.mark.skipif(not shutil.which("dbus-run-session"), reason="needs dbus-run-session")


def test_gnome_has_its_extension_instead(monkeypatch):
    for desktop, on in (("GNOME", False), ("ubuntu:GNOME", False), ("Cutefish", True), ("KDE", True), ("X-Cinnamon", True)):
        monkeypatch.setattr(desktop_session, "name", lambda d=desktop: d)
        monkeypatch.setattr(desktop_session, "is_cutefish", lambda d=desktop: d == "Cutefish")
        assert top_bar.wanted({}) is on and top_bar.wanted({"top_bar_icon": False}) is False


def test_the_switches_are_kept(tmp_path):
    path = str(tmp_path / "s.json")
    for name in ("top_bar_icon", "battery_alerts"):
        settings = notification_policy.load_settings(path)
        assert settings[name] is True
        settings[name] = False
        notification_policy.save_settings(settings, path)
        assert notification_policy.load_settings(path)[name] is False


def test_icon_menu_and_clicks_on_a_bus():
    env = {**os.environ, "XDG_CURRENT_DESKTOP": "Cutefish", "PYTHONPATH": os.path.dirname(top_bar.__file__)}
    done = subprocess.run(["dbus-run-session", "--", sys.executable, __file__], env=env, capture_output=True, text=True, timeout=60, check=False)
    assert done.returncode == 0 and "all good" in done.stdout, done.stdout + done.stderr


def scenario():
    settings, phones, opened, told = {"top_bar_icon": True}, [], [], []
    top_bar.load_settings = lambda: settings
    top_bar.launch = lambda *a: opened.append(a)

    def refuse(payload):
        raise RuntimeError(f"no phone for {payload['cmd']}")
    top_bar.request = refuse
    bar = top_bar.TopBar(lambda: phones, lambda *a: told.append(a), print)
    bus, registered, signals = Gio.bus_get_sync(Gio.BusType.SESSION, None), [], []

    def until(what):
        end = time.time() + 5
        while not what() and time.time() < end:
            GLib.MainContext.default().iteration(False)
            time.sleep(0.005)
        assert what(), (registered, opened, told, signals)

    def ask(path, interface, method, args, kind):
        got = []
        bus.call(registered[-1], path, interface, method, args, GLib.VariantType(kind) if kind else None, 0, 3000, None,
                 lambda c, r: got.append(c.call_finish(r).unpack()))
        until(lambda: got)
        return got[0]

    bar.follow()                    # before there is a bar, as at login
    xml = '<node><interface name="org.kde.StatusNotifierWatcher"><method name="RegisterStatusNotifierItem"><arg type="s" direction="in"/></method></interface></node>'

    def called(_b, sender, _p, _i, _m, args, call):
        registered.append(args.unpack()[0])
        assert registered[-1] == sender
        call.return_value(None)
    bus.register_object("/StatusNotifierWatcher", Gio.DBusNodeInfo.new_for_xml(xml).interfaces[0], called, None, None)
    name = Gio.bus_own_name_on_connection(bus, top_bar.WATCHER, 0, None, None)
    until(lambda: registered)

    item = ask(top_bar.ITEM, "org.freedesktop.DBus.Properties", "GetAll", GLib.Variant("(s)", ("org.kde.StatusNotifierItem",)), "(a{sv})")[0]
    assert item["IconName"] == top_bar.ICON and item["Menu"] == top_bar.MENU and item["Status"] == "Active" and not item["ItemIsMenu"]
    menu = "com.canonical.dbusmenu"
    layout = lambda: ask(top_bar.MENU, menu, "GetLayout", GLib.Variant("(iias)", (0, 1, [])), "(u(ia{sv}av))")
    rows = layout()[1][2]
    assert [r[1].get("label") for r in rows][:3] == ["Waiting for your phone", None, "Open PhoneLink"] and rows[0][1]["enabled"] is False
    bus.signal_subscribe(None, menu, "LayoutUpdated", None, None, 0, lambda *a: signals.append(a[5].unpack()))
    phones.append("vivo_Y200")
    bar.follow()
    until(lambda: signals)
    assert layout()[1][2][0][1]["label"] == "Connected: vivo__Y200"
    group = ask(top_bar.MENU, menu, "GetGroupProperties", GLib.Variant("(aias)", ([1], [])), "(a(ia{sv}))")[0]
    assert [g[0] for g in group] == [1]

    ask(top_bar.ITEM, "org.kde.StatusNotifierItem", "Activate", GLib.Variant("(ii)", (0, 0)), None)
    until(lambda: opened)
    assert opened[0][0] == "quick_panel.py" and abs(time.time() - float(opened[0][1])) < 5
    ask(top_bar.MENU, menu, "Event", GLib.Variant("(isvu)", (4, "clicked", GLib.Variant("i", 0), 0)), None)
    until(lambda: len(opened) == 2)
    assert opened[1] == ("top_bar.py", "--send-files")
    ask(top_bar.MENU, menu, "Event", GLib.Variant("(isvu)", (7, "clicked", GLib.Variant("i", 0), 0)), None)
    until(lambda: told)
    assert told == [("That didn't work", "no phone for ring")]
    ask(top_bar.MENU, menu, "Event", GLib.Variant("(isvu)", (1, "clicked", GLib.Variant("i", 0), 0)), None)   # not a button

    Gio.bus_unown_name(name)        # the bar restarts: the icon comes back
    until(lambda: not bus.call_sync("org.freedesktop.DBus", "/", "org.freedesktop.DBus", "NameHasOwner", GLib.Variant("(s)", (top_bar.WATCHER,)), None, 0, 2000, None).unpack()[0])
    Gio.bus_own_name_on_connection(bus, top_bar.WATCHER, 0, None, None)
    until(lambda: len(registered) == 2)
    settings["top_bar_icon"] = False    # off: its name leaves the bus, which is what GleamOS's bar goes by
    bar.follow()
    until(lambda: not bus.call_sync("org.freedesktop.DBus", "/", "org.freedesktop.DBus", "NameHasOwner", GLib.Variant("(s)", (registered[-1],)), None, 0, 2000, None).unpack()[0])
    settings["top_bar_icon"] = True
    bar.follow()
    until(lambda: len(registered) == 3 and registered[2] != registered[1])
    print("all good")


if __name__ == "__main__":
    scenario()
