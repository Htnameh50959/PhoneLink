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
from notification_policy import load_settings, should_forward
from notification_popups import NotificationPopups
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
popups = None
otp_lock = threading.Lock()
otp_generation = 0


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
    settings = load_settings()
    if not should_forward(note, settings):
        return

    app = note.get("app") or note.get("package") or "Phone"
    title = note.get("title") or app
    text = note.get("text") or ""
    otp = str(note.get("otp") or "")
    safe_title = title.replace(otp, "[code]") if otp else title
    safe_text = text.replace(otp, "[code]") if otp else text
    log(f"{note.get('device') or phone} | {app} | {safe_title}: {safe_text}")
    if otp:
        copy_otp_for_one_minute(otp)

    with log_lock:
        os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            entry = {k: v for k, v in note.items() if k not in ("icon", "otp")}
            if otp:
                for field in ("title", "text"):
                    entry[field] = str(entry.get(field) or "").replace(otp, "[code]")
            f.write(json.dumps({**entry, "phone": phone,
                                "received": datetime.datetime.now().isoformat()},
                               ensure_ascii=False) + "\n")

    if not args.no_popup:
        if not popups or not popups.show(note, phone, app_icon(note)):
            heading = app if title == app else f"{app} · {title}"
            try:
                subprocess.run(
                    ["notify-send", "--app-name", f"{app} (phone)", "--icon", app_icon(note),
                     heading, text[:500]],
                    check=False, timeout=5)
            except (OSError, subprocess.TimeoutExpired) as error:
                log(f"notify-send failed: {error}")


def _clipboard_backend():
    if os.environ.get("WAYLAND_DISPLAY") and shutil.which("wl-copy") and shutil.which("wl-paste"):
        return "wayland"
    if os.environ.get("DISPLAY") and shutil.which("xclip"):
        return "x11"
    return None


def copy_otp_for_one_minute(code):
    """Copy an OTP and clear it after 60 seconds only if the user hasn't replaced it."""
    global otp_generation
    backend = _clipboard_backend()
    if not backend:
        log("OTP detected, but a readable clipboard tool (wl-copy/wl-paste or xclip) is unavailable")
        return
    try:
        if backend == "wayland":
            subprocess.run(["wl-copy", "--", code], check=True, timeout=5)
        else:
            subprocess.run(["xclip", "-selection", "clipboard", "-in"],
                           input=code, text=True, check=True, timeout=5)
    except (OSError, subprocess.SubprocessError) as error:
        log(f"Couldn't copy verification code: {error}")
        return

    with otp_lock:
        otp_generation += 1
        generation = otp_generation

    def clear():
        with otp_lock:
            if generation != otp_generation:
                return
        try:
            if backend == "wayland":
                current = subprocess.run(["wl-paste", "--no-newline"], capture_output=True,
                                         text=True, check=True, timeout=5).stdout
            else:
                current = subprocess.run(["xclip", "-selection", "clipboard", "-out"],
                                         capture_output=True, text=True, check=True, timeout=5).stdout
            if current != code:
                return
            if backend == "wayland":
                subprocess.run(["wl-copy", "--clear"], check=True, timeout=5)
            else:
                subprocess.run(["xclip", "-selection", "clipboard", "-in"],
                               input="", text=True, check=True, timeout=5)
        except (OSError, subprocess.SubprocessError) as error:
            log(f"Couldn't clear expired verification code: {error}")

    timer = threading.Timer(60, clear)
    timer.daemon = True
    timer.start()


def close_notification(phone, key):
    if popups:
        popups.close(phone, key)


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


def handle_connection(fd, device_name, device_addr=None):
    phone = device_name
    conn_id = object()
    connected[conn_id] = phone
    write_state()
    if device_addr:
        log(f"Connected: {device_name} ({device_addr})")
    else:
        log(f"Connected: {device_name}")
    link = None
    try:
        os.set_blocking(fd, True)  # BlueZ hands over a non-blocking socket
        sock = socket.socket(fileno=fd)
        link = BtLink(sock, phone)
        link.address = device_addr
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
                    phone_id = bridge.on_phone_hello(msg, link)  # transfer identity and route
                    phone = link.name
                    connected[conn_id] = phone
                    write_state()
                    log(f"Phone says hello: {phone}")
                elif t == "notification":
                    msg["device"] = phone
                    msg["phone_id"] = phone_id or phone
                    show(msg, phone_id or phone)
                elif t == "notification_removed":
                    close_notification(phone_id or phone, msg.get("key"))
                elif t == "notification_action_result":
                    if not msg.get("ok"):
                        log(f"Couldn't {msg.get('action', 'act on')} notification: {msg.get('error', 'unknown error')}")
                else:
                    bridge.on_bt_message(msg, phone, link)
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

    def device_address(self, path):
        try:
            dev = self.bus.get_object("org.bluez", path)
            return str(dev.Get("org.bluez.Device1", "Address",
                               dbus_interface="org.freedesktop.DBus.Properties")).upper()
        except dbus.DBusException:
            # path is usually .../dev_AA_BB_CC_DD_EE_FF
            tail = str(path).rsplit('/', 1)[-1]
            if tail.startswith('dev_'):
                return tail[4:].replace('_', ':').upper()
            return None

    @dbus.service.method("org.bluez.Profile1", in_signature="", out_signature="")
    def Release(self):
        log("BlueZ released the profile")

    @dbus.service.method("org.bluez.Profile1", in_signature="oha{sv}", out_signature="")
    def NewConnection(self, device, fd, properties):
        name = self.device_name(device)
        addr = self.device_address(device)
        phones = load_trusted(TRUST_PATH)
        if phones:
            if not addr or addr.upper() not in {a.upper() for a in phones}:
                log(f"Rejected untrusted device {name} ({addr}); trust it with --trust or --qr-scan")
                try:
                    os.close(fd.take())
                except Exception:
                    pass
                return
        else:
            # First trusted device: pin it automatically so future unknown devices are rejected.
            if addr:
                phones[addr.upper()] = {"added": datetime.datetime.now().isoformat(), "name": name}
                save_trusted(TRUST_PATH, phones)
                log(f"Trusted first device {name} ({addr}) — future unknown devices will be rejected")
        threading.Thread(target=handle_connection, args=(fd.take(), name, addr), daemon=True).start()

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

    dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
    global bridge
    bridge = Bridge(show_note=show, set_clipboard=set_desktop_clipboard, log=log)
    global popups
    try:
        popups = NotificationPopups(bridge._bt_send, log, load_settings)
    except dbus.DBusException as e:
        log(f"Desktop notification service unavailable: {e.get_dbus_message()}")
    log(f"Desktop apps talk to the receiver on {bridge.serve_control()}")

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
    tray_process = None
    if os.environ.get("WAYLAND_DISPLAY") or os.environ.get("DISPLAY"):
        tray_path = os.path.join(os.path.dirname(os.path.realpath(__file__)), "tray.py")
        try:
            tray_process = subprocess.Popen([sys.executable, tray_path])
        except OSError as e:
            log(f"Couldn't start the system tray: {e}")
    else:
        log("No graphical session; system tray isn't available")
    GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, 15, loop.quit)  # SIGTERM from systemctl stop
    try:
        loop.run()
    except KeyboardInterrupt:
        pass
    finally:
        if tray_process and tray_process.poll() is None:
            tray_process.terminate()
            tray_process.wait(timeout=3)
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
