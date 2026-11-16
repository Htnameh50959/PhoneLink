#!/usr/bin/env python3
"""
PhoneLink Receiver — shows your Android phone's notifications on this Linux PC.

Registers a Bluetooth RFCOMM service with BlueZ (so the phone can find it by UUID),
accepts connections from the PhoneLink Android app, and shows each incoming
notification with notify-send. Every notification is also appended to a JSONL log.

Requirements (Ubuntu): bluez, python3-dbus, python3-gi, libnotify-bin
"""

import argparse
import base64
import binascii
import datetime
import json
import os
import shutil
import socket
import subprocess
import sys
import threading

import dbus
import dbus.mainloop.glib
import dbus.service
from gi.repository import GLib

from fastlink import Bridge, BtLink
from store import load_trusted, save_trusted

# Must match BluetoothSender.SERVICE_UUID in the Android app.
SERVICE_UUID = "8f3d6a2e-4c1b-4b7e-9a51-2f6c0d9e7b13"
PROFILE_PATH = "/org/phonenotify/profile"
DATA_DIR = os.path.expanduser("~/.local/share/phone-notify")
LOG_PATH = os.path.join(DATA_DIR, "notifications.jsonl")
TRUST_PATH = os.path.join(DATA_DIR, "trusted.json")
STATE_PATH = os.path.join(DATA_DIR, "state.json")  # read by the PhoneLink window
ICON_DIR = os.path.expanduser("~/.cache/phone-notify/icons")

args = None
log_lock = threading.Lock()
state_lock = threading.Lock()
connected = {}  # connection id -> phone name
bridge = None   # fast link, clipboard and the desktop apps' control socket (fastlink.py)


def write_state(running=True):
    """Tell the PhoneLink window whether a phone is connected right now."""
    with state_lock:
        os.makedirs(DATA_DIR, exist_ok=True)
        tmp = STATE_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"running": running, "phones": sorted(set(connected.values())),
                       "updated": datetime.datetime.now().isoformat()}, f)
        os.replace(tmp, STATE_PATH)


def log(msg):
    print(f"[{datetime.datetime.now():%H:%M:%S}] {msg}", flush=True)


def app_icon(note):
    """Save the app icon the phone sent and return its path (or the generic phone icon)."""
    data = note.get("icon")
    pkg = "".join(c for c in (note.get("package") or "") if c.isalnum() or c in "._-")
    if not data or not pkg:
        return "phone"
    path = os.path.join(ICON_DIR, pkg + ".png")
    try:
        png = base64.b64decode(data, validate=True)
        if not png.startswith(b"\x89PNG"):
            return "phone"
        os.makedirs(ICON_DIR, exist_ok=True)
        old = None
        if os.path.exists(path):
            with open(path, "rb") as f:
                old = f.read()
        if old != png:
            tmp = path + ".tmp"
            with open(tmp, "wb") as f:
                f.write(png)
            os.replace(tmp, path)
        return path
    except (binascii.Error, ValueError, OSError):
        return "phone"


def show(note, phone):
    app = note.get("app") or note.get("package") or "Phone"
    title = note.get("title") or app
    text = note.get("text") or ""
    log(f"{phone} | {app} | {title}: {text}")

    with log_lock:
        os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            entry = {k: v for k, v in note.items() if k != "icon"}  # keep the log small
            f.write(json.dumps({**entry, "phone": phone,
                                "received": datetime.datetime.now().isoformat()},
                               ensure_ascii=False) + "\n")

    if not args.no_popup:
        # Put the app in the heading itself ("WhatsApp · Mom"): GNOME and the island
        # don't always show --app-name, and then you'd only see the message.
        heading = app if title == app else f"{app} · {title}"
        try:
            subprocess.run(
                ["notify-send", "--app-name", f"{app} (phone)", "--icon", app_icon(note),
                 heading, text[:500]],
                check=False, timeout=5)
        except (OSError, subprocess.TimeoutExpired) as e:
            log(f"notify-send failed: {e}")


def set_desktop_clipboard(text):
    """Put text from the phone on this computer's clipboard (through the Custom Island extension)."""
    try:
        r = subprocess.run(
            ["gdbus", "call", "--session", "--dest", "org.gnome.Shell",
             "--object-path", "/in/staad/CustomIsland",
             "--method", "in.staad.CustomIsland.SetClipboard", text],
            capture_output=True, text=True, timeout=5)
        if r.returncode == 0:
            return
        log(f"Island clipboard: {r.stderr.strip()[:200]}")
    except (OSError, subprocess.TimeoutExpired) as e:
        log(f"Island clipboard: {e}")
    if shutil.which("wl-copy"):
        subprocess.run(["wl-copy", "--", text], timeout=5, check=False)


