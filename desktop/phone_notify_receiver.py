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
import re
import shutil
import socket
import subprocess
import sys
import threading
import time

import dbus
import dbus.mainloop.glib
import dbus.service
from gi.repository import GLib

import discovery
import errorlog
from fastlink import Bridge, BtLink
from notification_policy import load_settings, should_forward
from notification_popups import NotificationPopups
import screen_lock
import session as session_layer
import remote_access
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
CODE = re.compile(r"[A-Za-z0-9-]{4,12}")     # what a code from the phone may look like
session_ledger = session_layer.ReconnectLedger(os.path.join(DATA_DIR, "session-history.json"))
advertiser = None  # LAN discovery record, published while the receiver runs


def write_state(running=True):
    """Tell the PhoneLink window whether a phone is connected right now."""
    with state_lock:
        os.makedirs(DATA_DIR, exist_ok=True)
        tmp = STATE_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"running": running, "phones": sorted(set(connected.values())),
                       "updated": datetime.datetime.now().isoformat()}, f)
        os.replace(tmp, STATE_PATH)


def mark_verified(address, name, auth):
    """The phone proved a key: from now on it is known by its own address."""
    if address:
        save_trusted(TRUST_PATH, session_layer.proved(
            load_trusted(TRUST_PATH), address, name, auth.secret, auth.address))


def refuse(fd, name, address, reason):
    """Hang up, but say why first: the phone sees an open connection and would call
    itself connected."""
    log(f"Rejected {name} ({address}): {reason}")
    session_ledger.record(address, name, "rejected", reason)
    try:
        os.set_blocking(fd, True)
        with socket.socket(fileno=fd) as sock:
            sock.settimeout(3)
            sock.sendall(json.dumps(session_layer.Authenticator.reject(reason)).encode() + b"\n")
            end = time.monotonic() + 3
            while time.monotonic() < end and sock.recv(4096):   # the phone hangs up once it has read it
                pass
    except OSError:
        pass


def log(msg, private=False):
    """``private``: has something of the person's in it, so it stays out of the error log."""
    print(f"[{datetime.datetime.now():%H:%M:%S}] {msg}", flush=True)
    if not private:
        errorlog.note(msg)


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
    log(f"{note.get('device') or phone} | {app} | {safe_title}: {safe_text}", private=True)
    if otp and settings.get("copy_codes", True) and CODE.fullmatch(otp):
        if bridge is not None:
            bridge.remote_clip = (otp, time.time())   # not back to the phone, and not into the history
        if copy_otp_for_one_minute(otp):
            text = f"{text}\nCode copied. It leaves the clipboard in a minute."
            note = {**note, "text": text}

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
        privacy = settings.get("notification_privacy", "full")
        if privacy in ("hide_text", "app_only"):
            # What shows on screen; the history above keeps the full text.
            copied = "Code copied. It leaves the clipboard in a minute." if text.endswith("in a minute.") and otp else ""
            note = {**note, "text": copied or ("New notification" if privacy == "hide_text" else "")}
            if privacy == "app_only":
                note["title"] = app
                note["text"] = copied or "New notification"
            title, text = note["title"] or app, note["text"]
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
    """Copy an OTP and clear it after 60 seconds only if the user hasn't replaced it.
    True when it was copied."""
    global otp_generation
    backend = _clipboard_backend()
    if not backend:
        log("OTP detected, but a readable clipboard tool (wl-copy/wl-paste or xclip) is unavailable")
        return False
    if screen_lock.is_locked():     # nobody to paste it, and on Wayland wl-copy would only wait
        return False
    try:
        if backend == "wayland":
            subprocess.run(["wl-copy", "--", code], check=True, timeout=5)
        else:
            subprocess.run(["xclip", "-selection", "clipboard", "-in"],
                           input=code, text=True, check=True, timeout=5)
    except (OSError, subprocess.SubprocessError) as error:
        log(f"Couldn't copy verification code: {error}")
        return False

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
    return True


def close_notification(phone, key):
    if popups:
        popups.close(phone, key)


_held_clip = None  # copied on the phone while the screen was locked


