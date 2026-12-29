"""
PhoneLink file transfer: our own protocol between the paired phone and
computer (the same approach LocalSend takes, but its own port, paths and
multicast group, and only the paired device is accepted).

  discovery   UDP multicast 224.0.0.168:53318 announcements; answers go to
              POST /api/notifybridge/v1/register (or a multicast reply). Over
              Bluetooth the devices also swap fingerprints and addresses.
  receiving   POST /api/notifybridge/v1/prepare-upload  {info, files} → {sessionId, files: id→token}
              POST /api/notifybridge/v1/upload?sessionId&fileId&token  raw bytes, files in parallel
                   (each file's SHA-256 comes in prepare-upload, like LocalSend; the
                   receiver checks it before saving and answers 422 on a mismatch)
              POST /api/notifybridge/v1/cancel?sessionId
              GET  /api/notifybridge/v1/info
  sending     the same calls, made to the other device's server

Only the paired phone (its fingerprint arrives over Bluetooth) may send;
anything else gets 403.
"""

import hashlib
import http.client
import json
import os
import re
import secrets
import signal
import socket
import struct
import subprocess
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class _Server(ThreadingHTTPServer):
    # The default backlog of 5 is too small: the phone probes /info, streams the
    # screen, sends input and transfers files at once, and a connection left
    # waiting in a full queue times out on the phone as "can't reach the computer".
    request_queue_size = 64

PORT = 53318
MCAST_GROUP = "224.0.0.168"
VERSION = "1.0"
API = "/api/notifybridge/v1"
CHUNK = 1 << 20
PARALLEL = 3
RECEIVE_DIR = os.path.expanduser("~/Downloads/Phone")
ID_PATH = os.path.expanduser("~/.local/share/phone-notify/identity.json")


# How long a send keeps retrying with nothing moving before it gives up.
RESUME_WINDOW_S = 120


def safe_name(name):
    name = os.path.basename((name or "").replace("\\", "/")).strip().replace("\x00", "")
    name = re.sub(r'[/\\:*?"<>|\r\n]+', "_", name)
    return name[:200] or "file"


def sha256_file(path, cancelled=lambda: False):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(CHUNK):
            if cancelled():
                raise OSError("cancelled")
            h.update(chunk)
    return h.hexdigest()


def unique_path(folder, name):
    base, ext = os.path.splitext(name)
    path = os.path.join(folder, name)
    n = 1
    while os.path.exists(path) or os.path.exists(path + ".part"):
        path = os.path.join(folder, f"{base} ({n}){ext}")
        n += 1
    return path


def _part_meta(part):
    try:
        with open(part + ".json", encoding="utf-8") as handle:
            meta = json.load(handle)
        return meta if isinstance(meta, dict) else None
    except (OSError, ValueError):
        return None


def _drop_part(path):
    for p in (path + ".part", path + ".part.json"):
        try:
            os.unlink(p)
        except OSError:
            pass


def resumable_path(folder, name, size, sha, sender):
    """The path of an unfinished earlier attempt at this same file (connection
    lost), so a resend continues where it stopped; None if there isn't one."""
    base, ext = os.path.splitext(name)
    for n in range(50):
        path = os.path.join(folder, name if n == 0 else f"{base} ({n}){ext}")
        part = path + ".part"
        if not os.path.exists(part):
            if not os.path.exists(path):
                return None
            continue
        meta = _part_meta(part)
        if (meta and not os.path.exists(path) and int(meta.get("size") or -1) == int(size)
                and (meta.get("sha256") or "") == (sha or "") and meta.get("from") == sender
                and os.path.getsize(part) <= int(size)):
            return path
    return None


