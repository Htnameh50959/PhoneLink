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
                            • no shared network: the computer starts a private
                              Wi-Fi Direct group (p2p_helper.py, as root) and
                              invites the phone over Bluetooth ("p2p_offer");
                              the transfer then runs over that link
                          Wi-Fi Direct closes again after IDLE_CLOSE_S idle.

The desktop apps (PhoneLink window, Files "Send to phone", phone_send.py,
the Custom Island extension) talk to the receiver over a Unix socket.
"""

import json
import base64
import binascii
import hashlib
import os
import shutil
import socket
import subprocess
import threading
import time
from filetransfer import API, TransferNode, local_ips, PORT
from calls import Calls
from notification_policy import load_settings, set_lock_on_disconnect
from remote import Remote
from store import load_trusted, save_trusted
from url_utils import validate_http_url

HELPER_SOCKET = "/run/notifybridge-p2p.sock"
IDLE_CLOSE_S = 120
FIND_TIMEOUT_S = 45
MAX_CLIPBOARD = 100_000
MAX_CLIPBOARD_IMAGE = 1_000_000
IMAGE_MIMES = {"image/png", "image/jpeg", "image/webp"}


def control_socket_path():
    run_dir = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    return os.path.join(run_dir, "phone-notify.sock")


def _clipboard_image_supported():
    return bool(
        (os.environ.get("WAYLAND_DISPLAY") and shutil.which("wl-paste") and shutil.which("wl-copy"))
        or (os.environ.get("DISPLAY") and shutil.which("xclip"))
    )


def _read_clipboard_image():
    if os.environ.get("WAYLAND_DISPLAY") and shutil.which("wl-paste"):
        types = subprocess.run(["wl-paste", "--list-types"], capture_output=True,
                               check=True, timeout=3).stdout.decode("ascii", "ignore").splitlines()
        read = lambda mime: ["wl-paste", "--type", mime]
    elif os.environ.get("DISPLAY") and shutil.which("xclip"):
        types = subprocess.run(["xclip", "-selection", "clipboard", "-t", "TARGETS", "-o"],
                               capture_output=True, check=True, timeout=3).stdout.decode(
                                   "ascii", "ignore").splitlines()
        read = lambda mime: ["xclip", "-selection", "clipboard", "-t", mime, "-o"]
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
    def __init__(self, show_note, set_clipboard, log):
        self.show_note = show_note
        self.set_clipboard = set_clipboard
        self.log = log
        self.lock = threading.RLock()
        self.bt = None
        self.bt_links = {}
        self.phone_devices = {}
        self.selected_phone = None
        self.connection_epoch = 0
        self.phone = {}                    # the phone's transfer identity: fingerprint, port, ips, alias
        self.p2p_up = False
        self.offered_at = 0.0
        self.last_activity = time.time()
        self.sending = 0
        self.cancel_requested = threading.Event()
        self.remote_clip = ("", 0.0)       # last text from the phone, so it isn't echoed back
        self.remote_image = None
        self.phone_status = {}             # battery/charging/signal reported by the phone
        self.node = TransferNode(log=log, notify=self._notify_received,
                                 is_partner=lambda fp: bool(fp) and any(
                                     d.get("fingerprint") == fp for d in self.phone_devices.values()),
                                 on_activity=self._touch)
        self.node.start()
        self.remote = Remote(log=log, send=self._bt_send, touch=self._touch, set_clipboard=set_clipboard)
        self.node.routes[("GET", API + "/screen")] = self.remote.serve_screen
        self.node.routes[("POST", API + "/mirror")] = self.remote.serve_mirror
        self.calls = Calls(log=log, send=self._bt_send, remote=self.remote)
        threading.Thread(target=self._idle_watch, name="p2p-idle", daemon=True).start()
        threading.Thread(target=self._report_progress, name="progress", daemon=True).start()
        threading.Thread(target=self._watch_image_clipboard, name="image-clipboard", daemon=True).start()

    def _touch(self):
        self.last_activity = time.time()

    # ------------------------------------------------------------ bluetooth --
    def bt_attached(self, link):
        with self.lock:
            self.connection_epoch += 1
            self.bt = link
            self.bt_links[id(link)] = link
        self.remote.phone_name = link.name
        # Tell the phone who we are and where to find us for file transfers.
        try:
            link.send({"type": "pc_hello", "protocol": 1, "fingerprint": self.node.me.fingerprint, "port": self.node.me.port,
                       "alias": self.node.me.alias, "ips": local_ips()})
        except OSError:
            pass

    def bt_detached(self, link):
        with self.lock:
            phone_id = getattr(link, "phone_id", None)
            device_removed = False
            link_key = phone_id or id(link)
            if self.bt_links.get(link_key) is link:
                self.bt_links.pop(link_key, None)
            if phone_id and self.phone_devices.get(phone_id, {}).get("link") is link:
                self.phone_devices.pop(phone_id, None)
                self.phone_status.pop(phone_id, None)
                device_removed = True
                if self.selected_phone == phone_id:
                    self.selected_phone = None
                if self.phone.get("id") == phone_id:
                    self.phone = next(reversed(self.phone_devices.values()), {})
            if self.bt is link:
                self.bt = next(iter(self.bt_links.values()), None)
            if not self.bt_links:
                self.connection_epoch += 1
                epoch = self.connection_epoch
            else:
                epoch = None
        if phone_id and device_removed:
            self.calls.end_phone(phone_id)
        if epoch is None:
            return
        self.calls.end_all()
        if load_settings().get("lock_on_disconnect"):
            threading.Thread(target=self._lock_after_disconnect, args=(epoch,),
                             name="walk-away-lock", daemon=True).start()

    def _lock_after_disconnect(self, epoch):
        time.sleep(5)
        with self.lock:
            if self.bt is not None or self.connection_epoch != epoch:
                return
        try:
            result = subprocess.run(["loginctl", "lock-session"], capture_output=True,
                                    text=True, timeout=5)
        except (OSError, subprocess.TimeoutExpired) as error:
            self.log(f"Walk-away lock failed: {error}")
            return
        if result.returncode:
            self.log(f"Walk-away lock failed: {result.stderr.strip()[:200]}")

    def on_phone_hello(self, msg, link=None):
        """The phone's hello carries its transfer fingerprint, port and addresses."""
        if msg.get("fingerprint"):
            alias = msg.get("phone") or "phone"
            address = getattr(link, "address", None) if link is not None else None
            if address:
                alias = f"{alias} ({address[-5:].replace(':', '')})"
            phone_id = str(msg["fingerprint"])
            device = {"id": phone_id, "fingerprint": phone_id,
                      "port": int(msg.get("port") or PORT),
                      "ips": msg.get("ips") or [], "alias": alias, "link": link}
            with self.lock:
                self.bt_links.pop(id(link), None)
                self.phone_devices[phone_id] = device
                self.phone = device
                if link is not None:
                    link.phone_id = phone_id
                    link.name = alias
                    self.bt_links[phone_id] = link
                    self.bt = link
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
            self.remote.on_input(msg)
        elif t == "remote":
            self.remote.on_command(msg)
        elif t == "call":
            self.calls.on_call(msg, phone_id or phone)
        elif t == "p2p_request":
            self.log(f"{phone} asks for Wi-Fi Direct ({msg.get('reason', '?')})")
            threading.Thread(target=self._offer, args=(phone_id,), daemon=True).start()
        elif t == "clipboard":
            self._clipboard_from_phone(msg.get("text") or "", phone)
        elif t == "clipboard_image":
            self._clipboard_image_from_phone(msg, phone)
        elif t == "p2p_failed":
            self.log(f"Phone couldn't join Wi-Fi Direct: {msg.get('error')}")
        elif t == "phone_status":
            with self.lock:
                self.phone_status[phone_id or phone] = {
                    "phone": phone,
                    "battery": msg.get("battery"),
                    "charging": bool(msg.get("charging")),
                    "signal": msg.get("signal"),
                    "at": time.time(),
                }

    # ------------------------------------------------------- public actions --
    def send_files(self, paths, phone=None):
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
            threading.Thread(target=self._send_files, args=(files, target), name="send-files",
                             daemon=True).start()
        except RuntimeError:
            with self.lock:
                self.sending -= 1
            raise
        return len(files)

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
        if link:
            link.disconnect()
        return True

    def select_phone(self, phone):
        with self.lock:
            if phone and str(phone) not in self.phone_devices:
                raise ValueError("That phone isn't connected")
            self.selected_phone = str(phone) if phone else None

    def _send_files(self, files, device):
        try:
            peer = self._reach_phone(device)
            if not peer:
                self._notify("Files not sent", "Couldn't reach the phone over Wi-Fi or Wi-Fi Direct.")
                return
            deadline = time.time() + 90
            while True:
                try:
                    sent = self.node.send(peer, files, self.cancel_requested.is_set)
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

    def _reach_phone(self, device=None):
        """The phone's transfer server: on the same Wi-Fi if possible, else over Wi-Fi Direct."""
        device = device or self.phone
        if not device:
            return None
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
        # No shared network: Wi-Fi Direct. The phone registers with us once it has joined.
        self._offer(device.get("id"))
        return self.node.find(fp, timeout=FIND_TIMEOUT_S)

    def send_clipboard(self, text, phone=None):
        text = (text or "")[:MAX_CLIPBOARD]
        if not text.strip():
            return False
        rtext, rtime = self.remote_clip
        if text == rtext and time.time() - rtime < 15:
            return False  # it just came from the phone: don't bounce it back
        return self._bt_send({"type": "clipboard", "text": text}, phone)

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
        return {"ok": True, "phone": self.bt.name if self.bt else None, "wifi_direct": self.p2p_up,
                "transfer_port": self.node.me.port, "transfers": self.node.busy, "progress": self.progress(),
                "phone_status": self.phone_status,
                "phones": [{"id": d["id"], "name": d["alias"],
                            "status": self.phone_status.get(d["id"], {})}
                           for d in self.phone_devices.values()]}

    def ring_phone(self, phone=None):
        if not self._bt_send({"type": "ring"}, phone):
            raise RuntimeError("Phone is not connected")

    def stop_phone_ringing(self, phone=None):
        if not self._bt_send({"type": "ring_stop"}, phone):
            raise RuntimeError("Phone is not connected")

    def cancel_transfer(self):
        self.cancel_requested.set()
        incoming = self.node.cancel_incoming()
        remote = self._bt_send({"type": "transfer_cancel"})
        if not incoming and not remote and not self.sending:
            raise RuntimeError("No active transfer")

    # ------------------------------------------------------------ progress --
    def progress(self):
        """The batch moving now, with speed, for the island and the window (None when idle)."""
        p = self.node.progress
        if not p:
            return None
        if p["finished"] and time.time() - p.get("ended", 0) > 3:
            return None
        secs = max(0.001, (p.get("ended") or time.time()) - p["started"])
        mbit = p["done"] * 8 / secs / 1e6
        left = (p["total"] - p["done"]) * 8 / 1e6 / mbit if mbit > 0.1 else None
        return {**p, "peer": self.phone.get("alias") or p["peer"],
                "speed": f"{mbit:.0f} Mbit/s" if mbit >= 10 else f"{mbit:.1f} Mbit/s",
                "seconds_left": round(left) if left is not None else None}

    def _report_progress(self):
        """Show the transfer in the island while it runs (Custom Island's Transfer method)."""
        last_sent = None
        while True:
            time.sleep(0.7)
            p = self.progress()
            if not p:
                last_sent = None
                continue
            key = (p["started"], p["finished"])
            if p["finished"] and last_sent == key:
                continue  # the final state was shown once
            last_sent = key
            state = {k: p[k] for k in ("direction", "peer", "files", "total", "done", "finished", "failed", "speed")}
            try:
                subprocess.run(["gdbus", "call", "--session", "--dest", "org.gnome.Shell",
                                "--object-path", "/in/staad/CustomIsland",
                                "--method", "in.staad.CustomIsland.Transfer", json.dumps(state)],
                               capture_output=True, timeout=3)
            except (OSError, subprocess.TimeoutExpired):
                pass

    # --------------------------------------------------------- Wi-Fi Direct --
    def _offer(self, phone=None):
        """Start Wi-Fi Direct and invite the phone over Bluetooth."""
        with self.lock:
            bt = self.bt_links.get(str(phone)) if phone else self.bt
            if not bt or time.time() - self.offered_at < 10:
                return
            self.offered_at = time.time()
        try:
            info = helper("up")
        except (RuntimeError, OSError, ValueError) as e:
            self.log(f"Wi-Fi Direct: {e}")
            self._notify("Couldn't start Wi-Fi Direct", str(e))
            return
        self.p2p_up = True
        self._touch()
        self.node.join_all()  # discovery on the new link too
        try:
            bt.send({"type": "p2p_offer", "ssid": info["ssid"], "passphrase": info["passphrase"],
                     "freq": info.get("freq", 0), "ip": info["ip"], "port": self.node.me.port,
                     "fingerprint": self.node.me.fingerprint})
            self.log(f"Invited the phone to Wi-Fi Direct '{info['ssid']}'")
        except OSError as e:
            self.log(f"Couldn't send the invitation: {e}")

    def _idle_watch(self):
        while True:
            time.sleep(10)
            if not self.p2p_up:
                continue
            busy = self.node.busy or self.sending or self.node.session
            if not busy and time.time() - self.last_activity > IDLE_CLOSE_S:
                self.log("Wi-Fi Direct idle: closing it")
                self.p2p_up = False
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
    def _clipboard_from_phone(self, text, phone):
        text = text[:MAX_CLIPBOARD]
        if not text:
            return
        self.remote_clip = (text, time.time())
        self.log(f"Clipboard from {phone} ({len(text)} characters)")
        self.set_clipboard(text)

    def _clipboard_image_from_phone(self, msg, phone):
        mime = msg.get("mime")
        encoded = msg.get("data") or ""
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

    def set_image_clipboard(self, data, mime):
        if not _clipboard_image_supported():
            raise RuntimeError("Image clipboard needs wl-copy or xclip")
        if os.environ.get("WAYLAND_DISPLAY") and shutil.which("wl-copy"):
            result = subprocess.run(["wl-copy", "--type", mime], input=data, capture_output=True, timeout=5)
        else:
            result = subprocess.run(["xclip", "-selection", "clipboard", "-t", mime, "-i"],
                                    input=data, capture_output=True, timeout=5)
        if result.returncode:
            raise RuntimeError(result.stderr.decode("utf-8", "replace")[:200] or "clipboard command failed")

    def _watch_image_clipboard(self):
        if not _clipboard_image_supported():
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
        with conn:
            f = conn.makefile("rwb")
            for raw in f:
                try:
                    req = json.loads(raw)
                    cmd = req.get("cmd")
                    if cmd == "send_files":
                        resp = {"ok": True, "queued": self.send_files(req.get("paths") or [],
                                                                        req.get("phone"))}
                    elif cmd == "clipboard":
                        resp = {"ok": True, "sent": self.send_clipboard(
                            req.get("text") or "", req.get("phone"))}
                    elif cmd == "phone_screen":
                        self.remote.request_mirror()
                        resp = {"ok": True}
                    elif cmd == "ring":
                        self.ring_phone(req.get("phone"))
                        resp = {"ok": True}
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
                    elif cmd == "cancel_transfer":
                        self.cancel_transfer()
                        resp = {"ok": True}
                    elif cmd == "select_phone":
                        self.select_phone(req.get("phone"))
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
