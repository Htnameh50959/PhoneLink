"""The internet link end to end: a stand-in for cloudflare/relay-worker, and the phone's side with PhoneLink's own crypto.
   python3 -B relay_test.py <PhoneLink/desktop folder> <dotnet> <PhoneLink.Tests.dll> <scratch folder>"""
import asyncio, hashlib, json, os, secrets, sys
src, dotnet, dll, tmp = sys.argv[1:5]; os.makedirs(tmp, exist_ok=True); os.environ["HOME"] = tmp; sys.dont_write_bytecode = True; sys.path.insert(0, src)
import websockets, relay_crypto as rc
from websockets.exceptions import ConnectionClosed, InvalidStatusCode
KEY = bytes.fromhex("5a" * 32); TOKEN = "t" * 64; bad = 0
def check(ok, what):
    global bad
    bad += not ok; print(("PASS  " if ok else "FAIL  ") + what, flush=True)

class Worker:
    pc = None; rooms = []; calls = {}; opened = 0
    async def gate(s, path, headers):
        if path.startswith("/pc") and headers.get("Authorization") != "Bearer " + TOKEN: return 403, [], b"no\n"
        if path.startswith("/pc/") and path[4:] not in s.calls: return 404, [], b"no such call\n"
        if path.startswith("/c/") and (s.pc is None or path[3:] not in s.rooms): return 503, [], b"offline\n"
    async def serve(s, ws, path):
        if path == "/pc":
            s.pc = ws; s.opened += 1
            try:
                async for m in ws: s.rooms = json.loads(m)["rooms"]
            except ConnectionClosed: pass
            finally: s.pc = None if s.pc is ws else s.pc
            return
        if path.startswith("/pc/"):
            phone, leg = s.calls[path[4:]]; await phone.send("go"); leg.set_result(ws)
            await s.copy(ws, phone); return
        call = secrets.token_hex(16); leg = asyncio.get_running_loop().create_future(); s.calls[call] = (ws, leg); await s.pc.send(json.dumps({"open": call}))
        other = await leg; await s.copy(ws, other)
    async def copy(s, a, b):
        try:
            async for m in a: await b.send(m)
        except ConnectionClosed: pass
        await b.close()

async def call(worker, key, opening):
    ws = await websockets.connect(f"ws://127.0.0.1:54410/c/{rc.room_id(KEY)}", compression=None, max_size=None); assert await asyncio.wait_for(ws.recv(), 8) == "go"
    shake = rc.PhoneHandshake(key); await ws.send(shake.hello()); mac, box = shake.finish(await asyncio.wait_for(ws.recv(), 8)); await ws.send(mac); await ws.send(box.seal(json.dumps(opening).encode())); return ws, box