def set_desktop_clipboard(text):
    """Put text from the phone on this computer's clipboard.

    On Wayland a client can set the clipboard only with a focused window, and the
    lock screen has the focus: wl-copy would wait and give up. Hold the text until
    the screen is unlocked instead, so pasting after unlocking gives the copy."""
    global _held_clip
    if screen_lock.is_locked():
        _held_clip = text
        log("Screen is locked: the phone's copy goes on the clipboard when it's unlocked")
        return
    try:
        if shutil.which("wl-copy"):
            subprocess.run(["wl-copy", "--", text], timeout=5, check=False)
        elif shutil.which("xclip"):
            subprocess.run(["xclip", "-selection", "clipboard", "-in"],
                           input=text, text=True, timeout=5, check=False)
    except (OSError, subprocess.TimeoutExpired) as error:
        log(f"Couldn't set the clipboard: {error}")


def _lock_changed(locked):
    """Tell the phone (its Remote PC shows Lock or Unlock), and on unlock give the
    clipboard the copy made meanwhile."""
    if bridge is not None:
        bridge.remote.on_command({"cmd": "status"})
    if not locked:
        _release_held_clip()


def _release_held_clip():
    global _held_clip
    text, _held_clip = _held_clip, None
    if text is not None:
        # a moment for the desktop to take focus back from the lock screen
        GLib.timeout_add(800, lambda: (threading.Thread(target=set_desktop_clipboard, args=(text,),
                                                        daemon=True).start(), False)[1])


def deliver(msg, phone, phone_id, link):
    """A message from an authenticated phone, by either route."""
    t = msg.get("type")
    if t == "notification":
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


# The phone without Bluetooth (remote_access.py): it has proved its key already.
def internet_opened(link):
    connected[link] = link.name
    write_state()
    bridge.bt_attached(link)
    session_ledger.record(link.address, link.name, "connected", link.route)
    log(f"Connected over {'Wi-Fi' if link.lan else 'the internet'}: {link.name}")


def internet_message(msg, link):
    bridge.note_rx(link)
    if msg.get("type") == "hello":
        bridge.on_phone_hello(msg, link)
        connected[link] = link.name
        write_state()
        return
    deliver(msg, link.name, getattr(link, "phone_id", None), link)


def internet_closed(link):
    bridge.bt_detached(link)
    connected.pop(link, None)
    write_state()
    session_ledger.record(link.address, link.name, "disconnected", link.route)
    log(f"Disconnected ({'Wi-Fi' if link.lan else 'internet'}): {link.name}")


