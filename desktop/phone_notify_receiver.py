#!/usr/bin/env python3
"""
Phone Notify Receiver — shows your Android phone's notifications on this Linux PC.

Registers a Bluetooth RFCOMM service with BlueZ (so the phone can find it by UUID),
accepts connections from the Notify Bridge Android app, and shows each incoming
notification with notify-send. Every notification is also appended to a JSONL log.

Requirements (Ubuntu): bluez, python3-dbus, python3-gi, libnotify-bin
"""

import argparse
import datetime
import json
import os
import subprocess
import sys
import threading

import dbus
import dbus.mainloop.glib
import dbus.service
from gi.repository import GLib

# Must match BluetoothSender.SERVICE_UUID in the Android app.
SERVICE_UUID = "8f3d6a2e-4c1b-4b7e-9a51-2f6c0d9e7b13"
PROFILE_PATH = "/org/phonenotify/profile"
DATA_DIR = os.path.expanduser("~/.local/share/phone-notify")
LOG_PATH = os.path.join(DATA_DIR, "notifications.jsonl")
STATE_PATH = os.path.join(DATA_DIR, "state.json")  # read by the Phone Notify window

args = None
log_lock = threading.Lock()
state_lock = threading.Lock()
connected = {}  # connection id -> phone name


def write_state(running=True):
    """Tell the Phone Notify window whether a phone is connected right now."""
    with state_lock:
        os.makedirs(DATA_DIR, exist_ok=True)
        tmp = STATE_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"running": running, "phones": sorted(set(connected.values())),
                       "updated": datetime.datetime.now().isoformat()}, f)
        os.replace(tmp, STATE_PATH)


def log(msg):
    print(f"[{datetime.datetime.now():%H:%M:%S}] {msg}", flush=True)


def show(note, phone):
    app = note.get("app") or note.get("package") or "Phone"
    title = note.get("title") or app
    text = note.get("text") or ""
    log(f"{phone} | {app} | {title}: {text}")

    with log_lock:
        os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(json.dumps({**note, "phone": phone,
                                "received": datetime.datetime.now().isoformat()},
                               ensure_ascii=False) + "\n")

    if not args.no_popup:
        try:
            subprocess.run(
                ["notify-send", "--app-name", f"{app} (phone)", "--icon", "phone",
                 f"{title}" if title != app else app, text[:500]],
                check=False, timeout=5)
        except (OSError, subprocess.TimeoutExpired) as e:
            log(f"notify-send failed: {e}")


def handle_connection(fd, device_name):
    phone = device_name
    conn_id = object()
    connected[conn_id] = phone
    write_state()
    log(f"Connected: {device_name}")
    try:
        os.set_blocking(fd, True)  # BlueZ hands over a non-blocking socket
        with os.fdopen(fd, "rb") as stream:
            for raw in stream:
                try:
                    msg = json.loads(raw.decode("utf-8", "replace"))
                except json.JSONDecodeError:
                    log(f"Ignoring bad line: {raw[:80]!r}")
                    continue
                if msg.get("type") == "hello":
                    phone = msg.get("phone") or device_name
                    connected[conn_id] = phone
                    write_state()
                    log(f"Phone says hello: {phone}")
                elif msg.get("type") == "notification":
                    show(msg, phone)
    except OSError as e:
        log(f"Connection error ({device_name}): {e}")
    connected.pop(conn_id, None)
    write_state()
    log(f"Disconnected: {device_name}")


class Profile(dbus.service.Object):
    def __init__(self, bus, path):
        super().__init__(bus, path)
        self.bus = bus

    def device_name(self, path):
        try:
            dev = self.bus.get_object("org.bluez", path)
            return str(dev.Get("org.bluez.Device1", "Alias",
                               dbus_interface="org.freedesktop.DBus.Properties"))
        except dbus.DBusException:
            return str(path)

    @dbus.service.method("org.bluez.Profile1", in_signature="", out_signature="")
    def Release(self):
        log("BlueZ released the profile")

    @dbus.service.method("org.bluez.Profile1", in_signature="oha{sv}", out_signature="")
    def NewConnection(self, device, fd, properties):
        name = self.device_name(device)
        threading.Thread(target=handle_connection, args=(fd.take(), name), daemon=True).start()

    @dbus.service.method("org.bluez.Profile1", in_signature="o", out_signature="")
    def RequestDisconnection(self, device):
        log(f"Disconnect requested: {device}")


def main():
    global args
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--no-popup", action="store_true", help="only print/log, don't show desktop pop-ups")
    p.add_argument("--channel", type=int, default=22,
                   help="RFCOMM channel to listen on (1-30, default 22); the phone finds it automatically")
    args = p.parse_args()

    dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
    bus = dbus.SystemBus()
    profile = Profile(bus, PROFILE_PATH)

    manager = dbus.Interface(bus.get_object("org.bluez", "/org/bluez"), "org.bluez.ProfileManager1")
    try:
        manager.RegisterProfile(PROFILE_PATH, SERVICE_UUID, {
            "Name": "Phone Notify Receiver",
            "Role": "server",
            # BlueZ only opens a listening socket when a channel is given explicitly.
            "Channel": dbus.UInt16(args.channel),
            "RequireAuthentication": dbus.Boolean(True),   # only paired phones
            "RequireAuthorization": dbus.Boolean(False),
            "AutoConnect": dbus.Boolean(False),
        })
    except dbus.DBusException as e:
        sys.exit(f"Could not register Bluetooth service with BlueZ: {e.get_dbus_message()}")

    write_state()
    log(f"Waiting for your phone on RFCOMM channel {args.channel}… (Ctrl+C to stop)")
    log(f"Log file: {LOG_PATH}")
    loop = GLib.MainLoop()
    GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, 15, loop.quit)  # SIGTERM from systemctl stop
    try:
        loop.run()
    except KeyboardInterrupt:
        pass
    finally:
        try:
            manager.UnregisterProfile(PROFILE_PATH)
        except dbus.DBusException:
            pass
        connected.clear()
        write_state(running=False)
        log("Stopped")


if __name__ == "__main__":
    main()