async def main():
    w = Worker(); server = await websockets.serve(w.serve, "127.0.0.1", 54410, process_request=w.gate, compression=None, max_size=None)
    pc = await asyncio.create_subprocess_exec(dotnet, dll, "pc", tmp + "/pc", "http://127.0.0.1:54410", TOKEN, KEY.hex(), stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, limit=1 << 22); seen = []
    async def wait(word, t=12):
        async def go():
            while True:
                l = (await pc.stdout.readline()).decode().rstrip("\n")
                if not l and pc.returncode is not None: return None
                seen.append(l)
                if l.startswith(word): return l[len(word):].strip()
        try: return await asyncio.wait_for(go(), t)
        except asyncio.TimeoutError: print("  waited for", word, "| last:", seen[-5:]); return None
    def tell(s): pc.stdin.write((s + "\n").encode())
    try:
        check(await wait("log Internet: this computer can be reached") is not None, "the computer connects to the relay"); await asyncio.sleep(.2)
        check(w.rooms == [rc.room_id(KEY)], "and says where its phone calls")
        try: await call(w, b"x" * 32, {"open": "control"}); check(False, "a wrong key is refused")
        except (ConnectionClosed, rc.RelayError, asyncio.TimeoutError): check(await wait("log Internet: refused") is not None, "a wrong key is refused")
        ws, box = await call(w, KEY, {"open": "control"}); say = lambda **o: ws.send(box.seal(json.dumps(o).encode())); hear = lambda: asyncio.wait_for(ws.recv(), 8)
        await say(type="hello", phone="Pixel 8", fingerprint="not me", port=53318, capabilities=["ping"]); check(await wait("ready") == "Pixel 8 internet " + "f" * 64, "the phone is introduced, by its key and not by its word")
        check(json.loads(box.open(await hear()))["type"] == "pc_hello", "the computer greets it")
        await say(type="relay_ping", t=5); check(json.loads(box.open(await hear())) == {"type": "relay_pong", "t": 5}, "pings are answered")
        await say(type="p2p_offer", ssid="x"); await say(type="clipboard", text="héllo 😀"); check(json.loads(await wait("message"))["text"] == "héllo 😀", "messages arrive, Wi-Fi Direct ones don't")
        await say(type="remote_use", on=True); check(await wait("use") == "True", "it knows PhoneLink is open on the phone"); await say(type="remote_use", on=False); check(await wait("left") is not None, "and when it closes")

        data = os.urandom(5_000_000)       # an upload: phone -> our transfer server, through "tcp"
        t, tb = await call(w, KEY, {"open": "tcp"}); req = b"GET /api/notifybridge/v1/info HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n"; await t.send(tb.seal(b"\0" + req)); got, acked = b"", 0
        try:
            while True:
                f = tb.open(await asyncio.wait_for(t.recv(), 8))
                if f[0] == 1: acked += int.from_bytes(f[1:5], "big")
                else: got += f[1:]; await t.send(tb.seal(b"\1" + (len(f) - 1).to_bytes(4, "big")))
                if b"fingerprint" in got and acked: break
        except ConnectionClosed: pass
        check(b"200" in got[:20] and acked == len(req), f"the phone reaches the transfer server, and every byte is confirmed"); await t.close()

        tell("phone " + "f" * 64); port = int(await wait("port")); r, wr = await asyncio.open_connection("127.0.0.1", port); wr.write(b"GET /file"); await wr.drain()
        m = json.loads(box.open(await hear())); check(m["type"] == "stream_open", "for a download the computer asks the phone to call back")
        t, tb = await call(w, KEY, {"open": "accept", "id": m["id"]}); check(tb.open(await asyncio.wait_for(t.recv(), 8)) == b"\0GET /file", "and its request gets there")
        window, away, peak = 1 << 20, 0, 0
        async def send():
            nonlocal away, peak
            for i in range(0, len(data), 65536):
                part = data[i:i + 65536]
                while away + len(part) > window: await asyncio.sleep(.001)
                away += len(part); peak = max(peak, away); await t.send(tb.seal(b"\0" + part))
        async def acks():
            nonlocal away
            while True:
                f = tb.open(await t.recv()); away -= int.from_bytes(f[1:5], "big") if f[0] == 1 else 0
        a = asyncio.ensure_future(acks()); s = asyncio.ensure_future(send()); back = await asyncio.wait_for(r.readexactly(len(data)), 20); await s; a.cancel()
        check(hashlib.sha256(back).digest() == hashlib.sha256(data).digest(), "5 MB come back intact"); wr.close()

        t, tb = await call(w, KEY, {"open": "control"}); await t.send(tb.seal(json.dumps({"type": "hello", "phone": "Pixel 8"}).encode())); check(await wait("ready") is not None, "it can call again"); 
        try:
            while True: await asyncio.wait_for(ws.recv(), 5)
        except ConnectionClosed: check(True, "and its old line is closed")
        except asyncio.TimeoutError: check(False, "and its old line is closed")
        n = w.opened; await w.pc.close(); await asyncio.sleep(3.5); check(w.opened == n + 1, "a dropped switchboard line comes back")
        bent = bytearray(tb.seal(b'{"type":"clipboard","text":"bad"}')); bent[3] ^= 1; await t.send(bytes(bent)); check(await wait("ended") is not None and not any("bad" in s for s in seen if s.startswith("message")), "a changed frame ends the call")
    finally:
        if pc.returncode is None: pc.kill()
        server.close()
    print("the internet link:", "all passed" if not bad else f"{bad} FAILED", flush=True)
try: asyncio.run(asyncio.wait_for(main(), 55))
except Exception as e: bad += 1; print("FAIL ", repr(e))
os._exit(bad)
