"""PhoneLink's icon in the desktop's top bar or tray, with a menu (GleamOS, KDE, Cinnamon, Xfce…).

GNOME has the extension instead. Written on D-Bus (StatusNotifierItem and dbusmenu) because the
indicator library ignores a left click, which is how GleamOS's bar opens things.

  top_bar.py --send-files     choose files and send them (the menu's "Send files…")
"""
import json
import os
import socket
import subprocess
import sys
import threading
import time

from gi.repository import Gio, GLib

import desktop_session
from notification_policy import load_settings

ICON = "com.notifybridge.PhoneNotify"
WATCHER = "org.kde.StatusNotifierWatcher"
ITEM, MENU = "/StatusNotifierItem", "/StatusNotifierItem/Menu"
ITEM_XML = """<node><interface name="org.kde.StatusNotifierItem">
<property name="Category" type="s" access="read"/><property name="Id" type="s" access="read"/>
<property name="Title" type="s" access="read"/><property name="Status" type="s" access="read"/>
<property name="WindowId" type="i" access="read"/><property name="IconThemePath" type="s" access="read"/>
<property name="IconName" type="s" access="read"/><property name="IconPixmap" type="a(iiay)" access="read"/>
<property name="ToolTip" type="(sa(iiay)ss)" access="read"/>
<property name="ItemIsMenu" type="b" access="read"/><property name="Menu" type="o" access="read"/>
<method name="Activate"><arg type="i" direction="in"/><arg type="i" direction="in"/></method>
<method name="SecondaryActivate"><arg type="i" direction="in"/><arg type="i" direction="in"/></method>
<method name="ContextMenu"><arg type="i" direction="in"/><arg type="i" direction="in"/></method>
<method name="Scroll"><arg type="i" direction="in"/><arg type="s" direction="in"/></method>
<signal name="NewTitle"/><signal name="NewIcon"/><signal name="NewToolTip"/><signal name="NewStatus"><arg type="s"/></signal>
</interface></node>"""
MENU_XML = """<node><interface name="com.canonical.dbusmenu">
<property name="Version" type="u" access="read"/><property name="TextDirection" type="s" access="read"/>
<property name="Status" type="s" access="read"/><property name="IconThemePath" type="as" access="read"/>
<method name="GetLayout"><arg type="i" direction="in"/><arg type="i" direction="in"/><arg type="as" direction="in"/>
 <arg type="u" direction="out"/><arg type="(ia{sv}av)" direction="out"/></method>
<method name="GetGroupProperties"><arg type="ai" direction="in"/><arg type="as" direction="in"/><arg type="a(ia{sv})" direction="out"/></method>
<method name="GetProperty"><arg type="i" direction="in"/><arg type="s" direction="in"/><arg type="v" direction="out"/></method>
<method name="Event"><arg type="i" direction="in"/><arg type="s" direction="in"/><arg type="v" direction="in"/><arg type="u" direction="in"/></method>
<method name="EventGroup"><arg type="a(isvu)" direction="in"/><arg type="ai" direction="out"/></method>
<method name="AboutToShow"><arg type="i" direction="in"/><arg type="b" direction="out"/></method>
<method name="AboutToShowGroup"><arg type="ai" direction="in"/><arg type="ai" direction="out"/><arg type="ai" direction="out"/></method>
<signal name="ItemsPropertiesUpdated"><arg type="a(ia{sv})"/><arg type="a(ias)"/></signal>
<signal name="LayoutUpdated"><arg type="u"/><arg type="i"/></signal>
</interface></node>"""


def wanted(settings):
    """GNOME shows PhoneLink's extension there."""
    gnome = "gnome" in desktop_session.name().lower() and not desktop_session.is_cutefish()
    return not gnome and bool(settings.get("top_bar_icon", True))


def request(payload):
    """Ask the receiver; its answer, or RuntimeError with what went wrong."""
    path = os.path.join(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}", "phone-notify.sock")
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        connection.settimeout(60)
        connection.connect(path)
        connection.sendall((json.dumps(payload) + "\n").encode())
        answer = json.loads(connection.makefile("rb").readline() or b"{}")
    if not answer.get("ok"):
        raise RuntimeError(answer.get("error") or "PhoneLink didn't answer")
    return answer