def handle_connection(fd, device_name, device_addr=None, keys=()):
    """``keys``: (secret, computer address) pairs; the phone must prove one. Empty: trusted by address."""
    phone = device_name
    conn_id = object()
    connected[conn_id] = phone
    write_state()
    if device_addr:
        log(f"Connected: {device_name} ({device_addr})")
    else:
        log(f"Connected: {device_name}")
    link = None
    phone_id = None
    reason = ""
    early = []      # sent before the key was proved: acted on only once it is
    early_size = 0
    auth = session_layer.Authenticator(*keys[0], others=keys[1:]) if keys else None
    verified = auth is None     # else nothing but hello passes until the phone proves the key
    try:
        os.set_blocking(fd, True)  # BlueZ hands over a non-blocking socket
        sock = socket.socket(fileno=fd)
        link = BtLink(sock, phone)
        link.address = device_addr
        link.auth_mode = "address"
        bridge.bt_attached(link)  # the computer can now talk back (invitations, clipboard)
        session_ledger.record(device_addr, phone, "connected",
                              "session key expected" if auth else "address trust")
        if auth:
            try:
                link.send(auth.challenge())
                log(f"Asked {device_name} for its session key")
            except OSError as error:
                log(f"Could not ask {device_name} for its session key: {error}")
        with sock, sock.makefile("rb") as stream:
            for raw in stream:
                if not raw.strip():
                    bridge.note_rx(link)   # the phone keeping the link awake (Remote PC open)
                    continue
                try:
                    msg = json.loads(raw.decode("utf-8", "replace"))
                except json.JSONDecodeError:
                    log(f"Ignoring bad line: {raw[:80]!r}", private=True)
                    continue
                t = msg.get("type")
                bridge.note_rx(link)
                if t == "auth_response":
                    if auth is None:
                        log(f"Ignoring an unsolicited authentication response from {phone}")
                        continue
                    if auth.stale(msg):
                        log(f"Ignoring {phone}'s reply to an earlier connection")
                        continue
                    ok, problem = auth.verify(msg)
                    if not ok:
                        session_ledger.record(device_addr, phone, "auth_failed", problem)
                        log(f"Rejected {phone}: {problem}")
                        reason = problem
                        try:
                            link.send(auth.reject(problem))
                        except OSError:
                            pass
                        break
                    verified = True
                    link.auth_mode = "session"
                    session_ledger.record(device_addr, phone, "auth_ok", "HMAC-SHA256")
                    mark_verified(device_addr, phone, auth)
                    try:
                        link.send(auth.accept())
                    except OSError:
                        pass
                    log(f"Session key verified with {phone}")
                    link.trusted = True
                    bridge.invite(link)
                    for held in early:
                        deliver(held, phone, phone_id, link)
                    early.clear()
                    continue
                if t == "hello":
                    phone_id = bridge.on_phone_hello(msg, link)  # transfer identity and route
                    phone = link.name
                    connected[conn_id] = phone
                    write_state()
                    log(f"Phone says hello: {phone}")
                    link.trusted = verified
                    bridge.invite(link)
                    continue
                if not verified:
                    if not early:
                        log(f"Holding messages from {phone} until it proves the session key")
                    early_size += len(raw)
                    if len(early) < 200 and early_size < 4_000_000:
                        early.append(msg)
                    continue
                deliver(msg, phone, phone_id, link)
    except OSError as error:
        reason = str(error)
        log(f"Connection error ({device_name}): {error}")
    finally:
        if link:
            bridge.bt_detached(link)
        connected.pop(conn_id, None)
        write_state()
        session_ledger.record(device_addr, phone, "disconnected", reason)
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
        answer, keys, reason = session_layer.admit(phones, addr, not os.path.exists(TRUST_PATH))
        if answer == "no":
            threading.Thread(target=refuse, args=(fd.take(), name, addr, reason), daemon=True).start()
            return
        if answer == "pin" and addr:
            # First trusted device: pin it automatically so future unknown devices are rejected.
            phones[addr.upper()] = {"added": datetime.datetime.now().isoformat(), "name": name}
            save_trusted(TRUST_PATH, phones)
            log(f"Trusted first device {name} ({addr}) — future unknown devices will be rejected")
        threading.Thread(target=handle_connection, args=(fd.take(), name, addr, keys),
                         daemon=True).start()

    @dbus.service.method("org.bluez.Profile1", in_signature="o", out_signature="")
    def RequestDisconnection(self, device):
        log(f"Disconnect requested: {device}")


