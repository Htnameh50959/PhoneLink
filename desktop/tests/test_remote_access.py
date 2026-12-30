import asyncio
import json
import os
import socket
import threading
import time

import pytest

import relay_crypto as crypto
import remote_access

websockets = pytest.importorskip("websockets")
PHONE = "f" * 64


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Echo(threading.Thread):
    """Stands in for a transfer server: sends back what it gets, once."""

    def __init__(self):
        super().__init__(daemon=True)
        self.server = socket.create_server(("127.0.0.1", 0))
        self.port = self.server.getsockname()[1]
        self.start()

    def run(self):
        while True:
            conn, _ = self.server.accept()
            with conn:
                conn.sendall(b"got " + conn.recv(100))


@pytest.fixture
def relay(tmp_path):
    got = []
    access = remote_access.RemoteAccess(
        lambda _m: None, None,
        store=remote_access.Store(str(tmp_path / "remote.json")))
    access.relay_port = free_port()
    echo = Echo()
    access.transfer_port = lambda: echo.port
    access.on_message = lambda msg, link: got.append((msg, link.fingerprint))
    access.got = got
    access.held = []
    access.unlocked = type("Held", (), {"update": lambda self, wanted, reason: access.held.append(wanted())})()
    access.key = bytes.fromhex(access.store.key_for_phone(PHONE, "Test phone", "AA:BB:CC:DD:EE:FF"))
    access.start()

    async def serve():      # calls arrive straight here instead of through the Worker
        async def call(ws, *_path):
            await access._client(ws)
        return await websockets.serve(call, "127.0.0.1", access.relay_port, compression=None)
    server = asyncio.run_coroutine_threadsafe(serve(), access.loop).result(5)
    yield access
    access.loop.call_soon_threadsafe(server.close)


async def dial(access, opening, key=None):
    ws = await websockets.connect(f"ws://127.0.0.1:{access.relay_port}/", compression=None)
    shake = crypto.PhoneHandshake(key or access.key)
    await ws.send(shake.hello())
    proof, box = shake.finish(await ws.recv())
    await ws.send(proof)
    await ws.send(box.seal(json.dumps(opening).encode()))
    return ws, box


def until(check):
    end = time.time() + 5
    while not check() and time.time() < end:
        time.sleep(0.02)
    assert check()


def test_control_carries_what_bluetooth_does(relay):
    left = []
    relay.on_left = lambda: left.append(True)

    async def go():
        ws, box = await dial(relay, {"open": "control"})

        async def send(msg):
            await ws.send(box.seal(json.dumps(msg).encode()))
        for msg in ({"type": "hello", "fingerprint": "someone else"}, {"type": "auth_response"},
                    {"type": "p2p_request"}, {"type": "notification", "title": "x"}, {"type": "relay_ping", "t": 7}):
            await send(msg)
        assert json.loads(box.open(await ws.recv())) == {"type": "relay_pong", "t": 7}
        link = relay.links[PHONE]
        link.send({"type": "clipboard", "text": "é"})
        assert json.loads(box.open(await ws.recv()))["text"] == "é"
        with pytest.raises(OSError):
            link.send({"type": "remote_access", "key": "secret"})
        assert relay.held == [] and not relay.in_use()       # connected isn't in use
        await send({"type": "remote_use", "on": True})
        await asyncio.to_thread(until, lambda: relay.held == [True])
        await send({"type": "remote_use", "on": False})
        await asyncio.to_thread(until, lambda: relay.held == [True, False] and left == [True])
        await send({"type": "remote_use", "on": True})
        await asyncio.to_thread(until, relay.in_use)
        await ws.close()
    asyncio.run(go())
    until(lambda: not relay.links and left == [True, True])
    # who it is comes from the key, not from what it says
    assert relay.got == [({"type": "hello", "fingerprint": PHONE}, PHONE),
                         ({"type": "notification", "title": "x"}, PHONE)]


def test_tcp_reaches_the_transfer_server(relay):
    async def go():
        ws, box = await dial(relay, {"open": "tcp"})
        await ws.send(box.seal(b"\0hello"))
        assert box.open(await ws.recv()) == b"\1\0\0\0\5"      # arrived
        assert box.open(await ws.recv()) == b"\0got hello"
    asyncio.run(go())