def human(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024


def local_ips():
    """This computer's IPv4 addresses (not loopback / docker), for the phone to try first."""
    out = []
    try:
        r = subprocess.run(["ip", "-4", "-o", "addr", "show", "up"], capture_output=True, text=True)
        for line in r.stdout.splitlines():
            parts = line.split()
            dev, addr = parts[1], parts[3].split("/")[0]
            if dev == "lo" or dev.startswith(("docker", "br-", "veth", "virbr")):
                continue
            out.append(addr)
    except OSError:
        pass
    return out


class Identity:
    def __init__(self):
        data = {}
        try:
            with open(ID_PATH) as f:
                data = json.load(f)
        except (OSError, ValueError):
            pass
        if not data.get("fingerprint"):
            # HTTP mode: "a random generated string" identifies the device
            data["fingerprint"] = secrets.token_hex(32)
            os.makedirs(os.path.dirname(ID_PATH), exist_ok=True)
            with open(ID_PATH, "w") as f:
                json.dump(data, f)
        self.fingerprint = data["fingerprint"]
        self.alias = socket.gethostname()
        self.port = PORT
        self.link = 0         # where phones on the same Wi-Fi reach us without Bluetooth (wifi_link.py)

    def info(self, net=True):
        d = {"alias": self.alias, "version": VERSION, "deviceModel": "Linux", "deviceType": "desktop",
             "fingerprint": self.fingerprint, "download": False}
        if net:
            d.update(port=self.port, protocol="http")
        if self.link:
            d["link"] = self.link
        return d


class Peer:
    def __init__(self, ip, info):
        self.ip = ip
        self.port = int(info.get("port") or PORT)
        self.protocol = info.get("protocol") or "http"
        self.alias = info.get("alias") or ip
        self.fingerprint = info.get("fingerprint")
        self.seen = time.time()


class Session:
    def __init__(self, sid, sender_ip, files, info):
        self.id = sid
        self.ip = sender_ip
        self.info = info
        self.files = files            # id → {meta…, token, path, done}
        self.started = time.time()
        self.last = time.time()
        self.cancelled = False
        self.folder = RECEIVE_DIR     # where the files land


class TransferNode:
    def __init__(self, log, notify, is_partner, on_activity=lambda: None):
        self.log = log
        self.notify = notify                  # (title, body, path=None)
        self.is_partner = is_partner          # fingerprint → bool
        self.on_activity = on_activity
        self.me = Identity()
        self.peers = {}                       # fingerprint → Peer
        self.peers_changed = threading.Condition()
        self.session = None                   # one incoming session at a time
        self.lock = threading.Lock()
        self.busy = 0                         # transfers in progress (both ways)
        self.paused = threading.Event()       # set: hold the files we're sending (Pause)
        self.pending = None                   # an Accept / Decline question waiting
        self.progress = None                  # the batch moving now (for the transfer window)
        self.mcast = None
        self.routes = {}                      # (method, path) → handler(h, query, ip), e.g. the screen stream
        self.on_arrival = None                # (path, fingerprint): one file came with "open": true
        self.expected = {}                    # fingerprint → (folder, until): an upload the phone asked for

    def expect_upload(self, fingerprint, folder, ttl=180):
        """The phone's next upload goes into ``folder``, without the Accept prompt.

        Asked for over the authenticated Bluetooth link from the phone's
        Computer files screen, so the person already chose it there. One use."""
        with self.lock:
            self.expected[fingerprint] = (folder, time.time() + ttl)

    def _take_expected(self, fingerprint):
        with self.lock:
            folder, until = self.expected.pop(fingerprint, (None, 0))
        return folder if folder and time.time() < until and os.path.isdir(folder) else None

    # ----------------------------------------------------------- progress --
    def _begin(self, direction, peer, files, total):
        self.paused.clear()   # a new batch never starts paused
        self.progress = {"direction": direction, "peer": peer, "files": files, "total": total,
                         "done": 0, "started": time.time(), "finished": False, "failed": False,
                         "files_done": 0, "active": 0, "current": ""}

    def _active(self, delta):
        """How many files are moving right now (both directions), for the live cards."""
        p = self.progress
        if p:
            with self.lock:
                p["active"] = max(0, p.get("active", 0) + delta)

    def _current(self, name):
        p = self.progress
        if p and not p["finished"]:
            p["current"] = name

    def _file_done(self):
        p = self.progress
        if p:
            with self.lock:
                p["files_done"] = p.get("files_done", 0) + 1

    def _moved(self, n):
        p = self.progress
        if p and not p["finished"]:
            p["done"] += n

    def _end(self, failed=False):
        p = self.progress
        if p:
            p["finished"] = True
            p["failed"] = failed
            p["ended"] = time.time()

    # ------------------------------------------------------------- start --
    def start(self):
        node = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_):
                pass

            def do_GET(self):
                node._route(self, "GET")

            def do_POST(self):
                node._route(self, "POST")

        for port in (PORT, PORT + 1, PORT + 2):
            try:
                self.http = _Server(("0.0.0.0", port), Handler)
                self.http.daemon_threads = True
                self.me.port = port
                break
            except OSError:
                continue  # port taken
        else:
            raise RuntimeError(f"Can't listen for file transfers (ports {PORT}–{PORT + 2} busy)")
        threading.Thread(target=self.http.serve_forever, name="transfer-http", daemon=True).start()
        self._start_multicast()
        self.announce()
        self.log(f"Transfer: '{self.me.alias}' on port {self.me.port}")

    # ---------------------------------------------------------- discovery --
    def _start_multicast(self):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if hasattr(socket, "SO_REUSEPORT"):
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
        s.bind(("", PORT))
        self.mcast = s
        self.join_all()
        threading.Thread(target=self._mcast_loop, name="transfer-mcast", daemon=True).start()

    def join_all(self):
        """Join the multicast group on every interface (call again when Wi-Fi Direct comes up)."""
        for ip in local_ips():
            try:
                mreq = struct.pack("4s4s", socket.inet_aton(MCAST_GROUP), socket.inet_aton(ip))
                self.mcast.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq)
            except OSError:
                pass  # already joined

    def announce(self):
        msg = json.dumps({**self.me.info(), "announce": True}).encode()
        for ip in local_ips():
            try:
                s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
                s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(ip))
                s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 1)
                s.sendto(msg, (MCAST_GROUP, PORT))
                s.close()
            except OSError:
                pass

    def _mcast_loop(self):
        while True:
            try:
                data, (ip, _) = self.mcast.recvfrom(65535)
                info = json.loads(data)
            except (OSError, ValueError):
                continue
            fp = info.get("fingerprint")
            if not fp or fp == self.me.fingerprint:
                continue  # ourselves
            self._remember(ip, info)
            if info.get("announce"):
                threading.Thread(target=self._answer, args=(ip, info), daemon=True).start()

    def _answer(self, ip, info):
        """Reply to an announcement: POST /register to it, or a multicast reply if that fails."""
        try:
            self._request(Peer(ip, info), "POST", "/register", self.me.info(), timeout=2)
        except (OSError, http.client.HTTPException, ValueError):
            try:
                s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
                s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 1)
                s.sendto(json.dumps({**self.me.info(), "announce": False}).encode(), (MCAST_GROUP, PORT))
                s.close()
            except OSError:
                pass

    def _remember(self, ip, info):
        p = Peer(ip, info)
        if ip.startswith("127."):
            return p   # through the internet relay: not an address to look for it at later
        with self.peers_changed:
            self.peers[p.fingerprint] = p
            self.peers_changed.notify_all()
        return p

    def find(self, fingerprint, addresses=(), timeout=0.0):
        """The device with this fingerprint, checked live with /info; tries known and given addresses, then waits."""
        candidates = []
        known = self.peers.get(fingerprint)
        if known:
            candidates.append((known.ip, known.port, known.protocol))
        for addr in addresses:
            ip, _, port = addr.partition(":")
            candidates.append((ip, int(port or PORT), "http"))
        for ip, port, proto in candidates:
            p = self._probe(ip, port, proto, fingerprint)
            if p:
                return p
        deadline = time.time() + timeout
        with self.peers_changed:
            while time.time() < deadline:
                p = self.peers.get(fingerprint)
                if p and time.time() - p.seen < 30:
                    return p
                self.peers_changed.wait(deadline - time.time())
        return None

    def _probe(self, ip, port, proto, fingerprint):
        try:
            info = self._request(Peer(ip, {"port": port, "protocol": proto}), "GET", "/info", timeout=1.2)
        except (OSError, http.client.HTTPException, ValueError):
            return None
        if info and info.get("fingerprint") == fingerprint:
            return self._remember(ip, {**info, "port": port, "protocol": proto})
        return None

    # ------------------------------------------------------------- server --
    def _route(self, h, method):
        url = urllib.parse.urlsplit(h.path)
        q = dict(urllib.parse.parse_qsl(url.query))
        path = url.path
        ip = h.client_address[0]
        try:
            if method == "GET" and path == API + "/info":
                return self._reply(h, 200, self.me.info(net=False))
            if method == "GET" and path == API + "/offset":
                return self._offset(h, ip, q)
            if method == "POST" and path == API + "/register":
                info = self._body_json(h)
                if info.get("fingerprint") and info["fingerprint"] != self.me.fingerprint:
                    self._remember(ip, info)
                return self._reply(h, 200, self.me.info(net=False))
            if method == "POST" and path == API + "/prepare-upload":
                return self._prepare_upload(h, ip, self._body_json(h))
            if method == "POST" and path == API + "/upload":
                return self._upload(h, ip, q)
            if method == "POST" and path == API + "/cancel":
                return self._cancel(h, q)
            if (method, path) in self.routes:
                return self.routes[(method, path)](h, q, ip)
            self._drain(h)
            return self._reply(h, 404)
        except (ValueError, KeyError) as e:
            self._reply(h, 400, {"message": str(e)})
        except OSError as e:
            self.log(f"Transfer {path}: {e}")

    def _body_json(self, h):
        n = int(h.headers.get("Content-Length") or 0)
        return json.loads(h.rfile.read(n) or b"{}") if n else {}

    def _drain(self, h):
        n = int(h.headers.get("Content-Length") or 0)
        while n > 0:
            chunk = h.rfile.read(min(CHUNK, n))
            if not chunk:
                break
            n -= len(chunk)

    def _reply(self, h, code, body=None):
        data = json.dumps(body).encode() if body is not None else b""
        h.send_response(code)
        if body is not None:
            h.send_header("Content-Type", "application/json")
        h.send_header("Content-Length", str(len(data)))
        h.end_headers()
        if data:
            h.wfile.write(data)

    def _prepare_upload(self, h, ip, req):
        info = req.get("info") or {}
        files = req.get("files") or {}
        if not files:
            return self._reply(h, 204)
        self.on_activity()  # keep Wi-Fi Direct up while the Accept prompt waits
        with self.lock:
            s = self.session
            same_sender = s and (s.info or {}).get("fingerprint") == info.get("fingerprint")
            if s and not s.cancelled and time.time() - s.last < 60 and not same_sender:
                return self._reply(h, 409, {"message": "Blocked by another session"})
            if s and same_sender:
                s.cancelled = True   # the phone came back after a drop: its parts are kept
                self.session = None
        sender = info.get("alias") or ip
        total = sum(int(f.get("size") or 0) for f in files.values())
        if not self.is_partner(info.get("fingerprint")):
            return self._reply(h, 403, {"message": "Only the paired device can send files"})
        # Like LocalSend: nothing moves until you accept on this computer, unless
        # the phone asked for this upload from its Computer files screen.
        names = [safe_name(f.get("fileName")) for f in files.values()]
        folder = self._take_expected(info.get("fingerprint"))
        if folder is None and not self._ask(sender, names, total):
            return self._reply(h, 403, {"message": "Declined"})
        folder = folder or RECEIVE_DIR
        if info.get("fingerprint"):
            self._remember(ip, info)
        os.makedirs(folder, exist_ok=True)
        accepted = {}
        with self.lock:
            sender_id = info.get("fingerprint") or ip
            for fid, f in files.items():
                name = safe_name(f.get("fileName"))
                sha = f.get("sha256") if isinstance(f.get("sha256"), str) else None
                path = resumable_path(folder, name, int(f.get("size") or 0), sha, sender_id)
                if path:
                    self.log(f"Transfer: resuming {os.path.basename(path)} at "
                             f"{human(os.path.getsize(path + '.part'))}")
                else:
                    path = unique_path(folder, name)
                    open(path + ".part", "wb").close()  # claim the name for parallel uploads
                try:
                    with open(path + ".part.json", "w", encoding="utf-8") as meta:
                        json.dump({"size": int(f.get("size") or 0), "sha256": sha or "", "from": sender_id}, meta)
                except OSError:
                    pass
                accepted[str(fid)] = {**f, "token": secrets.token_hex(16), "path": path, "done": False}
            sid = secrets.token_hex(12)
            self.session = Session(sid, ip, accepted, info)
            self.session.folder = folder
            self.session.open = req.get("open") is True   # "Continue on…": a wish, decided in on_arrival
        self.log(f"Transfer: receiving {len(files)} file(s), {human(total)} from {sender} into {folder}")
        self._begin("receive", sender, len(files), total)
        self.on_activity()
        return self._reply(h, 200, {"sessionId": sid, "files": {k: v["token"] for k, v in accepted.items()}})

    def _ask(self, sender, names, total):
        """Accept / Decline, as a notification and in the PhoneLink window (it polls
        ``pending_request``). Always both: the window can be open but out of sight.
        First answer wins; no answer in a minute means no."""
        what = names[0] if len(names) == 1 else f"{len(names)} files"
        listing = "\n".join(names[:4]) + (f"\n+{len(names) - 4} more" if len(names) > 4 else "")
        req = {"id": secrets.token_hex(6), "sender": sender, "names": list(names[:50]),
               "files": len(names), "total": total, "event": threading.Event(), "answer": None,
               "expires": time.time() + 60}
        self.pending = req
        proc = None
        self.log(f"Transfer: asking about {what} from {sender}")
        try:
            proc = subprocess.Popen(
                ["notify-send", "--app-name", "PhoneLink", "--icon", "document-send",
                 "--urgency", "critical", "--expire-time", "60000",
                 "-A", "decline=Decline", "-A", "accept=Accept", "--wait",
                 f"{sender} wants to send you {what}", f"{human(total)}\n{listing}"],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)

            def read_choice():
                choice = (proc.stdout.readline() or "").strip()
                if choice in ("accept", "decline"):
                    self.answer_request(req["id"], choice == "accept")
                proc.wait()
            threading.Thread(target=read_choice, daemon=True).start()
        except OSError as error:
            self.log(f"Transfer: couldn't show the notification ({error})")
        req["event"].wait(60)
        self.pending = None
        if proc and proc.poll() is None:
            proc.send_signal(signal.SIGINT)   # notify-send takes its notification away (not on SIGTERM)
        return bool(req["answer"])

    def pending_request(self):
        """The Accept / Decline question waiting now (for the window), or None."""
        req = self.pending
        if not req or req["event"].is_set():
            return None
        return {k: req[k] for k in ("id", "sender", "names", "files", "total")} | {
            "seconds_left": max(0, int(req["expires"] - time.time()))}

    def answer_request(self, request_id, accept):
        req = self.pending
        if not req or req["id"] != request_id or req["event"].is_set():
            return False
        req["answer"] = bool(accept)
        req["event"].set()
        self.log(f"Transfer: {'accepted' if accept else 'declined'} files from {req['sender']}")
        return True

    def _upload(self, h, ip, q):
        with self.lock:
            s = self.session
            f = s.files.get(q.get("fileId")) if s and s.id == q.get("sessionId") else None
        if not q.get("sessionId") or not q.get("fileId") or not q.get("token"):
            self._drain(h)
            return self._reply(h, 400, {"message": "Missing parameters"})
        if not s or s.cancelled or not f or f["token"] != q.get("token") or s.ip != ip:
            self._drain(h)
            return self._reply(h, 403, {"message": "Invalid token or IP address"})
        n = int(h.headers.get("Content-Length") or -1)
        part = f["path"] + ".part"
        try:
            offset = int(q.get("offset") or 0)
        except ValueError:
            self._drain(h)
            return self._reply(h, 400, {"message": "Invalid upload offset"})
        if offset < 0 or offset > int(f["size"]):
            self._drain(h)
            return self._reply(h, 400, {"message": "Invalid upload offset"})
        actual = os.path.getsize(part) if os.path.exists(part) else 0
        if actual != offset or n != int(f["size"]) - offset:
            self._drain(h)
            return self._reply(h, 409, {"message": "Upload offset does not match partial file"})
        sha = hashlib.sha256() if f.get("sha256") else None
        if sha and offset:
            with open(part, "rb") as prefix:
                while chunk := prefix.read(CHUNK):
                    sha.update(chunk)
        started = time.time()
        self._current(os.path.basename(f["path"]))
        with self.lock:
            self.busy += 1
        self._active(1)
        ok = False
        try:
            with open(part, "ab" if offset else "wb") as out:
                left = n
                while left != 0:
                    chunk = h.rfile.read(CHUNK if left < 0 else min(CHUNK, left))
                    if not chunk:
                        if left > 0:
                            raise OSError("connection lost mid-file")
                        break
                    out.write(chunk)
                    self._moved(len(chunk))
                    if sha:
                        sha.update(chunk)
                    if left > 0:
                        left -= len(chunk)
                    s.last = time.time()
                    if s.cancelled:
                        raise OSError("cancelled")
            if os.path.getsize(part) != int(f["size"]):
                raise OSError("upload ended before all bytes arrived")
            if sha and sha.hexdigest().lower() != str(f["sha256"]).lower():
                self.log(f"Transfer: {os.path.basename(f['path'])} arrived damaged (checksum mismatch), discarded")
                return self._reply(h, 422, {"message": "Checksum mismatch"})
            os.replace(part, f["path"])
            try:
                os.unlink(part + ".json")
            except OSError:
                pass
            ok = True
            self._reply(h, 200)
        finally:
            self._active(-1)
            with self.lock:
                self.busy -= 1
            if not ok and (s.cancelled or not os.path.exists(part)
                           or os.path.getsize(part) >= int(f["size"])):
                try:
                    os.unlink(part)
                except OSError:
                    pass
                self._end(failed=True)
            self.on_activity()
        size = os.path.getsize(f["path"])
        secs = max(0.001, time.time() - started)
        self.log(f"Transfer: received {os.path.basename(f['path'])}: {human(size)} "
                 f"in {secs:.1f}s ({size * 8 / secs / 1e6:.0f} Mbit/s)")
        self._file_done()
        with self.lock:
            f["done"] = True
            finished = all(x["done"] for x in s.files.values())
        if finished:
            self._end()
            paths = [x["path"] for x in s.files.values()]
            title = f"Received from {s.info.get('alias') or 'phone'}"
            folder = s.folder
            where = "Downloads/Phone" if folder == RECEIVE_DIR else os.path.basename(folder) or folder
            body = os.path.basename(paths[0]) if len(paths) == 1 else f"{len(paths)} files in {where}"
            self.notify(title, body, paths[0] if len(paths) == 1 else folder)
            if getattr(s, "open", False) and len(paths) == 1 and self.on_arrival:
                self.on_arrival(paths[0], (s.info or {}).get("fingerprint"))

    def _cancel(self, h, q):
        with self.lock:
            s = self.session
            if s and s.id == q.get("sessionId"):
                self._end(failed=True)
                s.cancelled = True
                self.session = None
                for f in s.files.values():
                    if not f["done"]:
                        _drop_part(f["path"])
                stopped = not all(f["done"] for f in s.files.values())
            else:
                stopped = False
        self._drain(h)
        self._reply(h, 200)
        if stopped:
            left = [f["path"] for f in s.files.values() if not f["done"]]
            self.notify("Transfer stopped on the phone",
                        f"{os.path.basename(left[0])} wasn't received" if len(left) == 1
                        else f"{len(left)} files weren't received", None)

    def _offset(self, h, ip, q):
        with self.lock:
            session = self.session
            item = session.files.get(q.get("fileId")) if session and session.id == q.get("sessionId") else None
        if (not session or session.cancelled or not item or item["token"] != q.get("token")
                or session.ip != ip):
            return self._reply(h, 403, {"message": "Invalid token or IP address"})
        if item["done"]:
            return self._reply(h, 200, {"offset": int(item["size"]), "done": True})
        part = item["path"] + ".part"
        offset = os.path.getsize(part) if os.path.exists(part) else 0
        if offset > int(item["size"]):
            return self._reply(h, 409, {"message": "Partial file is larger than expected"})
        return self._reply(h, 200, {"offset": offset, "done": False})

    def cancel_incoming(self):
        """Stop the active inbound session and discard its unfinished parts."""
        with self.lock:
            session = self.session
            if not session or all(f["done"] for f in session.files.values()):
                return False
            session.cancelled = True
            self.session = None
            self._end(failed=True)
            for f in session.files.values():
                if f["done"]:
                    continue
                _drop_part(f["path"])
            return True

    # ------------------------------------------------------------- client --
    def _conn(self, peer, timeout):
        return http.client.HTTPConnection(peer.ip, peer.port, timeout=timeout)

    def _request(self, peer, method, path, body=None, query=None, timeout=10):
        c = self._conn(peer, timeout)
        try:
            url = API + path + ("?" + urllib.parse.urlencode(query) if query else "")
            data = json.dumps(body).encode() if body is not None else None
            c.request(method, url, body=data, headers={"Content-Type": "application/json"} if data else {})
            r = c.getresponse()
            raw = r.read()
            if r.status >= 300:
                raise OSError(f"{path}: HTTP {r.status} {raw[:120].decode('utf-8', 'replace')}")
            return json.loads(raw) if raw else None
        finally:
            c.close()

    def send(self, peer, paths, cancelled=lambda: False, open_there=False):
        """Send files to the paired device: prepare-upload, then every file in parallel."""
        # SHA-256 of every file first (hashlib releases the GIL, so in parallel),
        # so the other side can check each one before keeping it.
        with ThreadPoolExecutor(PARALLEL) as pool:
            digests = list(pool.map(lambda p: sha256_file(p, cancelled), paths))
        files = {}
        for p, digest in zip(paths, digests):
            fid = secrets.token_hex(8)
            st = os.stat(p)
            name = os.path.basename(p)
            files[fid] = {"id": fid, "fileName": name, "size": st.st_size,
                          "fileType": _mime(name), "sha256": digest, "preview": None,
                          "metadata": {"modified": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(st.st_mtime)),
                                       "accessed": None},
                          "_path": p}
        body = {"info": self.me.info(), "files": {k: {kk: vv for kk, vv in v.items() if kk != "_path"}
                                                 for k, v in files.items()}}
        if open_there and len(files) == 1:
            body["open"] = True   # the other side opens it only if its owner allowed that
        with self.lock:
            self.busy += 1
        try:
            resp = self._request(peer, "POST", "/prepare-upload", body, timeout=90)  # the other side may ask first
            if not resp:
                return []  # 204: nothing needed
            sid, tokens = resp["sessionId"], resp["files"]
            started = time.time()
            total = sum(files[f]["size"] for f in tokens)
            self._begin("send", peer.alias, len(tokens), total)

            def one(fid):
                self._active(1)
                try:
                    name = send_one(fid)
                finally:
                    self._active(-1)
                self._file_done()
                return name

            def send_one(fid):
                f = files[fid]
                self._current(f["fileName"])
                last_error = None
                moved_at = [time.time()]
                attempt = 0
                # Keep trying while the phone comes back (Wi-Fi Direct hiccup, phone
                # asleep): each try resumes at the phone's offset. Give up only after
                # RESUME_WINDOW_S with nothing moving.
                while time.time() - moved_at[0] < RESUME_WINDOW_S:
                    attempt += 1
                    if cancelled():
                        raise OSError("cancelled")
                    while self.paused.is_set() and not cancelled():
                        time.sleep(0.3)            # Pause: hold here, resume from the offset
                        moved_at[0] = time.time()
                    try:
                        state = self._request(
                            peer, "GET", "/offset",
                            query={"sessionId": sid, "fileId": fid, "token": tokens[fid]}, timeout=10)
                        if state.get("done"):
                            return f["fileName"]
                        offset = int(state.get("offset") or 0)
                        if offset < 0 or offset > f["size"]:
                            raise OSError("phone reported an invalid partial-file offset")
                        c = self._conn(peer, 30)
                        try:
                            q = urllib.parse.urlencode({"sessionId": sid, "fileId": fid, "token": tokens[fid],
                                                        "offset": offset})
                            c.putrequest("POST", f"{API}/upload?{q}")
                            c.putheader("Content-Type", "application/octet-stream")
                            c.putheader("Content-Length", str(f["size"] - offset))
                            c.endheaders()
                            with open(f["_path"], "rb") as src:
                                src.seek(offset)
                                while True:
                                    if cancelled():
                                        raise OSError("cancelled")
                                    if self.paused.is_set():
                                        raise OSError("paused")
                                    chunk = src.read(CHUNK)
                                    if not chunk:
                                        break
                                    c.send(chunk)
                                    self._moved(len(chunk))
                                    moved_at[0] = time.time()
                                    self.on_activity()
                            r = c.getresponse()
                            raw = r.read()
                            if r.status == 422:
                                raise OSError("damaged on the way (checksum mismatch)")
                            if r.status >= 300:
                                raise OSError(f"HTTP {r.status} {raw[:120].decode('utf-8', 'replace')}".strip())
                            return f["fileName"]
                        finally:
                            c.close()
                    except (OSError, http.client.HTTPException, ValueError) as error:
                        last_error = error
                        if cancelled() or "403" in str(error):
                            break
                        if self.paused.is_set():
                            attempt = 0
                            continue               # not a failure: wait above until Resume
                        time.sleep(min(2 ** min(attempt, 3), 8))
                raise OSError(f"couldn't resume {f['fileName']}: {last_error}")

            sent, errors = [], []
            with ThreadPoolExecutor(PARALLEL) as pool:
                for fid, fut in [(fid, pool.submit(one, fid)) for fid in tokens]:
                    try:
                        sent.append(fut.result())
                    except (OSError, http.client.HTTPException) as e:
                        errors.append(f"{files[fid]['fileName']}: {e}")
            self._end(failed=bool(errors))
            if errors:
                if cancelled():
                    # only a real cancel throws the phone's partial files away; after a
                    # lost connection they stay, so sending again picks up from there
                    try:
                        self._request(peer, "POST", "/cancel", query={"sessionId": sid}, timeout=5)
                    except (OSError, http.client.HTTPException, ValueError):
                        pass
                raise OSError("; ".join(errors[:3]))
            secs = max(0.001, time.time() - started)
            self.log(f"Transfer: sent {len(sent)} file(s), {human(total)} to {peer.alias} "
                     f"in {secs:.1f}s ({total * 8 / secs / 1e6:.0f} Mbit/s)")
            return sent
        finally:
            with self.lock:
                self.busy -= 1
            self.on_activity()


def _mime(name):
    import mimetypes
    return mimetypes.guess_type(name)[0] or "application/octet-stream"
