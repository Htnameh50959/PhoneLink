"""
Reaching this computer without Bluetooth: over the same Wi-Fi (wifi_link.py, on
unless settings.json has "wifi_link": false), or over the internet from anywhere.
Both carry the same messages as Bluetooth, so everything works except Wi-Fi Direct.
The rest of this text is about the internet.

The phone and this computer both connect out to a small Cloudflare Worker
(cloudflare/relay-worker) over HTTPS, and it joins them. (A Cloudflare Tunnel
needs port 7844, which some Wi-Fis block.) Each call does nothing until the phone
proves the key it got over Bluetooth (relay_crypto.py), and is encrypted end to
end. Its first encrypted frame says what it is:

  control   the messages Bluetooth would carry (but BLUETOOTH_ONLY)
  screen    to our transfer server, for the live picture
  tcp       to our transfer server, for uploads
  accept    answers "stream_open": to the phone's transfer server, for downloads

Frames of the last three start with DATA, or are ACK + how many bytes arrived. A
side never has more than its window on the way, so the picture can't fall seconds
behind and big files don't pile up in the Worker.

The internet part is off unless settings.json has "remote_access": true.
"""

import asyncio
import collections
import concurrent.futures
import json
import os
import re
import secrets
import socket
import tempfile
import threading
import time

import relay_crypto as crypto
import screen_lock
import wifi_link
from filetransfer import Peer, local_ips
from notification_policy import load_settings

STATE_PATH = os.path.expanduser("~/.local/share/phone-notify/remote.json")
# Bluetooth's own handshake, and Wi-Fi Direct: never over the internet.
BLUETOOTH_ONLY = {"auth_response", "auth_challenge", "auth_ok", "auth_failed", "session_reconnect",
                  "remote_access", "p2p_request", "p2p_hosted", "p2p_host_failed", "p2p_failed",
                  "p2p_offer", "p2p_host_request", "p2p_joined", "p2p_close", "p2p_unavailable"}
HANDSHAKE_S = 10
MAX_WAITING = 16      # connections that haven't proved the key yet
MAX_STREAMS = 24
QUIET_S = 150         # the phone pings every 45 s in the background, 15 s in use
CHUNK = 64 * 1024
MAX_FRAME = 1 << 20
SCREEN_WINDOW, MAX_SCREEN_WINDOW = 128 * 1024, 1 << 20    # see LiveWindow
WINDOW = 1 << 20
DATA, ACK = 0, 1