def test_download_dials_back_to_the_phone(relay):
    async def go():
        ws, box = await dial(relay, {"open": "control"})
        await ws.send(box.seal(b'{"type": "relay_ping"}'))
        box.open(await ws.recv())      # registered
        peer = await asyncio.to_thread(relay.peer, PHONE)
        assert peer.ip == "127.0.0.1" and peer.fingerprint == PHONE
        reader, writer = await asyncio.open_connection(peer.ip, peer.port)
        asked = json.loads(box.open(await ws.recv()))
        assert asked["type"] == "stream_open"
        data, data_box = await dial(relay, {"open": "accept", "id": asked["id"]})
        writer.write(b"file bytes")
        assert data_box.open(await data.recv()) == b"\0file bytes"
        await data.send(data_box.seal(b"\0thanks"))
        assert await reader.read(100) == b"thanks"
        writer.close()
        await ws.close()
    asyncio.run(go())


def test_wrong_key_gets_nothing(relay):
    async def go():
        ws = await websockets.connect(f"ws://127.0.0.1:{relay.relay_port}/")
        await ws.send(crypto.PhoneHandshake(os.urandom(32)).hello())
        with pytest.raises(websockets.ConnectionClosed):
            await ws.recv()
        # knows the key's name (seen by Cloudflare) but not the key
        shake = crypto.PhoneHandshake(relay.key)
        ws = await websockets.connect(f"ws://127.0.0.1:{relay.relay_port}/")
        await ws.send(shake.hello())
        await ws.recv()
        await ws.send(json.dumps({"mac": "0" * 64}))
        with pytest.raises(websockets.ConnectionClosed):
            await ws.recv()
    asyncio.run(go())
    assert not relay.links and not relay.got


def test_replayed_frame_ends_the_link(relay):
    async def go():
        ws, box = await dial(relay, {"open": "control"})
        frame = box.seal(json.dumps({"type": "remote", "cmd": "media"}).encode())
        await ws.send(frame)
        await ws.send(frame)
        with pytest.raises(websockets.ConnectionClosed):
            await ws.recv()
    asyncio.run(go())
    until(lambda: len(relay.got) == 1)



def test_forgetting_a_phone_drops_its_key(relay):
    assert relay.store.key_for_phone(PHONE, "Test phone", "AA:BB:CC:DD:EE:FF") == relay.key.hex()
    assert os.stat(relay.store.path).st_mode & 0o777 == 0o600
    relay.forget(address="aa:bb:cc:dd:ee:ff")
    assert relay.store.keys() == {}




def test_mains_power(tmp_path):
    def supply(name, kind, online=None):
        (tmp_path / name).mkdir()
        (tmp_path / name / "type").write_text(kind + "\n")
        if online is not None:
            (tmp_path / name / "online").write_text(online + "\n")
    assert remote_access.on_mains(str(tmp_path))
    supply("BAT0", "Battery")
    supply("AC", "Mains", "0")
    assert not remote_access.on_mains(str(tmp_path))
    (tmp_path / "AC" / "online").write_text("1\n")
    assert remote_access.on_mains(str(tmp_path))



def test_screen_stream_waits_for_the_phone(relay):
    """No more than the window (and one chunk) is sent before the phone confirms any of it."""
    server = socket.create_server(("127.0.0.1", 0))
    relay.transfer_port = lambda: server.getsockname()[1]

    def flood():
        conn, _ = server.accept()
        with conn:
            assert conn.recv(100) == b"GET"
            try:
                while True:
                    conn.sendall(b"x" * 65536)
            except OSError:
                pass
    threading.Thread(target=flood, daemon=True).start()

    async def go():
        ws, box = await dial(relay, {"open": "screen"})
        await ws.send(box.seal(b"\0GET"))

        async def drain():
            total = 0
            while True:
                try:
                    frame = box.open(await asyncio.wait_for(ws.recv(), 0.4))
                    total += len(frame) - 1 if frame[0] == 0 else 0
                except asyncio.TimeoutError:
                    return total
        first = await drain()
        assert remote_access.SCREEN_WINDOW <= first < remote_access.SCREEN_WINDOW + 16 * 1024
        await ws.send(box.seal(b"\1" + (50_000).to_bytes(4, "big")))
        assert 50_000 - 16 * 1024 <= await drain() <= 50_000 + 16 * 1024
        await ws.close()
    asyncio.run(go())