def new_pairing_code(name):
    """Create a code for this computer and remember its pending secret."""
    info, error = discovery.adapter_state()
    address = info.get("address")
    if not address:
        print(f"Cannot create a pairing code: {error or 'no Bluetooth adapter'}")
        return None
    try:
        code = session_layer.PairingCode(address, name, ttl=session_layer.DEFAULT_TTL)
    except ValueError as problem:
        print(f"Cannot create a pairing code: {problem}")
        return None
    phones = load_trusted(TRUST_PATH)
    phones[code.address] = code.entry()
    save_trusted(TRUST_PATH, phones)
    return code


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
                   help="generate a pairing QR code image (with a session key) for the phone to scan")
    p.add_argument("--pair-code", nargs="?", const="PhoneLink-PC", metavar="NAME",
                   help="print a pairing code (and trust it) without opening an image")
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
        remote_access.Store().forget(address=args.forget)   # its internet key too
        print(f"Forgot {args.forget.upper()}")
        return
    if args.list_trusted:
        phones = load_trusted(TRUST_PATH)
        if not phones:
            print("No trusted phones")
        else:
            for addr, info in phones.items():
                info = info if isinstance(info, dict) else {}
                name = info.get("name", addr)
                mode = session_layer.trust_mode(info)
                state = "session key" if mode == "session" else "address only"
                if info.get("pending"):
                    state = "this computer's pairing code, " + (session_layer.entry_problem(info) or "not used yet")
                print(f"  {addr}  {name}  ({state}, added {info.get('added', '?')})")
        return
    if args.qr_scan:
        code = session_layer.parse_code(args.qr_scan)
        if code is None:
            print(f"Invalid pairing code: {args.qr_scan}")
            sys.exit(1)
        if code["error"] or code["expired"]:
            print(f"Cannot use that code: {code['error'] or 'it has expired'}")
            sys.exit(1)
        phones = load_trusted(TRUST_PATH)
        phones[code["address"]] = session_layer.entry_from_code(code)
        save_trusted(TRUST_PATH, phones)
        mode = "session key" if code["secret"] else "address only"
        print(f"Trusted via pairing code: {code['address']} ({code['name']}, {mode})")
        return
    if args.qr_generate or args.pair_code:
        code = new_pairing_code(args.pair_code or os.uname().nodename)
        if code is None:
            sys.exit(1)
        print(f"Pairing code (valid for {code.ttl // 60} min): {code.payload()}")
        print(f"This computer ({code.address}) is trusted for one connection attempt; "
              "scan or type the code on the phone.")
        if args.qr_generate:
            try:
                import qrcode
            except ImportError:
                print("python3-qrcode is not installed; the text code above still works.")
            else:
                os.makedirs(DATA_DIR, exist_ok=True)
                path = os.path.join(DATA_DIR, f"pairing-{code.secret[:8]}.png")
                qrcode.make(code.payload()).save(path)
                print(f"QR image: {path}")
                try:
                    subprocess.run(["xdg-open", path], timeout=5, check=False)
                except (OSError, subprocess.TimeoutExpired):
                    pass
        return

    errorlog.catch_crashes("Receiver")
    dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
    global bridge, advertiser
    bridge = Bridge(show_note=show, set_clipboard=set_desktop_clipboard, log=log,
                    record_event=session_ledger.record)
    global popups
    try:
        popups = NotificationPopups(bridge._bt_send, log, load_settings)
    except dbus.DBusException as e:
        log(f"Desktop notification service unavailable: {e.get_dbus_message()}")
    log(f"Desktop apps talk to the receiver on {bridge.serve_control()}")
    screen_lock.on_change(_lock_changed)

    # Publish _phonelink._tcp so the phone can find this computer by name on the
    # local network. Bluetooth remains the transport; this only saves typing an
    # address. When Avahi is unavailable the receiver says so and keeps working.
    info, adapter_error = discovery.adapter_state()
    advertiser = discovery.Advertiser(
        os.uname().nodename, bridge.node.me.port, info.get("address") or "",
        session_layer.PROTOCOL_VERSION)
    if advertiser.start():
        log(f"Advertising {discovery.SERVICE_TYPE} as “{advertiser.name}” on port {bridge.node.me.port}")
    else:
        log(f"LAN discovery is off: {advertiser.error or adapter_error}")
    bridge.discovery_status = advertiser.status()
    bridge.ledger = session_ledger
    bridge.start_internet(internet_opened, internet_message, internet_closed)
    try:
        import sync_engine
        bridge.sync = sync_engine.SyncWorker(bridge, log, os.path.join(DATA_DIR, "workspaces.sqlite3"),
                                             load_settings)
    except Exception as error:  # noqa: BLE001 - sync is optional; the receiver must start
        log(f"Background sync is off: {error}")

    def watch_discovery():
        while True:
            time.sleep(20)
            bridge.discovery_status = advertiser.status()

    threading.Thread(target=watch_discovery, name="mdns-watch", daemon=True).start()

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
        errorlog.add(f"Could not register Bluetooth service with BlueZ: {e.get_dbus_message()}")
        sys.exit(f"Could not register Bluetooth service with BlueZ: {e.get_dbus_message()}")

    import phone_caller
    phone_caller.PhoneCaller(
        lambda: load_trusted(TRUST_PATH),
        lambda: [a for a in (getattr(l, "address", None) for l in tuple(bridge.live_links)
                             if not getattr(l, "internet", False)) if a], log).start()

    import top_bar
    top_bar.start(bridge.phone_names, bridge._notify, log)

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
        try:
            bridge.terminals.close_all()
            if bridge.p2p_mode == "phone":
                bridge.phone_group.leave()  # back to the usual Wi-Fi
        except Exception as e:  # noqa: BLE001 (stopping anyway)
            log(f"Terminal / Wi-Fi Direct shutdown: {e}")
        connected.clear()
        if advertiser is not None:
            advertiser.stop()
        write_state(running=False)
        log("Stopped")


if __name__ == "__main__":
    main()