def handle_connection(fd, device_name):
    phone = device_name
    conn_id = object()
    connected[conn_id] = phone
    write_state()
    log(f"Connected: {device_name}")
    link = None
    try:
        os.set_blocking(fd, True)  # BlueZ hands over a non-blocking socket
        sock = socket.socket(fileno=fd)
        link = BtLink(sock, phone)
        bridge.bt_attached(link)  # the computer can now talk back (invitations, clipboard)
        with sock, sock.makefile("rb") as stream:
            for raw in stream:
                try:
                    msg = json.loads(raw.decode("utf-8", "replace"))
                except json.JSONDecodeError:
                    log(f"Ignoring bad line: {raw[:80]!r}")
                    continue
                t = msg.get("type")
                if t == "hello":
                    bridge.on_phone_hello(msg)  # its LocalSend identity and addresses
                    phone = msg.get("phone") or device_name
                    link.name = phone
                    connected[conn_id] = phone
                    write_state()
                    log(f"Phone says hello: {phone}")
                elif t == "notification":
                    show(msg, phone)
                else:
                    bridge.on_bt_message(msg, phone)
    except OSError as e:
        log(f"Connection error ({device_name}): {e}")
    if link:
        bridge.bt_detached(link)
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
    p.add_argument("--trust", metavar="ADDRESS",
                   help="trust a phone's Bluetooth address (e.g. AA:BB:CC:DD:EE:FF)")
    p.add_argument("--forget", metavar="ADDRESS",
                   help="forget a trusted phone's Bluetooth address")
    p.add_argument("--list-trusted", action="store_true",
                   help="list all trusted phone Bluetooth addresses")
    p.add_argument("--qr-scan", metavar="QR_CODE",
                   help="scan a QR code containing BTPAIR|address|name to trust the device")
    p.add_argument("--qr-generate", action="store_true",
                   help="generate a QR code image with this computer's Bluetooth address for the phone to scan")
    args = p.parse_args()

    # Handle trust/forget/list-trusted/qr-scan/qr-generate and exit
    if args.trust:
        phones = load_trusted(TRUST_PATH)
        phones[args.trust.upper()] = {"added": datetime.datetime.now().isoformat()}
        save_trusted(TRUST_PATH, phones)
        print(f"Trusted {args.trust.upper()} ({TRUST_PATH})")
        return
    if args.forget:
        phones = load_trusted(TRUST_PATH)
        phones.pop(args.forget.upper(), None)
        save_trusted(TRUST_PATH, phones)
        print(f"Forgot {args.forget.upper()}")
        return
    if args.list_trusted:
        phones = load_trusted(TRUST_PATH)
        if not phones:
            print("No trusted phones")
        else:
            for addr, info in phones.items():
                name = info.get("name", addr)
                print(f"  {addr}  {name}  (added {info.get('added', '?')})")
        return
    if args.qr_scan:
        parts = args.qr_scan.split('|')
        if len(parts) >= 2 and parts[0] == 'BTPAIR':
            address = parts[1]
            name = parts[2] if len(parts) > 2 else address
            phones = load_trusted(TRUST_PATH)
            phones[address.upper()] = {"added": datetime.datetime.now().isoformat(), "name": name}
            save_trusted(TRUST_PATH, phones)
            print(f"Trusted via QR code: {address} ({name})")
        else:
            print(f"Invalid QR code format: {args.qr_scan}")
        return
    if args.qr_generate:
        import socket
        # Get this computer's Bluetooth address
        bt_addr = None
        try:
            import subprocess
            result = subprocess.run(['bluetoothctl', 'show'], capture_output=True, text=True, timeout=5)
            for line in result.stdout.splitlines():
                if 'Controller' in line:
                    bt_addr = line.split()[1]
                    break
        except Exception:
            pass
        if not bt_addr:
            bt_addr = socket.gethostname()
        qr_content = f"BTPAIR|{bt_addr}|PhoneLink-PC"
        try:
            import qrcode
            img = qrcode.make(qr_content)
            path = "/tmp/phonelink_qr.png"
            img.save(path)
            print(f"QR code saved to {path}")
            print(f"Content: {qr_content}")
            print("Scan this QR code with your phone's camera, or use:")
            print(f"  python3 phone_notify_receiver.py --qr-scan \"{qr_content}\"")
            # Try to display it
            try:
                import subprocess as sp
                sp.run(['xdg-open', path], timeout=5)
            except Exception:
                pass
        except ImportError:
            print(f"qrcode library not available. Content: {qr_content}")
            print(f"On your phone, run: --qr-scan \"{qr_content}\"")
        return

    global bridge
    bridge = Bridge(show_note=show, set_clipboard=set_desktop_clipboard, log=log)
    log(f"Desktop apps talk to the receiver on {bridge.serve_control()}")

    dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
    bus = dbus.SystemBus()
    profile = Profile(bus, PROFILE_PATH)

    manager = dbus.Interface(bus.get_object("org.bluez", "/org/bluez"), "org.bluez.ProfileManager1")
    try:
        manager.RegisterProfile(PROFILE_PATH, SERVICE_UUID, {
            "Name": "PhoneLink Receiver",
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
        try:
            bridge.remote.shutdown()  # close the remote-control session
        except Exception as e:  # noqa: BLE001 (stopping anyway)
            log(f"Remote control shutdown: {e}")
        connected.clear()
        write_state(running=False)
        log("Stopped")


if __name__ == "__main__":
    main()