def simulate(mbit, trip, seconds):
    """A sender that always fills the window, over a link with this speed and round trip."""
    now = [0.0]
    live = remote_access.LiveWindow(clock=lambda: now[0])
    flying, on_the_way, free_at, worst = [], 0, 0.0, 0.0
    while now[0] < seconds:
        while on_the_way < live.size:
            n = min(65536, live.size // 8)
            live.left(n)
            on_the_way += n
            free_at = max(free_at, now[0]) + n * 8 / 1e6 / mbit
            flying.append((free_at + trip, n, now[0]))
        at, n, left = flying.pop(0)
        now[0] = at
        on_the_way -= n
        live.confirmed(n, full=True)
        worst = max(worst, at - left)
    return live.size, worst


def test_live_window_follows_the_link():
    size, _worst = simulate(mbit=100, trip=0.15, seconds=10)
    assert size == remote_access.MAX_SCREEN_WINDOW
    size, worst = simulate(mbit=2, trip=0.1, seconds=30)      # slow: hardly any queue, so no lag
    assert size < 2 * remote_access.SCREEN_WINDOW and worst < 1.2


def test_picks_up_when_a_phone_calls(relay, monkeypatch):
    """The switchboard line: announces the rooms, and answers a call on its own connection."""
    seen = {}
    call = "ab" * 16

    async def worker(ws, path=None):
        path = path or getattr(ws, "path", None) or ws.request.path      # the last: websockets 14 and newer
        if path == "/pc":
            seen["rooms"] = json.loads(await ws.recv())["rooms"]
            await ws.send(json.dumps({"open": call}))
            await asyncio.sleep(3)
        else:
            seen["path"] = path
            seen["token"] = (getattr(ws, "request_headers", None) or ws.request.headers)["Authorization"]
    port = free_port()

    async def serve():
        return await websockets.serve(worker, "127.0.0.1", port)
    server = asyncio.run_coroutine_threadsafe(serve(), relay.loop).result(5)
    relay.store.set_relay(f"https://127.0.0.1:{port}", "secret")
    real = websockets.connect
    monkeypatch.setattr(websockets, "connect", lambda url, **k: real(url.replace("wss:", "ws:"), **k))
    relay.listen(True)
    until(lambda: "path" in seen)
    assert seen == {"rooms": [crypto.room_id(relay.key)], "path": f"/pc/{call}", "token": "Bearer secret"}
    assert relay.online
    relay.listen(False)
    relay.loop.call_soon_threadsafe(server.close)


def test_the_same_link_on_wifi(relay):
    import wifi_link
    relay.listen_lan(True)
    ready = []
    relay.on_ready = getattr(relay, "on_ready", None)
    port = relay.lan_port
    assert port

    async def go():
        wire, _ = await wifi_link.call("127.0.0.1", port, relay.key, {"open": "control"})

        async def send(msg):
            await wire.send_message(json.dumps(msg).encode())
        await send({"type": "hello", "fingerprint": "someone else"})
        await send({"type": "auth_response"})            # Bluetooth's own: not here
        await send({"type": "relay_ping", "t": 5})
        while True:
            msg = json.loads(await asyncio.wait_for(wire.recv_message(), 5))
            if msg.get("type") == "relay_pong":
                break
        assert msg["t"] == 5
        link = relay.links[PHONE]
        ready.append((link.route, link.lan))
        assert relay.peer(PHONE) is None                 # files go to the phone directly
        with pytest.raises((crypto.RelayError, OSError)):
            await wifi_link.call("127.0.0.1", port, os.urandom(32), {"open": "control"})
        wire.close()
    asyncio.run(go())
    assert ready == [("wifi", True)]
    until(lambda: relay.got)
    assert [(m["type"], m["fingerprint"], fp) for m, fp in relay.got] == [("hello", PHONE, PHONE)]
    until(lambda: PHONE not in relay.links)
    relay.listen_lan(False)
    assert not relay.lan_port


def test_wifi_needs_no_internet_access(relay, monkeypatch):
    monkeypatch.setattr(remote_access, "load_settings", lambda: {})
    assert relay.invitation(PHONE, "Test phone", "AA:BB:CC:DD:EE:FF")["enabled"] is False
    relay.listen_lan(True)
    msg = relay.invitation(PHONE, "Test phone", "AA:BB:CC:DD:EE:FF")
    assert msg["lan"] == relay.lan_port and msg["key"] == relay.key.hex() and not msg["enabled"] and "relay" not in msg
    relay.listen_lan(False)
