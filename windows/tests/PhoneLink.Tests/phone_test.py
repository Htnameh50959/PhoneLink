"""Pretends to be the phone, using PhoneLink's own Python code, against `PhoneLink.Tests pc`.
   python3 -B phone_test.py <PhoneLink/desktop folder> <dotnet> <PhoneLink.Tests.dll> <scratch folder>"""
import sys, os, json, socket, subprocess, threading, queue, hashlib, time, http.client
src, dotnet, dll, tmp = sys.argv[1:5]
os.makedirs(tmp, exist_ok=True); os.environ["HOME"] = tmp; sys.dont_write_bytecode = True; sys.path.insert(0, src)
import session, filetransfer as ft
ft.PORT = 55318; ft.ID_PATH = tmp + "/id.json"; ft.RECEIVE_DIR = tmp + "/phone-in"; ft.local_ips = lambda: ["127.0.0.1"]
bad = 0
def check(ok, what):
    global bad
    bad += not ok; print(("PASS  " if ok else "FAIL  ") + what, flush=True)
pc = subprocess.Popen([dotnet, dll, "pc", tmp + "/pc"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)
q = queue.Queue(); threading.Thread(target=lambda: [q.put(l.rstrip("\n")) for l in pc.stdout], daemon=True).start()
seen = []
def wait(word, t=15):
    end = time.time() + t
    while time.time() < end:
        try: l = q.get(timeout=.2)
        except queue.Empty: continue
        seen.append(l)
        if l.startswith(word): return l[len(word):].strip()
    print("  waited for", word, "| last:", seen[-4:]); return None
def tell(s): pc.stdin.write(s + "\n"); pc.stdin.flush()
class Link:
    def __init__(s): s.s = socket.create_connection(("127.0.0.1", 54400)); s.f = s.s.makefile("r"); s.s.settimeout(8)
    def read(s):
        l = s.f.readline(); return json.loads(l) if l else None
    def send(s, **o): s.s.sendall((json.dumps(o) + "\n").encode())
wait("log Files", 20)
try:
    a = Link().read(); check(a["type"] == "auth_failed", "an unknown phone is turned away"); wait("ended")
    tell("code"); code = session.parse_code(wait("code"))
    check(bool(code and not code["error"] and code["name"] == "Test PC"), "PhoneLink's own code reads the pairing code")
    check(code["raw"].count("|") == 3 and code["expires"] is None, "the code has no expiry for a phone with another clock to refuse")
    tell("used"); check(wait("used") == "nobody True", "the computer keeps the time itself")
    k = Link(); k.send(type="hello", phone="Pixel 8", fingerprint="f" * 64); n = k.read()["nonce"]
    k.send(type="input", e="move", dx=5, dy=5)
    k.send(type="auth_response", nonce=n, mac="0" * 64)
    check(k.read()["type"] == "auth_failed", "a wrong key fails at once"); check(wait("ended") == "wrong key" and not any(s.startswith("message") for s in seen), "and nothing it sent was acted on")
    node = ft.TransferNode(lambda *_: None, lambda *_: None, lambda fp: fp == "c" * 64); node._ask = lambda *_: True; node.start(); me = node.me.fingerprint
    def connect():
        k = Link(); n = k.read()["nonce"]
        k.send(type="hello", phone="Pixel 8", fingerprint=me, port=node.me.port, ips=["127.0.0.1"], capabilities=["ping"])
        k.send(type="auth_response", nonce=n, mac=session.response_mac(code["secret"], n, code["address"])); return k, k.read(), n
    k, ok, n = connect()
    check(ok["type"] == "auth_ok" and ok["mac"] == session.server_mac(code["secret"], n), "the right key works, and the computer proves itself too")
    check(wait("ready") == "Pixel 8", "the phone is introduced")
    k.s.shutdown(2); wait("ended"); k, ok, _ = connect(); check(ok["type"] == "auth_ok" and wait("ready") is not None, "it reconnects with the same key, without a new code")
    k.s.shutdown(2); wait("ended"); k = Link(); n = k.read()["nonce"]; k.send(type="auth_response", nonce="0" * 32, mac="0" * 64)
    k.send(type="auth_response", nonce=n, mac=session.response_mac(code["secret"], n, code["address"])); check(k.read()["type"] == "auth_ok", "a late reply to a dropped connection does no harm")
    tell("code"); code = session.parse_code(wait("code")); k.s.shutdown(2); wait("ended"); k, ok, _ = connect(); wait("ready"); tell("used")
    check(ok["type"] == "auth_ok" and wait("used") == "11:22:33:44:55:66 False", "a phone that was paired before can use a new code, and the computer notices")
    k.s.shutdown(2); wait("ended"); k = Link(); n = k.read()["nonce"]; k.send(type="hello", phone="Pixel 8", fingerprint=me, port=node.me.port, ips=["127.0.0.1"], capabilities=["ping"])
    k.send(type="notification", key="1", title="early"); k.send(type="auth_response", nonce=n, mac=session.response_mac(code["secret"], n, code["address"])); k.read()
    check(json.loads(wait("message") or "{}").get("title") == "early", "a notification sent before the key was checked is shown after it")
    k.send(type="clipboard", text="héllo 😀"); check(json.loads(wait("message"))["text"] == "héllo 😀", "messages arrive")

    big, small = tmp + "/big.bin", tmp + "/a file é.txt"
    open(big, "wb").write(os.urandom(60 << 20)); open(small, "w").write("hi"); open(tmp + "/empty", "w").close()
    sha = lambda p: hashlib.sha256(open(p, "rb").read()).hexdigest()
    peer = ft.Peer("127.0.0.1", {"port": 54318, "alias": "pc"})
    t = time.time(); node.send(peer, [big, small, tmp + "/empty"]); mb = 60 / (time.time() - t); wait("received")
    inn = tmp + "/pc/in/"; check(all(sha(inn + os.path.basename(p)) == sha(p) for p in (big, small, tmp + "/empty")), f"three files arrive intact ({mb:.0f} MB/s)")
    check(not [f for f in os.listdir(inn) if ".part" in f], "no leftovers"); node.send(peer, [small]); wait("received"); check(os.path.exists(inn + "a file é (1).txt"), "a second copy gets a new name")
    node.send(peer, [small, big], open_there=True); wait("received"); node.send(peer, [small]); wait("received"); node.send(peer, [small], open_there=True); wait("received"); mark = len(seen)
    check(wait("arrived") == "a file é (4).txt" and not [l for l in seen[:mark] if l.startswith("arrived")], "\"open it there\" arrives with a single file, and only when asked for")
    open(tmp + "/no.bin", "wb").write(b"x")
    try: node.send(peer, [tmp + "/no.bin"]); check(False, "declining works")
    except OSError as e: check("403" in str(e) and not os.path.exists(inn + "no.bin"), "declined files aren't saved")
    tell("expect " + tmp + "/pc/chosen"); wait("ok"); node.send(peer, [tmp + "/no.bin"]); wait("received"); check(os.path.exists(tmp + "/pc/chosen/no.bin"), "a folder chosen on the phone is used, without asking")
    def raw(m, path, body=None):
        c = http.client.HTTPConnection("127.0.0.1", 54318, timeout=10); c.request(m, ft.API + path, body); r = c.getresponse(); d = r.read(); return r.status, json.loads(d) if d else {}
    f = lambda who, name="r.bin", h="", size=1000: json.dumps({"info": {"fingerprint": who, "alias": "x"}, "files": {"1": {"fileName": name, "size": size, "sha256": h}}})
    check(raw("POST", "/prepare-upload", f("e" * 64))[0] == 403, "strangers can't send"); check(raw("GET", "/nothing")[0] == 404, "unknown pages: 404"); check(raw("POST", "/prepare-upload", "{broken")[0] == 400, "broken requests: 400")
    data = os.urandom(1000); h = hashlib.sha256(data).hexdigest()
    s = raw("POST", "/prepare-upload", f(me, h=h))[1]; u = f"?sessionId={s['sessionId']}&fileId=1&token={s['files']['1']}"
    x = socket.create_connection(("127.0.0.1", 54318)); x.sendall(f"POST {ft.API}/upload{u} HTTP/1.1\r\nContent-Length: 1000\r\n\r\n".encode() + data[:400]); time.sleep(.3); x.close(); time.sleep(.5)
    check(raw("GET", "/offset" + u)[1].get("offset") == 400, "a dropped connection keeps what arrived"); check(raw("GET", "/offset" + u[:-1] + "x")[0] == 403, "only with the right token")
    s = raw("POST", "/prepare-upload", f(me, h=h))[1]; u = f"?sessionId={s['sessionId']}&fileId=1&token={s['files']['1']}"; at = raw("GET", "/offset" + u)[1]["offset"]
    check(at == 400 and raw("POST", f"/upload{u}&offset=400", data[400:])[0] == 200 and open(inn + "r.bin", "rb").read() == data, "sending it again carries on from there")
    s = raw("POST", "/prepare-upload", f(me, "d.bin", h))[1]; u = f"?sessionId={s['sessionId']}&fileId=1&token={s['files']['1']}"
    check(raw("POST", "/upload" + u, b"z" * 1000)[0] == 422 and not os.path.exists(inn + "d.bin"), "damaged files are thrown away")
    s = raw("POST", "/prepare-upload", f(me, "..\\..\\esc.txt", "", 1))[1]; u = f"?sessionId={s['sessionId']}&fileId=1&token={s['files']['1']}"; raw("POST", "/upload" + u, b"1"); check(os.path.exists(inn + "esc.txt"), "a name can't lead out of the folder")

    tell("send " + "|".join([big, small, tmp + "/empty"])); r = wait("sent", 30); out = tmp + "/phone-in/"
    check(r is not None and r.startswith("ok") and all(sha(out + os.path.basename(p)) == sha(p) for p in (big, small, tmp + "/empty")), f"sending to the phone works ({r})")
    node._ask = lambda *_: False; tell("send " + small); r = wait("sent", 30); check(r is not None and "didn't accept" in r, "and says so when the phone declines")
finally: pc.kill()
print("phonelink with a phone:", "all passed" if not bad else f"{bad} FAILED", flush=True); os._exit(bad)
