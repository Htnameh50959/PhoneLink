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
import os
import socket
import subprocess
import threading
import time

from filetransfer import API, TransferNode, local_ips, PORT
from calls import Calls
from remote import Remote

HELPER_SOCKET = "/run/notifybridge-p2p.sock"
IDLE_CLOSE_S = 120
FIND_TIMEOUT_S = 45
MAX_CLIPBOARD = 100_000


def control_socket_path():
    run_dir = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    return os.path.join(run_dir, "phone-notify.sock")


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


class Bridge:
    def __init__(self, show_note, set_clipboard, log):
        self.show_note = show_note
        self.set_clipboard = set_clipboard
        self.log = log
        self.lock = threading.RLock()
        self.bt = None
        self.phone = {}                    # the phone's transfer identity: fingerprint, port, ips, alias
        self.p2p_up = False
        self.offered_at = 0.0
        self.last_activity = time.time()
        self.sending = 0
        self.remote_clip = ("", 0.0)       # last text from the phone, so it isn't echoed back
        self.node = TransferNode(log=log, notify=self._notify_received,
                                 is_partner=lambda fp: bool(fp) and fp == self.phone.get("fingerprint"),
                                 on_activity=self._touch)
        self.node.start()
        self.remote = Remote(log=log, send=self._bt_send, touch=self._touch, set_clipboard=set_clipboard)
        self.node.routes[("GET", API + "/screen")] = self.remote.serve_screen
        self.node.routes[("POST", API + "/mirror")] = self.remote.serve_mirror
        self.calls = Calls(log=log, send=self._bt_send, remote=self.remote)
        threading.Thread(target=self._idle_watch, name="p2p-idle", daemon=True).start()
        threading.Thread(target=self._report_progress, name="progress", daemon=True).start()

    def _touch(self):
        self.last_activity = time.time()

    # ------------------------------------------------------------ bluetooth --
    def bt_attached(self, link):
        with self.lock:
            self.bt = link
        self.remote.phone_name = link.name
        # Tell the phone who we are and where to find us for file transfers.
        try:
            link.send({"type": "pc_hello", "fingerprint": self.node.me.fingerprint, "port": self.node.me.port,
                       "alias": self.node.me.alias, "ips": local_ips()})
        except OSError:
            pass

    def bt_detached(self, link):
        with self.lock:
            if self.bt is not link:
                return
            self.bt = None
        self.calls.end_all()

    def on_phone_hello(self, msg):
        """The phone's hello carries its transfer fingerprint, port and addresses."""
        if msg.get("fingerprint"):
            self.phone = {"fingerprint": msg["fingerprint"], "port": int(msg.get("port") or PORT),
                          "ips": msg.get("ips") or [], "alias": msg.get("phone") or "phone"}

    def _bt_send(self, obj):
        bt = self.bt
        if not bt:
            return False
        try:
            bt.send(obj)
            return True
        except OSError:
            return False

    def on_bt_message(self, msg, phone):
        t = msg.get("type")
        if t == "input":
            self.remote.on_input(msg)
        elif t == "remote":
            self.remote.on_command(msg)
        elif t == "call":
            self.calls.on_call(msg, phone)
        elif t == "p2p_request":
            self.log(f"{phone} asks for Wi-Fi Direct ({msg.get('reason', '?')})")
            threading.Thread(target=self._offer, daemon=True).start()
        elif t == "clipboard":
            self._clipboard_from_phone(msg.get("text") or "", phone)
        elif t == "p2p_failed":
            self.log(f"Phone couldn't join Wi-Fi Direct: {msg.get('error')}")

    # ------------------------------------------------------- public actions --
    def send_files(self, paths):
        files = [os.path.abspath(p) for p in paths if os.path.isfile(p)]
        if not files:
            raise RuntimeError("No files to send")
        if not self.phone.get("fingerprint"):
            raise RuntimeError("Your phone hasn't connected yet. Open PhoneLink on the phone.")
        threading.Thread(target=self._send_files, args=(files,), name="send-files", daemon=True).start()
        return len(files)

    def _send_files(self, files):
        with self.lock:
            self.sending += 1
        try:
            peer = self._reach_phone()
            if not peer:
                self._notify("Files not sent", "Couldn't reach the phone over Wi-Fi or Wi-Fi Direct.")
                return
            deadline = time.time() + 90
            while True:
                try:
                    sent = self.node.send(peer, files)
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

    def _reach_phone(self):
        """The phone's transfer server: on the same Wi-Fi if possible, else over Wi-Fi Direct."""
        fp = self.phone["fingerprint"]
        addrs = [f"{ip}:{self.phone['port']}" for ip in self.phone.get("ips", [])]
        peer = self.node.find(fp, addrs, timeout=0)
        if peer:
            self.log(f"Phone reachable at {peer.ip} (same network)")
            return peer
        self.node.announce()  # maybe it's on our Wi-Fi under a new address
        peer = self.node.find(fp, timeout=1.5)
        if peer:
            return peer
        # No shared network: Wi-Fi Direct. The phone registers with us once it has joined.
        self._offer()
        return self.node.find(fp, timeout=FIND_TIMEOUT_S)

    def send_clipboard(self, text):
        text = (text or "")[:MAX_CLIPBOARD]
        if not text.strip():
            return False
        rtext, rtime = self.remote_clip
        if text == rtext and time.time() - rtime < 15:
            return False  # it just came from the phone: don't bounce it back
        bt = self.bt
        if not bt:
            return False
        try:
            bt.send({"type": "clipboard", "text": text})
            return True
        except OSError:
            return False

    def status(self):
        return {"ok": True, "phone": self.bt.name if self.bt else None, "wifi_direct": self.p2p_up,
                "transfer_port": self.node.me.port, "transfers": self.node.busy, "progress": self.progress()}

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
    def _offer(self):
        """Start Wi-Fi Direct and invite the phone over Bluetooth."""
        with self.lock:
            bt = self.bt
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
                        resp = {"ok": True, "queued": self.send_files(req.get("paths") or [])}
                    elif cmd == "clipboard":
                        resp = {"ok": True, "sent": self.send_clipboard(req.get("text") or "")}
                    elif cmd == "phone_screen":
                        self.remote.request_mirror()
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