class LiveWindow:
    """How much of the live picture may be on the way at once.

    A fixed window caps the speed at window / round trip, however fast the internet is.
    So it grows while confirmations come back as quickly as they ever did, and shrinks as
    soon as they take longer: then data is queueing somewhere, which would be lag."""

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.size = SCREEN_WINDOW
        self.sent = collections.deque()    # [bytes not confirmed yet, when they left]
        self.quickest = None
        self.shrunk = 0.0

    def left(self, n):
        self.sent.append([n, self.clock()])

    def confirmed(self, n, full):
        """``n`` bytes arrived; ``full``: the window was holding the picture back."""
        now, at, arrived = self.clock(), None, n
        while n > 0 and self.sent:
            first = self.sent[0]
            at = first[1]
            part = min(n, first[0])
            first[0] -= part
            n -= part
            if not first[0]:
                self.sent.popleft()
        if at is None:
            return
        took = now - at
        if self.quickest is None:          # nothing to compare it with yet
            self.quickest = took
            return
        self.quickest = min(self.quickest, took)
        if took > 2 * self.quickest + 0.1:
            if now - self.shrunk > took:   # once per round trip
                self.shrunk = now
                self.size = max(SCREEN_WINDOW, int(self.size * 0.7))
        elif full and took < 1.5 * self.quickest + 0.03:
            self.size = min(MAX_SCREEN_WINDOW, self.size + arrived // 2)


class Store:
    """Per-phone keys and the relay Worker's address and token (owner-only file)."""

    def __init__(self, path=STATE_PATH):
        self.path = path
        self.lock = threading.Lock()

    def load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            data = {}
        return data if isinstance(data, dict) else {}

    def _save(self, data):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        fd, temp = tempfile.mkstemp(prefix=".remote-", dir=os.path.dirname(self.path))  # mode 0600
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        os.replace(temp, self.path)

    def keys(self):
        """fingerprint -> {"key": bytes, "alias", "address"}"""
        out = {}
        for fp, entry in (self.load().get("keys") or {}).items():
            try:
                key = bytes.fromhex(entry["key"])
            except (KeyError, TypeError, ValueError):
                continue
            if len(key) == 32:
                out[fp] = {**entry, "key": key}
        return out

    def key_for_phone(self, fingerprint, alias, address):
        with self.lock:
            data = self.load()
            keys = data.setdefault("keys", {})
            entry = keys.get(fingerprint) or {"key": secrets.token_hex(32)}
            if entry.get("alias") != alias or entry.get("address") != address:
                entry.update(alias=alias, address=address)
                keys[fingerprint] = entry
                self._save(data)
            return entry["key"]

    def forget(self, fingerprint=None, address=None):
        with self.lock:
            data = self.load()
            keys = data.get("keys") or {}
            gone = [fp for fp, e in keys.items()
                    if fp == fingerprint or (address and str(e.get("address")).upper() == address.upper())]
            for fp in gone:
                del keys[fp]
            if gone:
                self._save(data)
            return gone

    def set_relay(self, url, token):
        with self.lock:
            data = self.load()
            data["relay"] = {"url": url, "token": token}
            self._save(data)

    def relay(self):
        relay = self.load().get("relay") or {}
        return relay.get("url"), relay.get("token")


def _headers_option(websockets):
    """What connect() calls the request headers: renamed in websockets 14 (Debian 13 has 15, Ubuntu 24.04 has 10)."""
    return "additional_headers" if int(websockets.__version__.split(".")[0]) >= 14 else "extra_headers"


class InternetLink:
    """One phone's control connection, used like fastlink.BtLink. send() may be
    called from any thread. ``phone_id`` is set by the bridge when the phone says hello.
    ``lan``: it is on the same Wi-Fi, so files and the picture go there directly."""

    internet = True       # not Bluetooth

    def __init__(self, loop, fingerprint, alias, address, lan=False):
        self.lan = lan
        self.auth_mode = "session"        # its key was proved before the first message
        self.route = "wifi" if lan else "internet"
        self.loop = loop
        self.fingerprint = fingerprint
        self.name = alias
        self.address = address
        self.in_use = False           # PhoneLink is open on the phone
        self.queue = asyncio.Queue(maxsize=2000)
        self.closed = asyncio.Event()
        self.work = concurrent.futures.ThreadPoolExecutor(1, "internet-in")   # keeps their order
        self.heard = time.monotonic()
        self.phone_server = None      # loopback server leading to the phone's transfer server

    def send(self, obj):
        if self.closed.is_set():
            raise OSError("The phone's link is closed")
        if obj.get("type") in BLUETOOTH_ONLY:
            raise OSError("Only over Bluetooth")
        self.loop.call_soon_threadsafe(self._put, json.dumps(obj, ensure_ascii=False).encode())

    def _put(self, data):
        try:
            self.queue.put_nowait(data)
        except asyncio.QueueFull:
            self.closed.set()     # the phone stopped reading

    def disconnect(self):
        self.loop.call_soon_threadsafe(self.closed.set)


class LanMessages:
    """A Wi-Fi connection used the way _control uses the relay's: whole messages.
    The wire encrypts by itself, so this is its own "box" too."""

    def __init__(self, wire):
        self.wire = wire

    async def send(self, data):
        await self.wire.send_message(data)

    async def __aiter__(self):
        while (data := await self.wire.recv_message()) is not None:
            yield data

    @staticmethod
    def seal(data):
        return data

    open = seal


class RemoteAccess:
    def __init__(self, log, transfer_port, store=None):
        self.log = log
        # Set by the receiver, which treats the link like a Bluetooth one.
        self.on_open = self.on_close = lambda link: None
        self.on_message = lambda msg, link: None
        self.transfer_port = transfer_port    # () -> our transfer server's port
        self.store = store or Store()
        self.on_change = lambda: None         # turned on or off: tell phones on Bluetooth
        self.online = False                   # connected to the relay Worker
        self.board = None                     # the task that keeps that connection
        self.line = None                      # the connection itself
        self.door = None                      # wifi_link.Door while the Wi-Fi link is on
        self.problem = ""
        self.links = {}                       # fingerprint -> InternetLink
        self.waiting = 0
        self.streams = 0
        self.dialbacks = {}                   # id -> (fingerprint, future)
        self.ready = threading.Event()
        self.loop = None
        self.awake = screen_lock.StayAwake(log)
        # While it's used from afar: no automatic lock, no idle sleep.
        self.unlocked = screen_lock.StayAwake(
            log, screen_lock.GSM_INHIBIT_IDLE | screen_lock.GSM_INHIBIT_SUSPEND,
            "Internet: in use from the phone, so no automatic lock or sleep")
        self.on_left = lambda: None           # no longer in use from afar

    # ------------------------------------------------------- for the bridge --
    def in_use(self):
        """PhoneLink is open on a phone that is connected over the internet."""
        return any(link.in_use for link in list(self.links.values()))

    def peer(self, phone):
        """The phone's transfer server, reached through its internet link."""
        link = self.links.get(str(phone))
        if link is None or link.lan:
            return None
        port = asyncio.run_coroutine_threadsafe(self._phone_port(link), self.loop).result(10)
        return Peer("127.0.0.1", {"port": port, "protocol": "http", "fingerprint": link.fingerprint,
                                  "alias": link.name})

    def invitation(self, fingerprint, alias, address):
        """What the phone needs to reach us later. Bluetooth only, once it is authenticated."""
        internet, lan = bool(load_settings().get("remote_access")), self.lan_port
        if not internet and not lan:
            return {"type": "remote_access", "enabled": False}
        message = {"type": "remote_access", "enabled": internet, "lan": lan,
                   "key": self.store.key_for_phone(fingerprint, alias, address)}
        if internet:
            message["relay"] = self.store.relay()[0] or ""
        return message

    def forget(self, fingerprint=None, address=None):
        gone = self.store.forget(fingerprint, address)
        if gone:
            self.update_rooms()
        for fp in gone:
            link = self.links.get(fp)
            if link:
                link.disconnect()

    def status(self):
        return {"enabled": bool(load_settings().get("remote_access")), "online": self.online,
                "phones": [link.name for link in list(self.links.values()) if not link.lan],
                "wifi_port": self.lan_port,
                "problem": self.problem}

    # --------------------------------------------------------------- relay --
    def start(self):
        threading.Thread(target=self._run_loop, name="relay", daemon=True).start()
        self.ready.wait(5)

    def _run_loop(self):
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)
        self.ready.set()
        self.loop.run_forever()

    def listen(self, on):
        """Connect to the relay Worker, or hang up (which also drops every phone on it)."""
        asyncio.run_coroutine_threadsafe(self._listen(on), self.loop).result(15)

    async def _listen(self, on):
        if on and self.board is None:
            self.board = asyncio.ensure_future(self._keep_line())
        elif not on and self.board is not None:
            board, self.board = self.board, None
            board.cancel()
            for link in list(self.links.values()):
                if not link.lan:
                    link.closed.set()

    # --------------------------------------------------------------- Wi-Fi --
    @property
    def lan_port(self):
        """Where phones on the same Wi-Fi call; 0 while that is off."""
        return self.door.port if self.door else 0

    def listen_lan(self, on):
        asyncio.run_coroutine_threadsafe(self._listen_lan(on), self.loop).result(15)

    async def _listen_lan(self, on):
        if on and self.door is None:
            door = wifi_link.Door(self.log, self._lan_key, self._lan_call)
            await door.start(ports=wifi_link.PORTS)
            self.door = door
        elif not on and self.door is not None:
            door, self.door = self.door, None
            await door.stop()

    def _lan_key(self, kid):
        for fp, entry in self.store.keys().items():
            if crypto.key_id(entry["key"], crypto.LAN) == kid:
                return entry["key"], crypto.LAN, (fp, entry)
        return None

    async def _lan_call(self, wire, who, opening, _shake):
        if opening.get("open") == "control":
            messages = LanMessages(wire)
            await self._control(messages, messages, *who, lan=True)

    def _connect(self, path):
        import websockets
        url, token = self.store.relay()
        if not url or not token:
            raise OSError("Not set up. Run ./setup.sh remote")
        return websockets.connect(
            "wss://" + url.split("://", 1)[1] + path, **{_headers_option(websockets): {"Authorization": f"Bearer {token}"}},
            compression=None, max_size=MAX_FRAME + 64, max_queue=8, write_limit=CHUNK,
            open_timeout=10, close_timeout=2, ping_interval=15, ping_timeout=12)

    async def _keep_line(self):
        """Stay connected to the Worker's switchboard and pick up when a phone calls."""
        pause = 2
        while True:
            watch = None
            try:
                async with self._connect("/pc") as line:
                    self.line, self.online, self.problem, pause = line, True, "", 2
                    self.log("Internet: this computer can be reached")
                    await self._send_rooms()
                    watch = asyncio.ensure_future(self._hang_up_on_new_network(line))
                    async for message in line:
                        call = str(json.loads(message).get("open"))
                        asyncio.ensure_future(self._pick_up(call))
            except asyncio.CancelledError:
                raise
            except Exception as error:  # noqa: BLE001 - whatever it is, say so and keep trying
                if self.online or not self.problem:
                    self.log(f"Internet: not reachable right now ({error or 'timed out'})")
                self.problem = str(error) or "Timed out"
            finally:
                self.line, self.online = None, False
                if watch:
                    watch.cancel()
            await asyncio.sleep(pause)
            pause = min(pause * 2, 30)

    async def _hang_up_on_new_network(self, line):
        """Another Wi-Fi, or awake again: the old connection is dead, so don't wait for it to time out."""
        network, last = local_ips(), time.time()
        while True:
            await asyncio.sleep(3)
            now = time.time()
            if local_ips() != network or now - last > 30:
                line.transport.abort()
                return
            last = now

    async def _send_rooms(self):
        if self.line:
            await self.line.send(json.dumps(
                {"rooms": [crypto.room_id(e["key"]) for e in self.store.keys().values()]}))

    def update_rooms(self):
        """A phone got its key, or was forgotten."""
        if self.line:
            asyncio.run_coroutine_threadsafe(self._send_rooms(), self.loop)

    async def _pick_up(self, call):
        from websockets import exceptions
        if not re.fullmatch("[0-9a-f]{32}", call):
            return
        for last in (False, True):       # the phone waits 15 s: one stalled connect needn't fail the call
            try:
                ws = await asyncio.wait_for(self._connect(f"/pc/{call}"), 10 if last else 4)
                break
            except (OSError, asyncio.TimeoutError, exceptions.WebSocketException) as error:
                if last or type(error).__name__ in ("InvalidStatus", "InvalidStatusCode"):   # it hung up
                    self.log(f"Internet: a call failed ({error or 'timed out'})")
                    return
        try:
            await self._client(ws)
        except (OSError, asyncio.TimeoutError, exceptions.WebSocketException) as error:
            self.log(f"Internet: a call ended ({error or 'timed out'})")
        finally:
            await ws.close()

    async def _client(self, ws):
        if self.waiting >= MAX_WAITING:
            return
        self.waiting += 1
        try:
            box, fp, entry, opening = await asyncio.wait_for(self._handshake(ws), HANDSHAKE_S)
        except (crypto.RelayError, asyncio.TimeoutError, ValueError, TypeError, AttributeError) as error:
            self.log(f"Internet: refused a connection ({error or 'too slow'})")
            return
        except Exception:  # noqa: BLE001 - it hung up
            return
        finally:
            self.waiting -= 1
        kind = opening.get("open")
        if kind != "control" and self.streams >= MAX_STREAMS:
            return
        try:
            if kind == "control":
                await self._control(ws, box, fp, entry)
            elif kind == "tcp":
                reader, writer = await asyncio.open_connection("127.0.0.1", self.transfer_port(),
                                                               limit=CHUNK)
                await self._pump(ws, box, reader, writer)
            elif kind == "screen":
                sock = socket.socket()
                sock.setblocking(False)
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 32 * 1024)   # no frames waiting here
                await self.loop.sock_connect(sock, ("127.0.0.1", self.transfer_port()))
                reader, writer = await asyncio.open_connection(sock=sock, limit=32 * 1024)
                await self._pump(ws, box, reader, writer, LiveWindow())
            elif kind == "accept":
                owner, future = self.dialbacks.pop(str(opening.get("id")), (None, None))
                if owner == fp and not future.done():
                    done = asyncio.Event()
                    future.set_result((ws, box, done))
                    await done.wait()
        except OSError as error:
            self.log(f"Internet: {kind} stream: {error}")

    async def _handshake(self, ws):
        keys = {crypto.key_id(e["key"]): (fp, e) for fp, e in self.store.keys().items()}
        shake = crypto.PcHandshake(lambda kid: keys[kid][1]["key"] if kid in keys else None)
        hello = await ws.recv()
        if not isinstance(hello, str) or len(hello) > 1024:
            raise crypto.RelayError("bad handshake")
        await ws.send(shake.answer(hello))
        box = shake.finish(await ws.recv())
        opening = json.loads(box.open(await ws.recv()))
        fp, entry = keys[shake.kid]
        return box, fp, entry, opening

    async def _control(self, ws, box, fp, entry, lan=False):
        link = InternetLink(self.loop, fp, entry.get("alias") or "phone", entry.get("address"), lan)
        old = self.links.get(fp)
        self.links[fp] = link
        if old:
            old.closed.set()
        link.work.submit(self._call, self.on_open, link)

        async def outgoing():
            while True:
                await ws.send(box.seal(await link.queue.get()))

        async def incoming():
            async for data in ws:
                msg = json.loads(box.open(data))
                link.heard = time.monotonic()
                if msg.get("type") == "relay_ping":
                    link._put(json.dumps({"type": "relay_pong", "t": msg.get("t")}).encode())
                elif msg.get("type") == "remote_use":
                    self._set_use(link, bool(msg.get("on")))
                elif msg.get("type") not in BLUETOOTH_ONLY:
                    if msg.get("type") == "hello":
                        msg["fingerprint"] = fp      # the key says who it is
                    link.work.submit(self._call, self.on_message, msg, link)

        async def quiet():
            while time.monotonic() - link.heard < QUIET_S:
                await asyncio.sleep(5)

        jobs = [asyncio.ensure_future(job) for job in (outgoing(), incoming(), quiet(), link.closed.wait())]
        try:
            await asyncio.wait(jobs, return_when=asyncio.FIRST_COMPLETED)
        finally:
            link.closed.set()
            for job in jobs:
                job.cancel()
            await asyncio.gather(*jobs, return_exceptions=True)
            if link.phone_server:
                link.phone_server.close()
            self._set_use(link, False)
            if self.links.get(fp) is link:
                del self.links[fp]
            link.work.submit(self._call, self.on_close, link)
            link.work.shutdown(wait=False)

    def _set_use(self, link, on):
        """In use from afar: no automatic lock or sleep. Only connected: as usual."""
        before = self.in_use()
        link.in_use = on
        if self.in_use() == before:
            return
        threading.Thread(target=self.unlocked.update, name="no-auto-lock", daemon=True,
                         args=(self.in_use, "A phone is using this computer remotely")).start()
        if before:
            self.on_left()

    def _call(self, what, *args):
        try:
            what(*args)
        except Exception as error:  # noqa: BLE001 - one bad message must not end the link
            self.log(f"Internet: {error!r}")

    async def _pump(self, ws, box, reader, writer, live=None):
        """Copy both ways until either side closes, at most a window of bytes unconfirmed:
        WINDOW, or for a live picture what ``live`` (LiveWindow) says."""
        self.streams += 1
        on_the_way = 0
        room = asyncio.Event()
        room.set()

        def window():
            return live.size if live else WINDOW
        turn = asyncio.Lock()     # frames must leave in the order they were sealed

        async def send(kind, data):
            async with turn:
                await ws.send(box.seal(bytes([kind]) + data))

        async def up():
            nonlocal on_the_way
            async for frame in ws:
                frame = box.open(frame)
                if frame[:1] == bytes([ACK]):
                    arrived = int.from_bytes(frame[1:5], "big")
                    on_the_way -= arrived
                    if live:
                        live.confirmed(arrived, full=not room.is_set())
                    if on_the_way < window():
                        room.set()
                    continue
                writer.write(frame[1:])
                await writer.drain()
                await send(ACK, (len(frame) - 1).to_bytes(4, "big"))

        async def down():
            nonlocal on_the_way
            while True:
                await room.wait()
                data = await reader.read(min(CHUNK, window() // 8))
                if not data:
                    return
                on_the_way += len(data)
                if live:
                    live.left(len(data))
                if on_the_way >= window():
                    room.clear()
                await send(DATA, data)

        jobs = [asyncio.ensure_future(up()), asyncio.ensure_future(down())]
        try:
            await asyncio.wait(jobs, return_when=asyncio.FIRST_COMPLETED)
        finally:
            self.streams -= 1
            for job in jobs:
                job.cancel()
            await asyncio.gather(*jobs, return_exceptions=True)
            writer.close()
            await ws.close()

    async def _phone_port(self, link):
        if link.phone_server is None:
            async def dial(reader, writer):
                sid = secrets.token_hex(16)
                future = self.loop.create_future()
                self.dialbacks[sid] = (link.fingerprint, future)
                try:
                    link.send({"type": "stream_open", "id": sid})
                    ws, box, done = await asyncio.wait_for(future, 15)
                except (OSError, asyncio.TimeoutError):
                    writer.close()
                    return
                finally:
                    self.dialbacks.pop(sid, None)
                try:
                    await self._pump(ws, box, reader, writer)
                finally:
                    done.set()
            link.phone_server = await asyncio.start_server(dial, "127.0.0.1", 0, limit=CHUNK)
        return link.phone_server.sockets[0].getsockname()[1]

    # ------------------------------------------------------------ on and off --
    def supervise(self):
        threading.Thread(target=self._supervise, name="internet-access", daemon=True).start()

    def _supervise(self):
        on = False
        while True:
            try:
                settings = load_settings()
                if bool(settings.get("wifi_link", True)) != bool(self.door):
                    self.listen_lan(not self.door)
                    self.log(f"Wi-Fi link: on port {self.lan_port}" if self.door else "Wi-Fi link is off")
                    self.on_change()
                wanted = bool(settings.get("remote_access"))
                if wanted != on:
                    self.listen(wanted)
                    on = wanted
                    self.log(f"Internet access is {'on' if on else 'off'}")
                    self.on_change()
                self._update_awake(settings)
            except Exception as error:  # noqa: BLE001 - keep watching the setting
                self.log(f"Internet access: {error}")
            time.sleep(3)

    def _update_awake(self, settings):
        """Opt-in, and only on mains power: a sleeping computer can't be reached."""
        wanted = bool(settings.get("remote_access") and settings.get("remote_access_awake")) and on_mains()
        self.awake.update(lambda: wanted, reason="PhoneLink internet access is on")


def on_mains(root="/sys/class/power_supply"):
    """True on mains power, or on a computer without a battery."""
    battery = False
    try:
        for name in os.listdir(root):
            with open(os.path.join(root, name, "type"), encoding="ascii") as f:
                kind = f.read().strip()
            if kind == "Battery":
                battery = True
            elif kind in ("Mains", "USB"):
                try:
                    with open(os.path.join(root, name, "online"), encoding="ascii") as f:
                        if f.read().strip() == "1":
                            return True
                except OSError:
                    pass
    except OSError:
        return False
    return not battery