def launch(script, *args):
    """A program of its own: started from the service it would be closed with the service."""
    desktop_session.renew_display()
    here = os.path.dirname(os.path.realpath(__file__))
    command = ["/usr/bin/python3", os.path.join(here, script), *args]
    keep = [f"--setenv={k}={os.environ[k]}" for k in ("DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY", "XDG_CURRENT_DESKTOP",
                                                     "XDG_SESSION_TYPE", "QT_QPA_PLATFORMTHEME") if os.environ.get(k)]
    try:
        if subprocess.run(["systemd-run", "--user", "--quiet", "--collect", *keep, *command],
                          timeout=10, check=False, stderr=subprocess.DEVNULL).returncode == 0:
            return
    except (OSError, subprocess.TimeoutExpired):
        pass
    subprocess.Popen(command, start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


class TopBar:
    """The icon. phones() gives the connected phones' names; tell(title, text) shows a notification."""

    def __init__(self, phones, tell, log):
        self.phones, self.tell, self.log = phones, tell, log
        self.bus, self.watch, self.names, self.revision = None, 0, [], 1
        self.items = {
            1: (self.state, None), 2: (None, None),
            3: ("Open PhoneLink", lambda: launch("phone_notify_app.py")),
            4: ("Send files…", lambda: launch("top_bar.py", "--send-files")),
            5: ("Continue what I copied on the phone", lambda: self.ask("continue")),
            6: ("Show phone screen", lambda: self.ask("phone_screen")),
            7: ("Ring my phone", lambda: self.ask("ring")),
            8: (None, None),
            9: ("Settings", lambda: launch("phone_notify_app.py", "--page", "settings")),
        }

    # what it does ---------------------------------------------------------
    def state(self):
        return "Connected: " + ", ".join(self.names) if self.names else "Waiting for your phone"

    @staticmethod
    def panel():
        """What a click opens: the same panel as the GNOME extension's."""
        launch("quick_panel.py", str(time.time()))

    def ask(self, command):
        try:
            request({"cmd": command})
        except (OSError, ValueError, RuntimeError) as error:
            self.tell("That didn't work", str(error)[:300])

    def click(self, number):
        action = self.items.get(number, (None, None))[1]
        if action:      # may take seconds; the bar waits for the answer to its click
            threading.Thread(target=action, name="top-bar", daemon=True).start()

    # showing it -----------------------------------------------------------
    def follow(self):
        """Every two seconds: the setting, and who is connected."""
        try:
            on = wanted(load_settings())
            if on != bool(self.bus):
                self.show() if on else self.hide()
            names = list(self.phones())
            if names != self.names:
                self.names = names
                if self.bus:
                    self.revision += 1
                    self.bus.emit_signal(None, MENU, "com.canonical.dbusmenu", "ItemsPropertiesUpdated",
                                         GLib.Variant("(a(ia{sv})a(ias))", ([(1, self.properties(1))], [])))
                    self.bus.emit_signal(None, MENU, "com.canonical.dbusmenu", "LayoutUpdated", GLib.Variant("(ui)", (self.revision, 0)))
                    self.bus.emit_signal(None, ITEM, "org.kde.StatusNotifierItem", "NewToolTip", None)
        except GLib.Error as error:
            self.log(f"Top-bar icon: {error.message}")
        return GLib.SOURCE_CONTINUE

    def show(self):
        """On a connection of its own: a bar drops the icon when that closes (GleamOS's only then)."""
        self.names = list(self.phones())
        self.bus = Gio.DBusConnection.new_for_address_sync(
            Gio.dbus_address_get_for_bus_sync(Gio.BusType.SESSION, None),
            Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION, None, None)
        for path, xml, call, get in ((ITEM, ITEM_XML, self._item_call, self._item_get), (MENU, MENU_XML, self._menu_call, self._menu_get)):
            self.bus.register_object(path, Gio.DBusNodeInfo.new_for_xml(xml).interfaces[0], call, get, None)
        # Again whenever the bar comes back (it was restarted, or starts after us)
        self.watch = Gio.bus_watch_name_on_connection(self.bus, WATCHER, Gio.BusNameWatcherFlags.NONE, self._register, None)

    def hide(self):
        Gio.bus_unwatch_name(self.watch)
        self.bus.close_sync(None)
        self.bus, self.watch = None, 0

    def _register(self, bus, _name, _owner):
        def done(connection, result):
            try:
                connection.call_finish(result)
            except GLib.Error as error:
                self.log(f"Top-bar icon: {error.message}")
        bus.call(WATCHER, "/StatusNotifierWatcher", WATCHER, "RegisterStatusNotifierItem",
                 GLib.Variant("(s)", (bus.get_unique_name(),)), None, Gio.DBusCallFlags.NONE, 5000, None, done)

    # D-Bus ----------------------------------------------------------------
    def _item_get(self, _bus, _sender, _path, _interface, name):
        return {"Category": GLib.Variant("s", "Communications"), "Id": GLib.Variant("s", "phonelink"),
                "Title": GLib.Variant("s", "PhoneLink"), "Status": GLib.Variant("s", "Active"),
                "WindowId": GLib.Variant("i", 0), "IconThemePath": GLib.Variant("s", ""),
                "IconName": GLib.Variant("s", ICON), "IconPixmap": GLib.Variant("a(iiay)", []),
                "ToolTip": GLib.Variant("(sa(iiay)ss)", (ICON, [], "PhoneLink", self.state())),
                "ItemIsMenu": GLib.Variant("b", False), "Menu": GLib.Variant("o", MENU)}.get(name)

    def _item_call(self, _bus, _sender, _path, _interface, method, _args, call):
        if method == "Activate":
            threading.Thread(target=self.panel, name="top-bar", daemon=True).start()
        call.return_value(None)

    def properties(self, number):
        if number not in self.items:
            return {"children-display": GLib.Variant("s", "submenu")}
        label, action = self.items[number]
        if label is None:
            return {"type": GLib.Variant("s", "separator"), "visible": GLib.Variant("b", True)}
        return {"label": GLib.Variant("s", (label() if callable(label) else label).replace("_", "__")),
                "enabled": GLib.Variant("b", action is not None), "visible": GLib.Variant("b", True)}

    def _menu_get(self, _bus, _sender, _path, _interface, name):
        return {"Version": GLib.Variant("u", 3), "TextDirection": GLib.Variant("s", "ltr"),
                "Status": GLib.Variant("s", "normal"), "IconThemePath": GLib.Variant("as", [])}.get(name)

    def _menu_call(self, _bus, _sender, _path, _interface, method, args, call):
        args = args.unpack()
        if method == "GetLayout":
            parent, depth, _names = args
            below = [GLib.Variant("(ia{sv}av)", (n, self.properties(n), [])) for n in self.items] if parent == 0 and depth != 0 else []
            call.return_value(GLib.Variant("(u(ia{sv}av))", (self.revision, (parent, self.properties(parent), below))))
        elif method == "GetGroupProperties":
            numbers = [n for n in args[0] if n == 0 or n in self.items] or [0, *self.items]
            call.return_value(GLib.Variant("(a(ia{sv}))", ([(n, self.properties(n)) for n in numbers],)))
        elif method == "GetProperty":
            value = self.properties(args[0]).get(args[1])
            if value is None:
                call.return_dbus_error("com.canonical.dbusmenu.Error", "No such property")
            else:
                call.return_value(GLib.Variant("(v)", (value,)))
        elif method in ("Event", "EventGroup"):
            for number, event, *_rest in [args] if method == "Event" else args[0]:
                if event == "clicked":
                    self.click(number)
            call.return_value(GLib.Variant("(ai)", ([],)) if method == "EventGroup" else None)
        elif method == "AboutToShow":
            call.return_value(GLib.Variant("(b)", (False,)))
        else:
            call.return_value(GLib.Variant("(aiai)", ([], [])))


def start(phones, tell, log):
    bar = TopBar(phones, tell, log)
    bar.follow()
    GLib.timeout_add_seconds(2, bar.follow)
    return bar


def send_files():
    import gi
    gi.require_version("Gtk", "3.0")
    from gi.repository import Gtk
    Gtk.init()
    dialog = Gtk.FileChooserNative.new("Send files to the phone", None, Gtk.FileChooserAction.OPEN, "Send", "Cancel")
    dialog.set_select_multiple(True)
    paths = dialog.get_filenames() if dialog.run() == Gtk.ResponseType.ACCEPT else []
    dialog.destroy()
    if not paths:
        return
    try:
        request({"cmd": "send_files", "paths": paths})
    except (OSError, ValueError, RuntimeError) as error:
        subprocess.run(["notify-send", "--app-name=PhoneLink", "--icon=phone", "The files weren't sent", str(error)[:300]], check=False)


if __name__ == "__main__" and sys.argv[1:] == ["--send-files"]:
    send_files()
