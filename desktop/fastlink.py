"""
Files and clipboard between the computer and the phone.

  Bluetooth (always on)   notifications, clipboard text, the two devices'
                          transfer identities (fingerprint, port, addresses),
                          remote control of this computer (remote.py), and
                          phone calls with Answer / Decline (calls.py)
  File transfer           our own protocol (filetransfer.py) between the two
                          devices, wherever they can reach each other:
                            • same Wi-Fi: straight away, found by multicast or
                              by the addresses swapped over Bluetooth
                            • no shared network: the phone starts a private
                              Wi-Fi Direct group and sends its name and password
                              over Bluetooth ("p2p_hosted"); this computer joins
                              it (phone_group.py), like ShareMe does. Older
                              phone apps get the computer-hosted group instead
                              (p2p_helper.py, "p2p_offer").
                          Wi-Fi Direct closes again after IDLE_CLOSE_S idle.
  Terminal                a shell on this computer for the phone (terminal.py),
                          over Bluetooth like the rest of remote control
  Internet (opt-in)       all of the above but Wi-Fi Direct, while the phone is out
                          of Bluetooth range (remote_access.py)

The desktop apps (PhoneLink window, Files "Send to phone", phone_send.py,
the desktop Shell extension) talk to the receiver over a Unix socket.
"""

import json
import base64
import binascii
import hashlib
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
from filetransfer import API, TransferNode, local_ips, PORT
from calls import Calls
from ringing import Ringing
from notification_policy import load_settings, set_lock_on_disconnect
from phone_group import PhoneGroup
from phone_hotspot import PhoneHotspot, bluetooth_name
from remote import Remote, open_url
from terminal import Terminals
from pc_files import PcFiles
import api_tunnel
from battery_rule import BatteryRule
import arrival
import clipboard_filter
import desktop_session
import screen_lock
import hub
import remote_access
import quality
import session as sessions
from store import load_trusted, save_trusted
from url_utils import only_link, validate_http_url
import wake
import webcam

HELPER_SOCKET = "/run/notifybridge-p2p.sock"
IDLE_CLOSE_S = 120
FIND_TIMEOUT_S = 45
# After Wi-Fi Direct fails to start, don't make every send wait for it again.
P2P_RETRY_AFTER_S = 600
# The phone said no straight away (its Wi-Fi is off, Nearby not allowed): the
# person can fix that in seconds, so don't lock them out for ten minutes.
P2P_QUICK_RETRY_S = 15
# What to do when the phone and this computer share no network (shown on both sides).
OFF_NETWORK = ("Couldn't reach the phone over Wi-Fi or Wi-Fi Direct. Turn on the phone's Wi-Fi "
               "(it doesn't need to join a network), or put both on the same Wi-Fi, then try again.")
OFF_NETWORK_PHONE = ("Couldn't connect to the computer over Wi-Fi Direct. Turn on Wi-Fi on both "
                     "(no network needed), or put both on the same Wi-Fi, then try again.")
HOST_WAIT_S = 25
INTERNET_LOCK_AFTER_S = 60
MAX_CLIPBOARD = 100_000
MAX_CLIPBOARD_IMAGE = 1_000_000
IMAGE_MIMES = {"image/png", "image/jpeg", "image/webp"}
# What this computer understands, for the phone (pc_hello). Computers up to 1.2.7 send
# no list, so the phone offers the newer things only when they are named here.
CLIPBOARD_LOOK_S = 2                            # see _watch_text_clipboard
SECRET_KIND = "x-kde-passwordManagerHint"       # offered along with a password by password managers
PC_CAPABILITIES = ("calls_phone", "clipboard_text", "clipboard_image", "files", "pc_files", "remote", "terminal",
                   "open_url", "clip_history", "open_transfer")


def control_socket_path():
    run_dir = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    return os.path.join(run_dir, "phone-notify.sock")


def _clipboard_image_supported():
    return desktop_session.wayland_clipboard() or desktop_session.x11_clipboard()


def _read_clipboard_image():
    # Prefer xclip: on GNOME Wayland every wl-paste call maps a hidden window to
    # grab focus, which flashes a "wl-clipboard" icon in the dock on each poll.
    # Mutter mirrors the Wayland clipboard to XWayland, so xclip sees the same data.
    if desktop_session.x11_clipboard():
        types = subprocess.run(["xclip", "-selection", "clipboard", "-t", "TARGETS", "-o"],
                               capture_output=True, check=True, timeout=3).stdout.decode(
                                   "ascii", "ignore").splitlines()
        read = lambda mime: ["xclip", "-selection", "clipboard", "-t", mime, "-o"]
    elif os.environ.get("WAYLAND_DISPLAY") and shutil.which("wl-paste"):
        types = subprocess.run(["wl-paste", "--list-types"], capture_output=True,
                               check=True, timeout=3).stdout.decode("ascii", "ignore").splitlines()
        read = lambda mime: ["wl-paste", "--type", mime]
    else:
        raise RuntimeError("Image clipboard needs wl-paste or xclip")
    mime = next((candidate for candidate in IMAGE_MIMES if candidate in types), None)
    if not mime:
        return "", b""
    process = subprocess.Popen(read(mime), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    image = process.stdout.read(MAX_CLIPBOARD_IMAGE + 1)
    if len(image) > MAX_CLIPBOARD_IMAGE:
        process.terminate()
        process.wait(timeout=1)
        return mime, image
    _, error = process.communicate(timeout=3)
    if process.returncode:
        raise RuntimeError(error.decode("utf-8", "replace")[:200] or "clipboard read failed")
    return mime, image


def _clipboard_files():
    """Paths of the files copied in the file manager, or []."""
    if desktop_session.x11_clipboard():
        command = ["xclip", "-selection", "clipboard", "-t", "text/uri-list", "-o"]
    elif os.environ.get("WAYLAND_DISPLAY") and shutil.which("wl-paste"):
        command = ["wl-paste", "--no-newline", "--type", "text/uri-list"]
    else:
        return []
    try:
        result = subprocess.run(command, capture_output=True, timeout=3)
    except (OSError, subprocess.SubprocessError):
        return []
    return files_in(result.stdout.decode("utf-8", "replace")) if result.returncode == 0 else []


def files_in(uri_list):
    """The local files named in a text/uri-list."""
    paths = []
    for line in uri_list.splitlines():
        parts = urllib.parse.urlsplit(line.strip())
        if parts.scheme == "file" and parts.netloc in ("", "localhost"):
            path = urllib.parse.unquote(parts.path)
            if os.path.isfile(path):
                paths.append(path)
    return paths[:200]


def pictures_from_phone(settings):
    """Its own switch since 1.3; until that is touched, the old one for both directions."""
    own = settings.get("clipboard_image_from_phone")
    return bool(settings.get("clipboard_image_sync", True) if own is None else own)


def helper(cmd):
    """Ask the root helper to bring Wi-Fi Direct up or down."""
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(30)
    try:
        s.connect(HELPER_SOCKET)
    except OSError:
        raise RuntimeError("Wi-Fi Direct isn't set up on this computer (sudo desktop/install-wifi-direct.sh)")
    with s:
        s.sendall((json.dumps({"cmd": cmd}) + "\n").encode())
        line = s.makefile("rb").readline()
    resp = json.loads(line or b"{}")
    if not resp.get("ok"):
        raise RuntimeError(resp.get("error") or "Wi-Fi Direct helper failed")
    return resp


class BtLink:
    """The phone's Bluetooth connection, used to send small messages back to it."""

    def __init__(self, sock, name):
        self.sock = sock
        self.name = name
        self.lock = threading.Lock()

    def send(self, obj):
        data = (json.dumps(obj, ensure_ascii=False).replace("\n", " ") + "\n").encode()
        with self.lock:
            self.sock.sendall(data)

    def disconnect(self):
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass


class Bridge:
    internet = None       # remote_access.RemoteAccess
    bt_links = {}
    phone_batteries = {}  # phone id: BatteryRule
    live_links = ()       # every open link; bt_links only has the one in use per phone

    def __init__(self, show_note, set_clipboard, log, record_event=None):
        self.show_note = show_note
        self.set_clipboard = set_clipboard
        self.log = log
        self.record_event = record_event or (lambda *_a, **_k: None)
        self.discovery_status = {}      # mDNS advertisement, filled by the receiver
        self.ledger = None              # session.ReconnectLedger, set by the receiver
        self.sync = None                # sync_engine.SyncWorker, set by the receiver
        self.lock = threading.RLock()
        self.bt = None
        self.bt_links = {}
        self.live_links = []
        self.phone_devices = {}
        self.selected_phone = None
        self.connection_epoch = 0
        self.phone = {}                    # the phone's transfer identity: fingerprint, port, ips, alias
        self.p2p_up = False
        self.offered_at = 0.0
        self.p2p_failed_at = 0.0   # when Wi-Fi Direct last failed to start
        self.p2p_cooldown = P2P_RETRY_AFTER_S  # how long that failure blocks new tries
        self.p2p_mode = None       # "phone": we joined the phone's group; "computer": ours
        self.p2p_lock = threading.Lock()
        self.hosted = None         # {"event", "info"}: waiting for the phone's group
        self.phone_group = PhoneGroup(log)
        self.hotspot = PhoneHotspot(log, self._notify, busy=lambda: self.p2p_up or self.p2p_lock.locked(),
                                    changed=self._hotspot_seen)
        self.hotspot_failed = {}           # phone id: when it last said it couldn't switch the hotspot
        self.last_activity = time.time()
        self.sending = 0
        self.cancel_requested = threading.Event()
        self.remote_clip = ("", 0.0)       # last text from the phone, so it isn't echoed back
        self.remote_image = None
        self.phone_status = {}             # battery/charging/signal reported by the phone
        self.phone_batteries = {}
        self.own_battery = BatteryRule()
        self.node = TransferNode(log=log, notify=self._notify_received,
                                 is_partner=lambda fp: bool(fp) and any(
                                     d.get("fingerprint") == fp for d in self.phone_devices.values()),
                                 on_activity=self._touch)
        self.node.on_arrival = self._open_arrived
        self.node.start()
        self.remote = Remote(log=log, send=self._bt_send, touch=self._touch, set_clipboard=set_clipboard)
        self.stay_awake = screen_lock.StayAwake(log)
        self.remote.name_for = self._alias_for
        self.node.routes[("GET", API + "/screen")] = self.remote.serve_screen
        self.node.routes[("GET", API + "/sound")] = self.remote.serve_sound
        self.node.routes[("POST", API + "/mirror")] = self.remote.serve_mirror
        self.node.routes[("POST", API + "/camera")] = self.remote.serve_camera
        self.calls = Calls(log=log, send=self._bt_send, remote=self.remote)
        self.ringing = Ringing(log=log, stop=self.stop_phone_ringing)
        self.terminals = Terminals(log=log, send=self._bt_send, policy=self.remote.policy)
        self.tunnel = api_tunnel.Tunnel(send=self._bt_send)   # PhoneApi over Bluetooth
        self.pc_files = PcFiles(log=log, send=self._bt_send, policy=self.remote.policy,
                                send_files=self.send_files, expect_upload=self._expect_upload)
        self.internet = remote_access.RemoteAccess(log, lambda: self.node.me.port)
        self.internet.on_change = self._routes_changed
        self.internet.on_left = self._internet_left
        threading.Thread(target=self._idle_watch, name="p2p-idle", daemon=True).start()
        threading.Thread(target=self._watch_image_clipboard, name="image-clipboard", daemon=True).start()
        threading.Thread(target=self._watch_text_clipboard, name="text-clipboard", daemon=True).start()
        threading.Thread(target=self._ping_loop, name="link-ping", daemon=True).start()
        threading.Thread(target=self._battery_loop, name="battery", daemon=True).start()
        threading.Thread(target=self._watch_ips, name="ip-watch", daemon=True).start()

    def _touch(self):
        self.last_activity = time.time()

    # ------------------------------------------------------------- internet --
    def start_internet(self, on_open, on_message, on_close):
        """The receiver handles the link like a Bluetooth one (needs self.lock free)."""
        self.internet.on_open, self.internet.on_message, self.internet.on_close = on_open, on_message, on_close
        self.internet.start()
        self.internet.supervise()

    def _nearby(self):
        """A phone is connected over Bluetooth (call with the lock held)."""
        return any(link is not None and not getattr(link, "internet", False)
                   for link in (self.bt, *self.bt_links.values(), *self.live_links))

    def invite(self, link):
        """Give the phone its key for the Wi-Fi link and for internet access. Only over
        Bluetooth, and only once the phone is authenticated (the receiver's call)."""
        phone_id = getattr(link, "phone_id", None)
        if (not self.internet or not phone_id or not getattr(link, "trusted", False)
                or getattr(link, "internet", False)):
            return
        if not sessions.supports(getattr(link, "hello", None), "remote_access"):
            return
        try:
            message = self.internet.invitation(phone_id, link.name, getattr(link, "address", None))
            link.send(message)
        except OSError:
            return
        if message["enabled"]:
            self.internet.update_rooms()

    def _routes_changed(self):
        self.node.me.link = self.internet.lan_port
        self._invite_all()

    def _invite_all(self):
        with self.lock:
            links = [d.get("link") for d in self.phone_devices.values() if d.get("link")]
        for link in links:
            self.invite(link)

    # ------------------------------------------------------------ bluetooth --
    def bt_attached(self, link):
        link.monitor = quality.LinkMonitor()
        with self.lock:
            if not getattr(link, "internet", False):   # that isn't being back at the computer
                self.connection_epoch += 1
            self.bt = link
            self.bt_links[id(link)] = link
            self.live_links = [*self.live_links, link]
        self.remote.phone_name = link.name
        self._update_stay_awake()
        # Tell the phone who we are and where to find us for file transfers.
        self._send_hello(link)

    def _send_hello(self, link, ips=None):
        try:
            link.send({"type": "pc_hello", "protocol": sessions.PROTOCOL_VERSION,
                       "auth": "hmac-sha256", "fingerprint": self.node.me.fingerprint,
                       "port": self.node.me.port, "alias": self.node.me.alias,
                       "capabilities": list(PC_CAPABILITIES), **desktop_session.system(),
                       "ips": ips if ips is not None else local_ips(), "wake": wake.for_phone()})
        except OSError:
            pass

    def _watch_ips(self):
        """Joining another Wi-Fi (the phone's hotspot, say) after Bluetooth connected
        changes this computer's address. Tell the phones the new one, or the screen
        and files look for us at the old address and fall back to Wi-Fi Direct."""
        last = sorted(local_ips())
        looked = None
        while True:
            time.sleep(3)
            now = sorted(local_ips())
            with self.lock:
                phones = dict(self.phone_devices)
            if phones and now == last and looked != (now, set(phones)):   # settled: is this a phone's hotspot?
                looked = (now, set(phones))
                self._learn_hotspot(phones)
            if now == last:
                continue
            last = now
            with self.lock:
                links = list({id(l): l for l in self.bt_links.values()}.values())
            if links:
                self.log(f"Network changed ({', '.join(now) or 'no address'}): telling the phone")
            for link in links:
                self._send_hello(link, now)
            self._keep_wakeable()

    def _keep_wakeable(self):
        """"Wake from the phone" is on: also on the network this computer has just joined."""
        if not load_settings().get("wake_from_phone"):
            return
        try:
            if wake.switch(True):
                self.log("Wake from the phone: on for this network from its next connection")
        except RuntimeError as error:
            self.log(f"Wake from the phone: {error}")

    def _learn_hotspot(self, phones):
        def answers(device, gateway):
            peer = device.get("fingerprint") and self.node.find(
                device["fingerprint"], [f"{gateway}:{device.get('port') or PORT}"])
            return bool(peer) and peer.ip == gateway
        try:
            self.hotspot.learn(phones, answers)
        except (OSError, subprocess.SubprocessError) as error:
            self.log(f"Looking for the phone's hotspot: {error}")

    def bt_detached(self, link):
        with self.lock:
            phone_id = getattr(link, "phone_id", None)
            device_removed = False
            self.live_links = [l for l in self.live_links if l is not link]
            link_key = phone_id or id(link)
            in_use = self.bt_links.get(link_key) is link
            if self.bt_links.get(link_key) is link:
                self.bt_links.pop(link_key, None)
            # The phone can be here twice (Bluetooth and internet, while it switches):
            # go on with its other link, or it could reach us but not we it.
            spare = self._other_link(phone_id) if phone_id and in_use else None
            if not spare and phone_id and self.phone_devices.get(phone_id, {}).get("link") is link:
                self.phone_devices.pop(phone_id, None)
                self.phone_status.pop(phone_id, None)
                device_removed = True
                if self.selected_phone == phone_id:
                    self.selected_phone = None
                if self.phone.get("id") == phone_id:
                    self.phone = next(reversed(self.phone_devices.values()), {})
            if spare:
                self._use_link(spare)
            if self.bt is link:
                self.bt = next(iter(self.bt_links.values()), None)
            alone = not self.bt_links
            if not getattr(link, "internet", False) and not self._nearby():
                self.connection_epoch += 1
                epoch = self.connection_epoch
            else:
                epoch = None
        self._update_stay_awake()
        if phone_id and device_removed:
            self.calls.end_phone(phone_id)
        self.tunnel.fail_all(phone_id if device_removed else None)
        if alone:
            self.calls.end_all()
        if epoch is None:
            return
        if load_settings().get("lock_on_disconnect"):
            threading.Thread(target=self._lock_after_disconnect, args=(epoch,),
                             name="walk-away-lock", daemon=True).start()

    def _other_link(self, phone_id):
        """Another open link to this phone, Bluetooth first (call with the lock held)."""
        links = [l for l in self.live_links if getattr(l, "phone_id", None) == phone_id]
        return min(reversed(links), key=lambda l: bool(getattr(l, "internet", False)), default=None)

    def _use_link(self, link):
        """Send to this link's phone over it from now on (call with the lock held)."""
        self.bt_links.pop(id(link), None)
        self.phone_devices[link.phone_id] = self.phone = link.device
        self.bt_links[link.phone_id] = self.bt = link

    def _update_stay_awake(self):
        """No idle suspend while a phone is connected (setting), so it can still
        reach, and unlock, the computer after the screen locks."""
        def wanted():
            with self.lock:
                connected = self._nearby()
            return connected and bool(load_settings().get("stay_awake_with_phone", False))
        threading.Thread(target=self.stay_awake.update, args=(wanted,), name="stay-awake", daemon=True).start()

    def _internet_left(self):
        """The phone stopped using this computer over the internet and isn't nearby:
        now the walk-away lock applies (after a minute, in case it only lost signal)."""
        with self.lock:
            if self._nearby():
                return
            epoch = self.connection_epoch
        if load_settings().get("lock_on_disconnect"):
            threading.Thread(target=self._lock_after_disconnect, args=(epoch, INTERNET_LOCK_AFTER_S),
                             name="walk-away-lock", daemon=True).start()

    def _lock_after_disconnect(self, epoch, wait=5):
        time.sleep(wait)
        with self.lock:
            if self._nearby() or self.connection_epoch != epoch:
                return
        if self.internet and self.internet.in_use():
            return   # in use from afar: _internet_left asks again when that ends
        try:
            screen_lock.lock()
        except Exception as error:  # noqa: BLE001 - GLib.Error or no graphical session
            self.log(f"Walk-away lock failed: {error}")

    # ------------------------------------------------------ link quality --
    def note_rx(self, link):
        """Any line from the phone proves the link is alive (called per message)."""
        monitor = getattr(link, "monitor", None)
        if monitor is not None:
            monitor.received()

    def _ping_loop(self):
        """Measure each phone's round trip. Phones whose app has no "ping"
        capability are left alone and reported as not measured."""
        while True:
            time.sleep(quality.PING_INTERVAL_S)
            with self.lock:
                links = [d.get("link") for d in self.phone_devices.values() if d.get("link")]
            for link in links:
                monitor = getattr(link, "monitor", None)
                if monitor is None or not monitor.supports_ping_capability:
                    continue
                try:
                    link.send(monitor.next_ping())
                except OSError:
                    pass

    def phone_names(self):
        with self.lock:
            return [str(d.get("alias") or "Phone") for d in self.phone_devices.values()]

    def _phone_battery(self, msg, phone_id, name):
        """Say it here when the phone's battery is low or full (setting)."""
        event = self.phone_batteries.setdefault(phone_id, BatteryRule()).next(msg.get("battery"), bool(msg.get("charging")))
        if not event or not load_settings().get("battery_alerts", True):
            return
        if event == "low":
            self._notify(f"{name}: battery low", f"{msg['battery']}% left. Charge the phone.")
        else:
            self._notify(f"{name} is charged", "You can unplug it.")

    def _battery_loop(self):
        """Tell the phones when this computer's battery is low or full."""
        while True:
            time.sleep(60)
            try:
                self._tell_battery(self.remote._battery())
            except Exception as error:  # noqa: BLE001 - no battery service must not end the thread
                self.log(f"Battery: {error}")

    def _tell_battery(self, now):
        with self.lock:
            links = [d.get("link") for d in self.phone_devices.values() if d.get("link")]
        if not now or not links:
            return              # asked again once a phone is here
        event = self.own_battery.next(now["percent"], now["charging"])
        for link in links if event else ():
            try:
                link.send({"type": "pc_battery", "event": event, "percent": now["percent"]})
            except OSError:
                pass

    def _alias_for(self, phone):
        with self.lock:
            device = self.phone_devices.get(str(phone or ""))
            return device.get("alias") if device else None

    def _link_report(self, link, address):
        monitor = getattr(link, "monitor", None)
        if monitor is None:
            return {}
        snapshot = monitor.snapshot()
        drops = 0
        if self.ledger is not None and address:
            try:
                drops = quality.drops_since(self.ledger.events(limit=200, address=address),
                                            address, time.time() - 3600)
            except (OSError, ValueError):
                drops = 0
        snapshot["drops_last_hour"] = drops
        snapshot["quality"] = quality.score(snapshot, drops)
        return snapshot

    def on_phone_hello(self, msg, link=None):
        """The phone's hello carries its identity, capabilities and transfer details."""
        hello = sessions.describe_hello(msg)
        if link is not None:
            link.hello = hello
            monitor = getattr(link, "monitor", None)
            if monitor is not None:
                capable = "ping" in (hello.get("capabilities") or [])
                monitor.supports_ping_capability = capable
                if not capable:
                    monitor.supports_ping = False
        if msg.get("fingerprint"):
            alias = arrival.device_name(msg.get("phone"))
            model = arrival.device_name(msg.get("model"), alias)
            address = getattr(link, "address", None) if link is not None else None
            if address:
                tail = f" ({address[-5:].replace(':', '')})"
                alias, model = alias + tail, model + tail
            phone_id = str(msg["fingerprint"])
            device = {"id": phone_id, "fingerprint": phone_id,
                      "port": int(msg.get("port") or PORT),
                      "ips": msg.get("ips") or [], "alias": alias, "link": link,
                      "model": model,     # stays the same when the phone is renamed (photo backup)
                      "address": address, "hello": hello}
            with self.lock:
                if link is None:
                    self.phone_devices[phone_id] = self.phone = device
                else:
                    link.phone_id = phone_id
                    link.name = alias
                    link.device = device
                    self._use_link(link)
            return phone_id
        return None

    def _bt_send(self, obj, phone=None):
        bt = self.bt
        if phone:
            with self.lock:
                device = self.phone_devices.get(str(phone))
                if device is None:
                    device = next((d for d in self.phone_devices.values()
                                   if d.get("alias") == phone), None)
                bt = self.bt_links.get(device["id"]) if device else None
        if not bt:
            return False
        try:
            bt.send(obj)
            return True
        except OSError:
            return False

    def on_bt_message(self, msg, phone, link=None):
        t = msg.get("type")
        phone_id = getattr(link, "phone_id", None)
        if t == "feature_setting":
            name = msg.get("name")
            if name == "lock_on_disconnect":
                try:
                    set_lock_on_disconnect(msg.get("enabled"))
                    self.log(f"Lock PC on disconnect {'enabled' if msg['enabled'] else 'disabled'} by {phone}")
                except (OSError, ValueError) as error:
                    self.log(f"Couldn't save lock-on-disconnect setting from {phone}: {error}")
        elif t == "input":
            self.remote.on_input(msg, phone_id)
        elif t == "remote":
            self.remote.on_command(msg, phone_id)
        elif t == "terminal":
            self.terminals.handle(msg, phone_id or phone)
        elif t == "phone_api_reply":
            self.tunnel.on_reply(msg)
        elif t == "pc_files":
            self.pc_files.handle(msg, phone_id or phone)
        elif t in ("p2p_hosted", "p2p_host_failed"):
            hosted = self.hosted
            if hosted:
                hosted["info"] = msg
                hosted["event"].set()
        elif t == "api_key":
            with self.lock:
                device = self.phone_devices.get(phone_id or "")
                if device is not None:
                    device["api"] = {"key": str(msg.get("key") or ""),
                                     "port": int(msg.get("port") or PORT),
                                     "ips": msg.get("ips") or [], "at": time.time()}
                    waiter = device.pop("api_waiter", None)
                else:
                    waiter = None
            if waiter is not None:
                waiter.set()
        elif t == "pong":
            monitor = getattr(link, "monitor", None)
            if monitor is not None:
                monitor.pong(msg)
        elif t == "call":
            self.calls.on_call(msg, phone_id or phone)
        elif t == "call_result":
            self.calls.on_result(msg, phone_id or phone)
        elif t == "call_log":
            self.calls.on_log(msg, phone_id or phone)
        elif t == "p2p_request":
            self.log(f"{phone} asks for Wi-Fi Direct ({msg.get('reason', '?')})")
            # Asked for by the person on the phone (Send files): always try again.
            force = msg.get("reason") == "files"
            threading.Thread(target=self._offer, args=(phone_id, force), daemon=True).start()
        elif t == "clipboard":
            text = msg.get("text")
            self._clipboard_from_phone(text if isinstance(text, str) else "", phone, msg.get("sensitive") is True)
        elif t == "clipboard_image":
            self._clipboard_image_from_phone(msg, phone)
        elif t == "open_url":
            self._open_from_phone(msg.get("url"), phone, link)
        elif t == "clip_history":
            threading.Thread(target=self._clip_history, args=(msg, link), name="clip-history", daemon=True).start()
        elif t == "transfer_pause":
            # the phone paused or resumed: hold our sending too (no echo back)
            self._set_paused(bool(msg.get("paused")), tell_phone=False)
        elif t == "p2p_failed":
            self.log(f"Phone couldn't join Wi-Fi Direct: {msg.get('error')}")
        elif t == "phone_status":
            with self.lock:
                hotspot = msg.get("hotspot")
                if hotspot is None and not msg.get("disabled"):   # the phone doesn't say: what we last heard
                    hotspot = self.phone_status.get(phone_id or phone, {}).get("hotspot")
                self.phone_status[phone_id or phone] = {
                    "phone": phone,
                    "battery": msg.get("battery"),
                    "charging": bool(msg.get("charging")),
                    "signal": msg.get("signal"),
                    "hotspot": hotspot,
                    "at": time.time(),
                }
            if msg.get("hotspot"):
                self.hotspot.is_on(phone_id or phone)
            self._phone_battery(msg, phone_id or phone, phone)
        elif t == "ring_state":
            if not msg.get("on"):
                self.ringing.ended(phone_id or phone)
                if msg.get("error"):
                    self._notify("The phone didn't ring", str(msg["error"])[:300])
        elif t == "hotspot_result":
            self._hotspot_result(msg, phone_id or phone)

    # ------------------------------------------------------- public actions --
    def send_files(self, paths, phone=None, open_there=False):
        files = [os.path.abspath(p) for p in paths if os.path.isfile(p)]
        if not files:
            raise RuntimeError("No files to send")
        target = self._device(phone)
        if not target:
            raise RuntimeError("Connect a phone first")
        with self.lock:
            if self.sending == 0:
                self.cancel_requested.clear()
            self.sending += 1
        try:
            threading.Thread(target=self._send_files, args=(files, target, open_there), name="send-files",
                             daemon=True).start()
        except RuntimeError:
            with self.lock:
                self.sending -= 1
            raise
        return len(files)

    def _expect_upload(self, phone, folder):
        """The phone's next send lands in ``folder`` (asked from its Computer files screen)."""
        device = self._device(phone)
        if not device or not device.get("fingerprint"):
            return False
        self.node.expect_upload(device["fingerprint"], folder)
        return True

    def _device(self, phone=None):
        with self.lock:
            if phone:
                device = self.phone_devices.get(str(phone))
                if device:
                    return device
                return next((d for d in self.phone_devices.values()
                             if d.get("alias") == phone), None)
            if self.selected_phone:
                device = self.phone_devices.get(self.selected_phone)
                if device:
                    return device
            return self.phone

    def disconnect_phone(self, phone=None):
        device = self._device(phone)
        if not device:
            return False
        link = device.get("link")
        if not link:
            return False
        link.disconnect()
        return True

    def forget_phone(self, phone=None):
        device = self._device(phone)
        if not device:
            return False
        link = device.get("link")
        address = getattr(link, "address", None)
        if address:
            trust_path = os.path.expanduser("~/.local/share/phone-notify/trusted.json")
            trusted = load_trusted(trust_path)
            trusted.pop(address.upper(), None)
            save_trusted(trust_path, trusted)
        if self.internet:
            self.internet.forget(device.get("id"), address)
        if link:
            link.disconnect()
        return True

    def reconnect_phone(self, phone=None):
        """Ask the phone to drop and re-establish the link, so a real reconnect is
        exercised instead of assumed."""
        device = self._device(phone)
        if not device:
            raise RuntimeError("Connect a phone first")
        link = device.get("link")
        if not link:
            raise RuntimeError("No Bluetooth link to that phone")
        if not self._bt_send({"type": "session_reconnect"}, phone):
            raise RuntimeError("Phone is not connected")
        self.record_event(getattr(link, "address", None), device.get("alias"),
                          "reconnect_requested", "asked the phone to reconnect")
        threading.Timer(0.6, link.disconnect).start()
        return True

    # ------------------------------------------------ infinite collaboration --
    def collab_status(self):
        proc = getattr(self, "collab_proc", None)
        running = proc is not None and proc.poll() is None
        return {"running": running, "phone": getattr(self, "collab_phone", None) if running else None}

    def collab_enter(self, phone=None, entry_y=None):
        """Mouse and keyboard to the phone (collab_window.py); a second call ends it."""
        proc = getattr(self, "collab_proc", None)
        if proc is not None and proc.poll() is None:
            proc.terminate()
            return {"stopped": True}
        device = self._device(phone)
        if not device:
            raise RuntimeError("Connect a phone first")
        side = (load_settings().get("collab") or {}).get("side", "right")
        script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "collab_window.py")
        command = [sys.executable, script, device.get("alias") or "Phone", side]
        if entry_y is not None:
            command.append(str(float(entry_y)))
        proc = subprocess.Popen(command, stdout=subprocess.PIPE, start_new_session=True)
        self.collab_proc, self.collab_phone = proc, device["id"]
        self._bt_send({"type": "collab_start"}, device["id"])
        self.log(f"Mouse and keyboard now control {device.get('alias')}")

        def relay():
            for line in proc.stdout:
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(event, dict) or not isinstance(event.get("e"), str):
                    continue
                if event["e"] == "exit":
                    break
                if event["e"] == "files":
                    try:
                        self.send_files([p for p in event.get("paths") or [] if isinstance(p, str)],
                                        device["id"])
                    except RuntimeError as error:
                        self.log(f"Shared mouse: couldn't send files: {error}")
                    continue
                self._bt_send({**event, "type": "phone_input"}, device["id"])
            if proc.poll() is None:
                proc.terminate()
            self._bt_send({"type": "phone_input", "e": "cursor_hide"}, device["id"])
            self._bt_send({"type": "collab_stop"}, device["id"])
            self.log("Mouse and keyboard are back on the computer")

        threading.Thread(target=relay, name="collab", daemon=True).start()
        return {"started": True}

    def phone_api(self, phone=None, refresh=False, timeout=6, allow_tunnel=False, wifi_direct=False):
        """Where and how to reach the phone's own data API (PhoneApi.java).

        The key comes from the phone over the authenticated Bluetooth link. The
        address is the phone's transfer server on the same Wi-Fi. Without one:

        * ``wifi_direct`` (a file the person asked to download or upload):
          start Wi-Fi Direct and answer with the phone's address on it;
        * ``allow_tunnel`` (browsing: lists, thumbnails, calendar): answer
          {"tunnel": True}, and requests go over Bluetooth (api_tunnel), so this
          computer stays on its own Wi-Fi.

        Background work (sync, photo backup) asks with neither, and fails when
        there is no shared Wi-Fi, as before."""
        device = self._device(phone)
        if not device:
            raise RuntimeError("Connect a phone first")
        api = device.get("api")
        if refresh or not api or not api.get("key"):
            waiter = threading.Event()
            with self.lock:
                device["api_waiter"] = waiter
            if not self._bt_send({"type": "api_key_request"}, device["id"]):
                raise RuntimeError("Phone is not connected")
            if not waiter.wait(timeout):
                # usually PhoneLink on the phone was just (re)starting: ask once more
                self._bt_send({"type": "api_key_request"}, device["id"])
                if not waiter.wait(timeout):
                    raise RuntimeError("The phone didn't answer yet. Open PhoneLink on the phone "
                                       "or try again in a moment")
            api = device.get("api") or {}
        settings = load_settings()
        force_tunnel = allow_tunnel and not wifi_direct and bool(settings.get("phone_api_force_tunnel"))
        peer = None
        if not force_tunnel:
            peer = device.get("api_peer")
            if refresh or not peer or time.time() - peer[2] > 120:
                peer = None
                # "Not on this Wi-Fi" is remembered for a while: Gallery asks dozens of
                # times, and every look costs a second and a half.
                if refresh or time.time() - device.get("api_no_lan", 0) > 45:
                    found = self._reach_phone(device, wifi_direct=False)
                    if found:
                        peer = (found.ip, found.port, time.time())
                        device["api_peer"] = peer
                        device.pop("api_no_lan", None)
                    else:
                        device.pop("api_peer", None)
                        device["api_no_lan"] = time.time()
        via = "wifi"
        if not peer:
            p2p = device.get("api_p2p")
            if p2p and self.p2p_up and not force_tunnel:
                peer, via = p2p, "wifi_direct"     # the group is up anyway: use it
            elif wifi_direct:
                found = self._reach_phone(device, wifi_direct=True)
                if not found:
                    raise RuntimeError(OFF_NETWORK)
                peer, via = (found.ip, found.port, time.time()), "wifi_direct"
                device["api_p2p"] = peer
                self.log(f"Phone files over Wi-Fi Direct at {found.ip}")
            elif allow_tunnel:
                self._touch()
                return {"tunnel": True, "key": api["key"], "phone": device["id"], "via": "bluetooth"}
            else:
                raise RuntimeError("The phone isn't on this computer's Wi-Fi")
        self._touch()
        return {"base": f"http://{peer[0]}:{peer[1]}{API}/phone/", "key": api["key"],
                "phone": device["id"], "via": via}

    def phone_api_tunnel(self, phone, method, route, params=None, body=b"", timeout=30):
        """One PhoneApi request over Bluetooth; the phone's raw HTTP response."""
        device = self._device(phone)
        if not device:
            raise RuntimeError("Connect a phone first")
        self._touch()
        return self.tunnel.call(device["id"], method, route, params, body, timeout=timeout)

    def select_phone(self, phone):
        with self.lock:
            if phone and str(phone) not in self.phone_devices:
                raise ValueError("That phone isn't connected")
            self.selected_phone = str(phone) if phone else None

    def _send_files(self, files, device, open_there=False):
        try:
            peer = self._reach_phone(device)
            if not peer:
                self._notify("Files not sent", OFF_NETWORK)
                return
            deadline = time.time() + 90
            while True:
                try:
                    sent = self.node.send(peer, files, self.cancel_requested.is_set, open_there)
                    break
                except OSError as e:
                    # the phone is busy with (or asking about) another transfer: wait our turn
                    if "HTTP 409" not in str(e) or time.time() > deadline:
                        raise
                    time.sleep(3)
            if sent:
                self._notify("Sent to phone", sent[0] if len(sent) == 1 else f"{len(sent)} files")
        except (OSError, RuntimeError, ValueError, KeyError) as e:
            self.log(f"Sending failed: {e}")
            self._notify("Files not sent", str(e))
        finally:
            with self.lock:
                self.sending -= 1
            self._touch()

    def _reach_phone(self, device=None, wifi_direct=True):
        """The phone's transfer server: on the same Wi-Fi if possible, else (when asked) over Wi-Fi Direct."""
        device = device or self.phone
        if not device:
            return None
        lan = getattr(device.get("link"), "lan", False)      # there without Bluetooth: no Wi-Fi Direct
        if getattr(device.get("link"), "internet", False) and not lan:
            # Background sync asks without wifi_direct: not over someone's mobile data.
            return self.internet.peer(device["id"]) if wifi_direct else None
        fp = device["fingerprint"]
        addrs = [f"{ip}:{device['port']}" for ip in device.get("ips", [])]
        peer = self.node.find(fp, addrs, timeout=0)
        if peer:
            self.log(f"Phone reachable at {peer.ip} (same network)")
            return peer
        self.node.announce()  # maybe it's on our Wi-Fi under a new address
        peer = self.node.find(fp, timeout=1.5)
        if peer:
            return peer
        if not wifi_direct or lan:
            return None
        # No shared network: Wi-Fi Direct. The phone registers with us once it has joined.
        # If it can't start, give up now instead of waiting the full search time.
        if not self._offer(device.get("id")):
            return None
        return self.node.find(fp, timeout=FIND_TIMEOUT_S)

    def send_clipboard(self, text, phone=None):
        text = (text or "")[:MAX_CLIPBOARD]
        if not text.strip():
            return False
        rtext, rtime = self.remote_clip
        if text == rtext and time.time() - rtime < 15:
            return False  # it just came from the phone: don't bounce it back
        return self._bt_send({"type": "clipboard", "text": text}, phone)

    def clipboard_from_pc(self, text):
        """The desktop clipboard changed (reported by the GNOME extension or _watch_text_clipboard).

        Sent to every connected phone only when automatic sync is on, and never
        when it looks like a secret and the filter is on."""
        text = str(text or "")[:MAX_CLIPBOARD]
        if not text.strip():
            return {"sent": False, "reason": "empty"}
        settings = load_settings()
        if not settings.get("clipboard_auto_sync"):
            return {"sent": False, "reason": "automatic sync is off"}
        last, at = self.remote_clip
        if text == last and time.time() - at < 30:
            return {"sent": False, "reason": "it came from the phone"}
        if settings.get("clipboard_filter_sensitive", True):
            reason = clipboard_filter.sensitive_reason(text)
            if reason:
                self.log(f"Not syncing the clipboard: it looks like {reason}")
                return {"sent": False, "reason": f"looks like {reason}"}
        with self.lock:
            phones = [d["id"] for d in self.phone_devices.values()]
        sent = sum(1 for phone in phones if self._bt_send({"type": "clipboard", "text": text}, phone))
        if sent:
            try:
                hub.record_clipboard(text, "PC")
            except Exception as error:  # noqa: BLE001
                self.log(f"Clipboard history: {error}")
        return {"sent": bool(sent), "phones": sent}

    def send_clipboard_image(self, image, mime, phone=None):
        if not isinstance(image, bytes) or not image or len(image) > MAX_CLIPBOARD_IMAGE:
            raise ValueError(f"Image clipboard is limited to {MAX_CLIPBOARD_IMAGE // 1000} KB")
        if mime not in ("image/png", "image/jpeg", "image/webp"):
            raise ValueError("Unsupported clipboard image format")
        device = self._device(phone)
        if not device:
            raise RuntimeError("Connect a phone first")
        return self._bt_send({"type": "clipboard_image", "mime": mime,
                              "data": base64.b64encode(image).decode("ascii")}, device["id"])

    def status(self):
        phones = []
        with self.lock:
            devices = list(self.phone_devices.values())
        mirrors = self.remote.mirror_status()
        cameras = self.remote.cameras.status()
        for device in devices:
            hello = device.get("hello") or {}
            link = device.get("link")
            address = device.get("address") or getattr(link, "address", None)
            phones.append({
                "link": self._link_report(link, address),
                "route": getattr(link, "route", "bluetooth"),
                "mirror": mirrors.get(device["id"]),
                "camera": cameras.get(device["id"]),
                "id": device["id"], "name": device["alias"],
                "status": {**self.phone_status.get(device["id"], {}),
                           "hotspot_failed_at": self.hotspot_failed.get(device["id"])},
                "ringing": self.ringing.active(device["id"]),
                "address": device.get("address") or getattr(link, "address", None),
                "session": {"mode": getattr(link, "auth_mode", "address"),
                            "address": device.get("address") or getattr(link, "address", None),
                            "app": hello.get("app"), "protocol": hello.get("protocol"),
                            "android": hello.get("android"),
                            "capabilities": hello.get("capabilities") or []},
                "capabilities": hello.get("capabilities") or [],
            })
        return {"ok": True, "phone": self.bt.name if self.bt else None, "wifi_direct": self.p2p_up,
                "transfer_port": self.node.me.port, "transfers": self.node.busy, "progress": self.progress(),
                "phone_status": self.phone_status, "phones": phones,
                "mirrors": mirrors, "cameras": cameras, "extension": self.remote.extension_status(),
                "collab": self.collab_status(), "remote": self.remote.remote_status(),
                "internet": self.internet.status() if self.internet else None,
                "mdns": self.discovery_status}

    def ring_phone(self, phone=None):
        device = self._device(phone)
        if not device or not self._bt_send({"type": "ring"}, device["id"]):
            raise RuntimeError("Phone is not connected")
        self.ringing.started(device["id"], device.get("alias") or "Your phone")

    def set_hotspot(self, on=None, phone=None):
        """Ask the phone to turn its mobile hotspot on or off (None: the other way round)."""
        device = self._device(phone)
        if not device:
            raise RuntimeError("Phone is not connected")
        if "hotspot" not in ((device.get("hello") or {}).get("capabilities") or []):
            raise RuntimeError("Update the PhoneLink app on the phone to use this")
        if on is None:
            on = not self.phone_status.get(device["id"], {}).get("hotspot")
        address = getattr(device.get("link"), "address", None)
        watch = self.hotspot.expect if on else self.hotspot.expect_off
        watch(device["id"], lambda: bluetooth_name(address))
        if not self._bt_send({"type": "hotspot", "on": bool(on)}, device["id"]):
            self.hotspot.cancel()
            raise RuntimeError("Phone is not connected")
        return bool(on)

    def _hotspot_seen(self, phone, on):
        """The phone reports its hotspot once a minute; this computer's own Wi-Fi knows sooner."""
        with self.lock:
            if phone in self.phone_devices:
                self.phone_status.setdefault(phone, {})["hotspot"] = on

    def _hotspot_result(self, msg, phone):
        with self.lock:
            if "on" in msg:
                self.phone_status.setdefault(phone, {})["hotspot"] = bool(msg["on"])
        if not msg.get("ok"):
            error = str(msg.get("error") or "The phone couldn't switch its hotspot")[:300]
            self.hotspot_failed[phone] = time.time()
            self.log(f"Hotspot: {error}")
            self._notify("Phone hotspot", error)
            return
        self.log(f"Phone hotspot is {'on' if msg.get('on') else 'off'}")
        if msg.get("on"):
            self.hotspot.is_on(phone)

    def stop_phone_ringing(self, phone=None):
        device = self._device(phone)
        if not device or not self._bt_send({"type": "ring_stop"}, device["id"]):
            raise RuntimeError("Phone is not connected")
        self.ringing.ended(device["id"])

    def _set_paused(self, paused, tell_phone=True):
        """Pause/resume the transfer between phone and computer, on both sides."""
        if paused:
            self.node.paused.set()
        else:
            self.node.paused.clear()
        self.log("Transfer paused" if paused else "Transfer resumed")
        if tell_phone:
            self._bt_send({"type": "transfer_pause", "paused": bool(paused)})
        self._touch()

    def cancel_transfer(self):
        self.cancel_requested.set()
        incoming = self.node.cancel_incoming()
        remote = self._bt_send({"type": "transfer_cancel"})
        if not incoming and not remote and not self.sending:
            raise RuntimeError("No active transfer")

    # ------------------------------------------------------------ progress --
    def progress(self):
        """The batch moving now, with speed, for the transfer window (None when idle)."""
        p = self.node.progress
        if not p:
            return None
        if p["finished"] and time.time() - p.get("ended", 0) > 3:
            return None
        secs = max(0.001, (p.get("ended") or time.time()) - p["started"])
        mbit = p["done"] * 8 / secs / 1e6
        left = (p["total"] - p["done"]) * 8 / 1e6 / mbit if mbit > 0.1 else None
        return {**p, "peer": self.phone.get("alias") or p["peer"], "paused": self.node.paused.is_set(),
                "speed": f"{mbit:.0f} Mbit/s" if mbit >= 10 else f"{mbit:.1f} Mbit/s",
                "seconds_left": round(left) if left is not None else None}

    # --------------------------------------------------------- Wi-Fi Direct --
    def _offer(self, phone=None, force=False):
        """Get onto a Wi-Fi Direct link with the phone.

        Phones that can host (capability "p2p_host") start the group and this
        computer joins it; older ones are invited to the computer's own group.
        False when it can't be done (or failed recently): the phone is then told
        right away instead of waiting.
        """
        with self.lock:
            bt = self.bt_links.get(str(phone)) if phone else self.bt
            if not bt:
                return False
            if time.time() - self.offered_at < 10:
                return True  # an offer is already on its way
            recently_failed = not force and time.time() - self.p2p_failed_at < self.p2p_cooldown
            if not recently_failed:
                self.offered_at = time.time()
            device = self._device(phone)
        if recently_failed:
            self.log("Wi-Fi Direct failed recently; not retrying yet")
            self._p2p_unavailable(bt)
            return False
        hello = (device or {}).get("hello") or {}
        if "p2p_host" in (hello.get("capabilities") or []):
            return self._join_phone_group(bt, device)
        try:
            info = helper("up")
        except (RuntimeError, OSError, ValueError) as e:
            self.log(f"Wi-Fi Direct: {e}")
            self.p2p_failed_at, self.p2p_cooldown = time.time(), P2P_RETRY_AFTER_S
            self._p2p_unavailable(bt)
            return False
        self.p2p_up, self.p2p_mode = True, "computer"
        self._touch()
        self.node.join_all()  # discovery on the new link too
        try:
            bt.send({"type": "p2p_offer", "ssid": info["ssid"], "passphrase": info["passphrase"],
                     "freq": info.get("freq", 0), "ip": info["ip"], "port": self.node.me.port,
                     "fingerprint": self.node.me.fingerprint})
            self.log(f"Invited the phone to Wi-Fi Direct '{info['ssid']}'")
        except OSError as e:
            self.log(f"Couldn't send the invitation: {e}")
            return False
        return True

    def _ask_phone_to_host(self, bt, band):
        """The phone's group: {"ssid", "passphrase", "ip", "port", ...}; raises if it can't."""
        hosted = {"event": threading.Event(), "info": None}
        self.hosted = hosted
        try:
            bt.send({"type": "p2p_host_request", "band": band})
            if not hosted["event"].wait(HOST_WAIT_S):
                raise RuntimeError("The phone didn't start Wi-Fi Direct")
        finally:
            self.hosted = None
        info = hosted["info"] or {}
        if info.get("type") == "p2p_host_failed" or not info.get("ssid"):
            raise RuntimeError(info.get("error") or "The phone couldn't start Wi-Fi Direct")
        return info

    def _join_phone_group(self, bt, device):
        """ShareMe-style: the phone hosts a private group and this computer joins it."""
        fingerprint = device["fingerprint"]
        with self.p2p_lock:
            if self.p2p_mode == "phone" and self.phone_group.joined and self.node.find(fingerprint):
                self._touch()
                return True
            error = None
            started = time.time()
            # "auto" is 5 GHz where the phone can (faster); 2.4 GHz is the fallback every card can join.
            for band in (("auto", "2g") if self.phone_group.has_5ghz() else ("2g",)):
                if band != "auto" and time.time() - started > 50:
                    break  # the phone stops waiting at 110 s
                try:
                    info = self._ask_phone_to_host(bt, band)
                    self.log(f"The phone started Wi-Fi Direct '{info['ssid']}' ({info.get('freq', '?')} MHz)")
                    my_ip = self.phone_group.join(info["ssid"], info["passphrase"])
                except (RuntimeError, OSError, subprocess.SubprocessError) as e:
                    error = str(e)
                    self.log(f"Wi-Fi Direct ({band}): {error}")
                    try:
                        bt.send({"type": "p2p_close", "reason": "retry"})
                    except OSError:
                        pass
                    if "didn't start" in error or "couldn't start" in error.lower():
                        break  # the phone can't host at all: another band won't help
                    continue
                self.p2p_up, self.p2p_mode = True, "phone"
                self._touch()
                self.node.join_all()
                address = f"{info.get('ip') or '192.168.49.1'}:{int(info.get('port') or device['port'])}"
                peer = None
                for _try in range(10):  # its server answers once our address has settled
                    peer = self.node.find(fingerprint, [address])
                    if peer:
                        break
                    time.sleep(0.5)
                try:
                    bt.send({"type": "p2p_joined", "ip": my_ip, "port": self.node.me.port,
                             "fingerprint": self.node.me.fingerprint})
                except OSError:
                    pass
                if peer:
                    return True
                error = "Joined the phone's Wi-Fi Direct but couldn't reach PhoneLink on it"
                self.log(error)
                break
            self._close_phone_group(bt)  # back to our own Wi-Fi, once
            self.p2p_failed_at = time.time()
            quick = bool(error) and any(k in error.lower() for k in ("turn on the phone", "nearby", "didn't start"))
            self.p2p_cooldown = P2P_QUICK_RETRY_S if quick else P2P_RETRY_AFTER_S
            self._p2p_unavailable(bt, error)
            self._notify("Wi-Fi Direct didn't connect", error or OFF_NETWORK)
            return False

    def _close_phone_group(self, bt=None):
        """Leave the phone's group, ask the phone to close it, and go back to our Wi-Fi."""
        self.p2p_up, self.p2p_mode = False, None
        bt = bt or self.bt
        if bt:
            try:
                bt.send({"type": "p2p_close", "reason": "done"})
            except OSError:
                pass
        try:
            self.phone_group.leave()
        except (OSError, subprocess.SubprocessError) as e:
            self.log(f"Leaving Wi-Fi Direct: {e}")

    def _p2p_unavailable(self, bt, reason=None):
        """Tell the phone not to wait for Wi-Fi Direct, and what to do instead."""
        text = f"{reason}. {OFF_NETWORK_PHONE}" if reason else OFF_NETWORK_PHONE
        try:
            bt.send({"type": "p2p_unavailable", "reason": text})
        except OSError:
            pass

    def _idle_watch(self):
        while True:
            time.sleep(10)
            if not self.p2p_up:
                continue
            busy = self.node.busy or self.sending or self.node.session or self.remote.viewers
            if not busy and time.time() - self.last_activity > IDLE_CLOSE_S:
                self.log("Wi-Fi Direct idle: closing it")
                if self.p2p_mode == "phone":
                    with self.p2p_lock:
                        self._close_phone_group()
                    continue
                self.p2p_up, self.p2p_mode = False, None
                bt = self.bt
                if bt:
                    try:
                        bt.send({"type": "p2p_close", "reason": "idle"})
                    except OSError:
                        pass
                try:
                    helper("down")
                except (RuntimeError, OSError, ValueError):
                    pass

    # ------------------------------------------------------------ clipboard --
    def _clipboard_from_phone(self, text, phone, sensitive=False):
        text = text[:MAX_CLIPBOARD]
        if not text or not load_settings().get("clipboard_from_phone", True):
            return
        self.remote_clip = (text, time.time())
        self.log(f"Clipboard from {phone} ({len(text)} characters)")
        self.set_clipboard(text)
        try:
            hub.record_clipboard(text, f"Phone · {phone}", sensitive=sensitive)
        except Exception as error:  # noqa: BLE001 - history must never break the sync
            self.log(f"Clipboard history: {error}")

    def _clipboard_image_from_phone(self, msg, phone):
        if not pictures_from_phone(load_settings()):
            return
        mime = msg.get("mime")
        encoded = msg.get("data") or ""
        if not isinstance(encoded, str) or not isinstance(mime, str):
            return self.log(f"Ignoring invalid image clipboard from {phone}")
        if mime not in IMAGE_MIMES or not encoded or len(encoded) > MAX_CLIPBOARD_IMAGE * 4 // 3 + 8:
            self.log(f"Ignoring invalid image clipboard from {phone}")
            return
        try:
            data = base64.b64decode(encoded, validate=True)
        except (ValueError, binascii.Error) as error:
            self.log(f"Ignoring invalid image clipboard from {phone}: {error}")
            return
        if not data or len(data) > MAX_CLIPBOARD_IMAGE:
            self.log(f"Ignoring oversized image clipboard from {phone}")
            return
        signature = {"image/png": b"\x89PNG\r\n\x1a\n", "image/jpeg": b"\xff\xd8\xff",
                     "image/webp": b"RIFF"}
        if not data.startswith(signature[mime]) or (mime == "image/webp" and data[8:12] != b"WEBP"):
            self.log(f"Ignoring malformed image clipboard from {phone}")
            return
        digest = hashlib.sha256(data).hexdigest()
        self.remote_image = digest
        try:
            self.set_image_clipboard(data, mime)
        except (OSError, RuntimeError) as error:
            self.log(f"Couldn't set image clipboard from {phone}: {error}")

    def _answer(self, link, message):
        """Back to the phone that asked, whichever phone is selected."""
        if link is None:
            return
        try:
            link.send(message)
        except OSError:
            pass

    def _open_from_phone(self, url, phone, link):
        """"Continue on the computer": a web link, opened in this computer's browser."""
        try:
            if not self.remote.policy().get("links"):
                raise PermissionError("Opening links from the phone is turned off on the computer")
            open_url(url)
            self.log(f"Opened a link from {phone}")
            self._answer(link, {"type": "open_url_result", "ok": True})
        except (OSError, ValueError) as error:
            why = str(error) if isinstance(error, (ValueError, PermissionError)) else "The computer couldn't open it"
            self.log(f"A link from {phone} wasn't opened: {why}")
            self._answer(link, {"type": "open_url_result", "ok": False, "error": why})

    def _clip_history(self, msg, link):
        """The phone's "Clipboard history" page; it can also pin an item, nothing else."""
        reply = {"type": "clip_history_reply", "ok": True, "items": []}
        if not load_settings().get("clipboard_history_on_phone", True):
            reply.update(ok=False, error="The computer doesn't share its clipboard history "
                                         "(PhoneLink → Super Clipboard)")
            return self._answer(link, reply)
        try:
            if msg.get("action") == "pin":
                row = msg.get("id")
                if not isinstance(row, int) or isinstance(row, bool) or not self._pin(row, msg.get("pinned") is True):
                    reply["error"] = "That entry is gone"
            reply["items"] = hub.clipboard_page()
        except Exception as error:  # noqa: BLE001 - a damaged database must not end the link
            self.log(f"Clipboard history: {error}")
            reply.update(ok=False, error="The computer couldn't read its clipboard history")
        self._answer(link, reply)

    @staticmethod
    def _pin(row, pinned):
        import sqlite3
        database = sqlite3.connect(hub.WORKSPACE_DB, timeout=5)
        try:
            hub.ensure_clipboard_schema(database)
            return hub.pin_clipboard(database, row, pinned)
        except OverflowError:       # not a number SQLite has rows for
            return False
        finally:
            database.close()

    def _open_arrived(self, path, fingerprint):
        """A file came with "open": show it, if that was turned on here for this device."""
        device = self._device(fingerprint) if fingerprint else None
        if not device or hub.device_key(device) not in (load_settings().get("open_on_arrival") or []):
            return False
        if not arrival.may_open(path):
            self.log(f"Not opening {os.path.basename(path)} by itself: only pictures and PDFs do")
            return False
        subprocess.Popen(["xdg-open", path], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
        return True

    def continue_on_phone(self, text=None, phone=None):
        """"Continue on phone": the given text (a selection), else whatever is on the clipboard:
        files, a picture, a link or text. Says what was sent."""
        if not self._device(phone):
            raise RuntimeError("Connect a phone first")
        if text is None:
            paths = _clipboard_files()
            if paths:
                self.send_files(paths, phone, open_there=True)
                return "file" if len(paths) == 1 else f"{len(paths)} files"
            try:
                mime, image = _read_clipboard_image()
            except (OSError, subprocess.SubprocessError, RuntimeError):
                mime, image = "", b""
            if image:
                if len(image) > MAX_CLIPBOARD_IMAGE:
                    raise RuntimeError("That picture is too big for the clipboard. Save it and send it as a file.")
                self.send_clipboard_image(image, mime, phone)
                return "picture"
            text, error = hub.clip_read()
            if error and not text:
                raise RuntimeError(error)
        text = str(text or "")[:MAX_CLIPBOARD]
        if not text.strip():
            raise RuntimeError("Nothing to continue: copy a link, text, a picture or files first")
        url = only_link(text)
        message = {"type": "open_url", "url": url} if url else {"type": "clipboard", "text": text}
        if not self._bt_send(message, phone):
            raise RuntimeError("Phone is not connected")
        try:
            hub.record_handoff("url" if url else "text", url or text)
        except Exception as error:  # noqa: BLE001 - history must never break it
            self.log(f"Handoff history: {error}")
        return "link" if url else "text"

    def set_image_clipboard(self, data, mime):
        if not _clipboard_image_supported():
            raise RuntimeError("Image clipboard needs wl-copy or xclip")
        if desktop_session.x11_clipboard():
            result = subprocess.run(["xclip", "-selection", "clipboard", "-t", mime, "-i"],
                                    input=data, capture_output=True, timeout=5)
        else:
            # wl-copy stays behind to serve the picture and would keep a pipe open
            result = subprocess.run(["wl-copy", "--type", mime], input=data, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, timeout=5)
        if result.returncode:
            raise RuntimeError((result.stderr or b"").decode("utf-8", "replace")[:200] or "clipboard command failed")

    def _watch_text_clipboard(self):
        """Automatic sync where there is no GNOME extension to report a copy. Where wl-paste can
        watch the clipboard (KDE, Sway) it tells of each copy; elsewhere (Cutefish) this looks
        every CLIPBOARD_LOOK_S seconds."""
        if "GNOME" in desktop_session.name().upper() or not (
                os.environ.get("WAYLAND_DISPLAY") and shutil.which("wl-paste")):
            return
        while True:
            if not load_settings().get("clipboard_auto_sync"):
                time.sleep(5)
                continue
            started = time.time()
            before = self._new_copy(None)       # not sent: it was copied before sync was on
            try:
                watch = subprocess.Popen(
                    ["wl-paste", "--type", "text", "--watch", "echo"],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            except OSError as error:
                self.log(f"Automatic clipboard sync: {error}")
                return
            try:
                self._report_copies(watch, before)
            finally:
                watch.kill()
                problem = watch.communicate()[1].strip()
            if load_settings().get("clipboard_auto_sync") and (
                    "Watch mode requires" in problem or time.time() - started < 3):
                break                           # it can't here: don't try again
            time.sleep(1)
        if not desktop_session.x11_clipboard():     # each look with wl-paste would close open menus
            self.log("Automatic clipboard sync needs xclip on this desktop: install it and restart PhoneLink")
            return
        self.log(f"Automatic clipboard sync: looking every {CLIPBOARD_LOOK_S} seconds, "
                 "because this desktop doesn't report copies")
        last = None
        while True:
            time.sleep(CLIPBOARD_LOOK_S)
            # None after a pause: what is there when it goes on counts as seen, as at the start
            last = self._new_copy(last) if self._may_look() else None

    def _may_look(self):
        """Look at the clipboard now? Only for somebody at this computer, with a phone to send to."""
        if not load_settings().get("clipboard_auto_sync"):
            return False
        with self.lock:
            if not self.phone_devices:
                return False
        return screen_lock.in_use()

    @staticmethod
    def _copied_text():
        """(the copied text, whether a password manager marked it as secret). "" when there is no
        text, None when the clipboard didn't answer."""
        if desktop_session.x11_clipboard():
            kinds = ["xclip", "-selection", "clipboard", "-t", "TARGETS", "-o"]
            words = ["xclip", "-selection", "clipboard", "-o"]
        else:
            kinds, words = ["wl-paste", "--list-types"], ["wl-paste", "--no-newline", "--type", "text"]

        def ask(command):
            result = subprocess.run(command, capture_output=True, timeout=4)
            if result.returncode:
                said = result.stderr.decode("utf-8", "replace")
                return "" if "Nothing is copied" in said or "not available" in said else None
            return result.stdout.decode("utf-8", "replace")
        try:
            offered = ask(kinds)
            if not offered:
                return offered, False
            if SECRET_KIND in offered.splitlines():
                return "", True
            text = ask(words)
            # Asked again: a password may have been copied between the two questions
            if text and SECRET_KIND in (ask(kinds) or "").splitlines():
                return "", True
            return text, False
        except (OSError, subprocess.SubprocessError):
            return None, False

    def _new_copy(self, last):
        """Send what is copied now if it isn't ``last``, the text seen before; returns the text
        seen now. ``last`` None: nothing was seen yet, so this is only remembered."""
        text, secret = self._copied_text()
        if text is None:
            return last
        if last is None:
            return text
        if secret or not text or text == last:
            return last
        self.clipboard_from_pc(text)
        return text

    def _report_copies(self, watch, last):
        """One line from ``watch`` is one change of the clipboard; ``last`` was there before."""
        for _change in watch.stdout:
            if not load_settings().get("clipboard_auto_sync"):
                return
            last = self._new_copy(last)

    def _watch_image_clipboard(self):
        if not desktop_session.quiet_clipboard():   # a window every 2 seconds would close open menus
            return
        previous = None
        while True:
            time.sleep(2)
            if not load_settings().get("clipboard_image_sync", True):
                previous = None
                continue
            try:
                mime, image = _read_clipboard_image()
            except (OSError, subprocess.SubprocessError, RuntimeError):
                continue
            if not image:
                previous = None
                continue
            digest = hashlib.sha256(image).hexdigest()
            if digest == previous:
                continue
            previous = digest
            if digest == self.remote_image:
                self.remote_image = None
                continue
            if len(image) > MAX_CLIPBOARD_IMAGE:
                self.log(f"Clipboard image exceeds {MAX_CLIPBOARD_IMAGE // 1000} KB; not syncing it")
                continue
            device = self._device()
            if device and self.send_clipboard_image(image, mime, device["id"]):
                self.log(f"Image clipboard sent to {device['alias']} ({len(image)} bytes)")

    # -------------------------------------------------------- notifications --
    def _notify(self, title, body):
        subprocess.Popen(["notify-send", "--app-name", "PhoneLink", "--icon", "phone", title, body],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def _notify_received(self, title, body, path):
        if not path:
            return self._notify(title, body)

        def run():
            try:
                r = subprocess.run(
                    ["notify-send", "--app-name", "PhoneLink", "--icon", "phone",
                     "-A", "open=Open", "-A", "folder=Show in folder", "--wait", title, body],
                    capture_output=True, text=True, timeout=120)
            except (OSError, subprocess.TimeoutExpired):
                return
            choice = r.stdout.strip()
            if choice == "open" and path:
                subprocess.Popen(["xdg-open", path])
            elif choice == "folder" and path:
                subprocess.Popen(["xdg-open", path if os.path.isdir(path) else os.path.dirname(path)])
        threading.Thread(target=run, daemon=True).start()

    # ------------------------------------------------------- control socket --
    def serve_control(self):
        """Local socket for the desktop apps: send files, send clipboard, status."""
        path = control_socket_path()
        if os.path.exists(path):
            os.unlink(path)
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(path)
        os.chmod(path, 0o600)
        srv.listen(8)
        threading.Thread(target=self._control_loop, args=(srv,), name="control", daemon=True).start()
        return path

    def _control_loop(self, srv):
        while True:
            conn, _ = srv.accept()
            threading.Thread(target=self._control_client, args=(conn,), daemon=True).start()

    def _control_client(self, conn):
        try:
            self._control_session(conn)
        except OSError:
            pass   # the app closed its end before reading our answer

    def _control_session(self, conn):
        with conn:
            f = conn.makefile("rwb")
            for raw in f:
                try:
                    req = json.loads(raw)
                    cmd = req.get("cmd")
                    if cmd == "send_files":
                        resp = {"ok": True, "queued": self.send_files(req.get("paths") or [],
                                                                        req.get("phone"),
                                                                        req.get("open") is True)}
                    elif cmd == "continue":
                        text = req.get("text")
                        resp = {"ok": True, "sent": self.continue_on_phone(
                            text if isinstance(text, str) else None, req.get("phone"))}
                    elif cmd == "clipboard":
                        resp = {"ok": True, "sent": self.send_clipboard(
                            req.get("text") or "", req.get("phone"))}
                    elif cmd == "phone_screen":
                        quality = req.get("quality") or load_settings().get("mirror")
                        self.remote.request_mirror(req.get("phone"), quality)
                        resp = {"ok": True}
                    elif cmd == "mirror_config":
                        from remote import mirror_quality
                        config = mirror_quality(req.get("quality") or {})
                        if not config:
                            raise ValueError("No quality given")
                        if not self._bt_send({"type": "mirror_config", **config}, req.get("phone")):
                            raise RuntimeError("Phone is not connected")
                        resp = {"ok": True, "sent": config}
                    elif cmd == "phone_api":
                        resp = {"ok": True, **self.phone_api(
                            req.get("phone"), bool(req.get("refresh")),
                            allow_tunnel=bool(req.get("allow_tunnel")),
                            wifi_direct=bool(req.get("wifi_direct")))}
                    elif cmd == "phone_api_tunnel":
                        body = base64.b64decode(req.get("body") or "")
                        raw = self.phone_api_tunnel(req.get("phone"), str(req.get("method") or "GET"),
                                                    str(req.get("route") or ""), req.get("params") or {},
                                                    body, timeout=min(float(req.get("timeout") or 30), 120))
                        resp = {"ok": True, "data": base64.b64encode(raw).decode("ascii")}
                    elif cmd == "touch":
                        self._touch()    # a long download over Wi-Fi Direct: keep the group up
                        resp = {"ok": True}
                    elif cmd == "request_permission":
                        name = str(req.get("name") or "")
                        if name not in ("files", "media", "calendar", "camera", "rotate", "sms"):
                            raise ValueError("Unknown permission")
                        if not self._bt_send({"type": "request_permission", "name": name},
                                             req.get("phone")):
                            raise RuntimeError("Phone is not connected")
                        resp = {"ok": True}
                    elif cmd == "clipboard_pc":
                        resp = {"ok": True, **self.clipboard_from_pc(req.get("text"))}
                    elif cmd == "camera_start":
                        config = dict(load_settings().get("camera") or {})
                        config.update({k: req[k] for k in webcam.CONFIG_KEYS
                                       if k in req})
                        self.remote.request_camera(req.get("phone"), {
                            k: config[k] for k in webcam.CONFIG_KEYS if k in config})
                        resp = {"ok": True}
                    elif cmd == "camera_stop":
                        self.remote.stop_camera(req.get("phone"))
                        resp = {"ok": True}
                    elif cmd == "camera_config":
                        config = {k: req[k] for k in webcam.CONFIG_KEYS if k in req}
                        if not self._bt_send({"type": "camera_config", **config}, req.get("phone")):
                            raise RuntimeError("Phone is not connected")
                        resp = {"ok": True}
                    elif cmd == "sync_now":
                        what = str(req.get("what") or "photos")
                        if what != "photos":
                            raise ValueError("Unknown sync")
                        worker = getattr(self, "sync", None)
                        if worker is None:
                            raise RuntimeError("Background sync is not running")
                        worker.request(what)
                        resp = {"ok": True}
                    elif cmd == "extension_start":
                        config = dict(load_settings().get("extension") or {})
                        config.update({k: req[k] for k in ("width", "height", "fps", "portrait")
                                       if k in req})
                        self.remote.start_extension(req.get("phone"), config)
                        resp = {"ok": True}
                    elif cmd == "extension_stop":
                        resp = {"ok": True, "stopped": self.remote.stop_extension(req.get("phone"))}
                    elif cmd == "collab_enter":
                        resp = {"ok": True, **self.collab_enter(req.get("phone"), req.get("y"))}
                    elif cmd == "collab_stop":
                        proc = getattr(self, "collab_proc", None)
                        if proc is not None and proc.poll() is None:
                            proc.terminate()
                        resp = {"ok": True}
                    elif cmd == "remote_end":
                        self.remote.end_session()
                        resp = {"ok": True}
                    elif cmd == "keepalive":
                        self._touch()
                        resp = {"ok": True}
                    elif cmd == "rotate":
                        if not self._bt_send({"type": "rotate"}, req.get("phone")):
                            raise RuntimeError("Phone is not connected")
                        resp = {"ok": True}
                    elif cmd == "stop_mirror":
                        self.remote.stop_mirror(req.get("phone"))
                        resp = {"ok": True}
                    elif cmd == "ring":
                        self.ring_phone(req.get("phone"))
                        resp = {"ok": True}
                    elif cmd == "hotspot":
                        resp = {"ok": True, "on": self.set_hotspot(req.get("on"), req.get("phone"))}
                    elif cmd == "stop_ring":
                        self.stop_phone_ringing(req.get("phone"))
                        resp = {"ok": True}
                    elif cmd == "notification_action":
                        action = req.get("action")
                        if action not in ("open", "dismiss", "reply"):
                            raise ValueError("Unsupported notification action")
                        message = {"type": "notification_action", "key": str(req.get("key") or ""),
                                   "action": action}
                        if action == "reply":
                            message["text"] = str(req.get("text") or "")[:2000]
                        if not message["key"]:
                            raise ValueError("Notification is no longer available")
                        if not self._bt_send(message, req.get("phone")):
                            raise RuntimeError("Phone is not connected")
                        resp = {"ok": True}
                    elif cmd == "open_url":
                        url = validate_http_url(req.get("url"))
                        if not self._bt_send({"type": "open_url", "url": url}, req.get("phone")):
                            raise RuntimeError("Phone is not connected")
                        resp = {"ok": True}
                    elif cmd == "phone_media":
                        action = req.get("action")
                        if action not in ("play_pause", "next", "previous"):
                            raise ValueError("Unsupported phone media action")
                        if not self._bt_send({"type": "phone_media", "action": action}, req.get("phone")):
                            raise RuntimeError("Phone is not connected")
                        resp = {"ok": True}
                    elif cmd == "call_action":
                        self.calls.act(req.get("phone"), str(req.get("key") or ""), req.get("action"),
                                       req.get("text") or "")
                        resp = {"ok": True}
                    elif cmd == "call_dial":
                        resp = {"ok": True, "number": self.calls.dial(req.get("number"), req.get("phone"),
                                                                 bool(req.get("from_window")))}
                    elif cmd == "calls":
                        resp = {"ok": True, "calls": self.calls.snapshot()}
                    elif cmd == "call_log":
                        if req.get("refresh"):
                            self.calls.request_log(req.get("phone"))
                        resp = {"ok": True, **self.calls.call_log(req.get("phone"))}
                    elif cmd == "cancel_transfer":
                        self.node.paused.clear()
                        self.cancel_transfer()
                        resp = {"ok": True}
                    elif cmd == "incoming_request":
                        resp = {"ok": True, "request": self.node.pending_request()}
                    elif cmd == "answer_transfer":
                        resp = {"ok": self.node.answer_request(req.get("id"), bool(req.get("accept")))}
                    elif cmd == "pause_transfer":
                        self._set_paused(bool(req.get("paused", True)))
                        resp = {"ok": True}
                    elif cmd == "select_phone":
                        self.select_phone(req.get("phone"))
                        resp = {"ok": True}
                    elif cmd == "reconnect_phone":
                        self.reconnect_phone(req.get("phone"))
                        resp = {"ok": True}
                    elif cmd == "disconnect_phone":
                        if not self.disconnect_phone(req.get("phone")):
                            raise RuntimeError("No phone is connected")
                        resp = {"ok": True}
                    elif cmd == "forget_phone":
                        if not self.forget_phone(req.get("phone")):
                            raise RuntimeError("No phone is connected")
                        resp = {"ok": True}
                    elif cmd == "status":
                        resp = self.status()
                    else:
                        resp = {"ok": False, "error": f"unknown command {cmd!r}"}
                except (RuntimeError, ValueError) as e:
                    resp = {"ok": False, "error": str(e)}
                try:
                    f.write((json.dumps(resp) + "\n").encode())
                    f.flush()
                except OSError:
                    return
