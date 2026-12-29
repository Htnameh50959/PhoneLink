"""The Wi-Fi link's handshake and frames (wifi_link.py, LanSocket.java), and that the three languages agree."""
import asyncio
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent))
import relay_crypto as crypto  # noqa: E402
import wifi_link  # noqa: E402

VECTORS = HERE.parents[1] / "tests/vectors"
JAVA = HERE.parents[1] / "android/app/src/main/java/com/notifybridge"
KEY, OTHER, SECRET = bytes(range(32)), b"x" * 32, b"s" * 32
CASES = {"relay": crypto.RELAY, "lan": crypto.LAN, "pair": crypto.PAIR}


def vectors():
    return {**json.loads((VECTORS / "relay.json").read_text()), **json.loads((VECTORS / "wifi_link.json").read_text())}


def run(coroutine):
    return asyncio.run(asyncio.wait_for(coroutine, 30))


class Computer:
    """A door on this computer only, that keeps what it was told."""

    def __init__(self, use=None):
        self.said, self.opened, self.use = [], [], use
        keys = {crypto.key_id(KEY, crypto.LAN): (KEY, crypto.LAN, "pixel"),
                crypto.key_id(SECRET, crypto.PAIR): (SECRET, crypto.PAIR, "new")}
        self.door = wifi_link.Door(self.said.append, keys.get, self._opened)

    async def _opened(self, wire, who, opening, shake):
        self.opened.append((who, opening, shake.number))
        if self.use:
            await self.use(wire)
            return
        while (message := await wire.recv_message()) is not None:
            await wire.send_message(message)

    async def __aenter__(self):
        await self.door.start("127.0.0.1")
        self.port = self.door.port
        return self

    async def __aexit__(self, *_):
        await self.door.stop()


async def raw(port, *frames):
    """Say something as it is; what comes back until the computer closes."""
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    got = b""
    try:
        for frame in frames:
            writer.write(frame)
        await writer.drain()
        got = await asyncio.wait_for(reader.read(), 5)
    except ConnectionError:
        pass
    writer.close()
    return got


def framed(data):
    data = data if isinstance(data, bytes) else data.encode()
    return len(data).to_bytes(4, "big") + data


# ---------------------------------------------------------------- vectors --
@pytest.mark.parametrize("name", CASES)
def test_python_matches_the_vectors(name):
    v, purpose = vectors()[name], CASES[name]
    private = serialization.load_der_private_key(crypto.unb64(v["pc_private"]), None)
    pc = crypto.PcHandshake(lambda kid: bytes.fromhex(v["key"]) if kid == v["kid"] else None, purpose)
    pc._own = lambda: (private, v["pc_pub"], v["pc_nonce"])
    answer = json.loads(pc.answer(json.dumps({"kid": v["kid"], "nonce": v["phone_nonce"], "pub": v["phone_pub"]})))
    assert answer == {"nonce": v["pc_nonce"], "pub": v["pc_pub"], "mac": v["pc_proof"]}
    box = pc.finish(json.dumps({"mac": v["phone_proof"], "reveal": v.get("reveal")}))
    for plain, sealed in v["frames_to_pc"]:
        assert box.open(bytes.fromhex(sealed)).hex() == plain
    for plain, sealed in v["frames_to_phone"]:
        assert box.seal(bytes.fromhex(plain)).hex() == sealed
    assert pc.number == (v["number"] if name == "pair" else None)


@pytest.fixture(scope="module")
def java(tmp_path_factory):
    if not shutil.which("javac"):
        pytest.skip("needs a JDK")
    folder = tmp_path_factory.mktemp("lan")
    (folder / "Ask.java").write_text('''package com.notifybridge;
import java.net.Socket; import java.util.Arrays; import java.util.Base64; import java.security.*; import java.security.spec.*;
class Ask {
  static byte[] hex(String s) { byte[] b = new byte[s.length() / 2]; for (int i = 0; i < b.length; i++) b[i] = (byte) Integer.parseInt(s.substring(i * 2, i * 2 + 2), 16); return b; }
  static byte[] b64(String s) { return Base64.getDecoder().decode(s); }
  public static void main(String[] a) throws Exception {
    RelayCrypto.Purpose p = RelayCrypto.Purpose.valueOf(a[1]);
    if (a[0].equals("vector")) {
      KeyFactory f = KeyFactory.getInstance("EC");
      KeyPair pair = new KeyPair(f.generatePublic(new X509EncodedKeySpec(b64(a[4]))), f.generatePrivate(new PKCS8EncodedKeySpec(b64(a[3]))));
      byte[] reveal = a[5].isEmpty() ? new byte[32] : b64(a[5]);
      if (a[5].isEmpty()) {     // the relay's vector is from before nonces were hashes
        KeyAgreement k = KeyAgreement.of(pair.getPrivate(), a[7]);
        byte[][] d = RelayCrypto.derive(p, hex(a[2]), k.shared, RelayCrypto.keyId(hex(a[2]), p), a[10], a[4], a[6], a[7]);
        System.out.println(RelayCrypto.hex(d[2]) + " " + RelayCrypto.hex(d[3]) + " null"); return;
      }
      RelayCrypto.Handshake h = new RelayCrypto.Handshake(hex(a[2]), p, pair, reveal);
      RelayCrypto.Box box = h.finish(a[6], a[7], a[8]);
      System.out.println(h.kid + " " + h.nonce + " " + h.pub + " " + h.proof() + " " + h.number());
      for (String s : a[9].split(",")) { byte[] d = hex(s.substring(1)); if (s.charAt(0) == 's') System.out.println(RelayCrypto.hex(box.seal(d, d.length))); else System.out.println(RelayCrypto.hex(box.open(d))); }
      return;
    }
    try (LanSocket s = new LanSocket(new Socket("127.0.0.1", Integer.parseInt(a[3])), hex(a[2]), p, "{\\"open\\":\\"control\\"}")) {
      System.out.println("in " + s.number);
      for (int n : new int[]{0, 5, LanSocket.MAX_FRAME - 1, LanSocket.MAX_FRAME, LanSocket.MAX_MESSAGE}) {
        byte[] m = new byte[n]; Arrays.fill(m, (byte) 7); if (n > 1) m[n - 1] = 9;
        s.sendMessage(m); System.out.println(Arrays.equals(m, s.receiveMessage()));
      }
      try { s.sendMessage(new byte[LanSocket.MAX_MESSAGE + 1]); } catch (java.io.IOException e) { System.out.println("too long"); }
    } catch (java.io.IOException e) { System.out.println("refused " + e.getMessage()); }
  }
  static final class KeyAgreement { byte[] shared; static KeyAgreement of(PrivateKey k, String pub) throws Exception { javax.crypto.KeyAgreement g = javax.crypto.KeyAgreement.getInstance("ECDH"); g.init(k); g.doPhase(KeyFactory.getInstance("EC").generatePublic(new X509EncodedKeySpec(b64(pub))), true); KeyAgreement r = new KeyAgreement(); r.shared = g.generateSecret(); return r; } }
}''')
    subprocess.run(["javac", "-encoding", "UTF-8", "-d", folder, JAVA / "RelayCrypto.java", JAVA / "LanSocket.java",
                    folder / "Ask.java"], check=True)
    return ["java", "-cp", str(folder), "com.notifybridge.Ask"]


@pytest.mark.parametrize("name", CASES)
def test_the_phone_matches_the_vectors(java, name):
    v = vectors()[name]
    frames = ",".join(["s" + plain for plain, _ in v["frames_to_pc"]] + ["o" + sealed for _, sealed in v["frames_to_phone"]])
    out = subprocess.run([*java, "vector", CASES[name].label.split("-")[1].upper(), v["key"], v["phone_private"],
                          v["phone_pub"], v.get("reveal", ""), v["pc_nonce"], v["pc_pub"], v["pc_proof"], frames,
                          v["phone_nonce"]], check=True, capture_output=True, text=True).stdout.split("\n")[:-1]
    if name == "relay":
        assert out == [f"{v['pc_proof']} {v['phone_proof']} null"]
        return
    number = v["number"] if name == "pair" else "null"
    assert out[0] == f"{v['kid']} {v['phone_nonce']} {v['phone_pub']} {v['phone_proof']} {number}"
    assert out[1:] == [sealed for _, sealed in v["frames_to_pc"]] + [plain for plain, _ in v["frames_to_phone"]]


def test_the_phone_talks_to_the_computer(java):
    async def go(purpose, key):
        async with Computer() as pc:
            phone = await asyncio.create_subprocess_exec(*java, "dial", purpose, key.hex(), str(pc.port),
                                                         stdout=subprocess.PIPE)
            out = (await phone.communicate())[0].decode().split("\n")[:-1]
            return out, pc
    out, pc = run(go("LAN", KEY))
    assert out == ["in null", "true", "true", "true", "true", "true", "too long"]
    assert pc.opened == [("pixel", {"open": "control"}, None)]
    out, pc = run(go("PAIR", SECRET))
    assert out[0] == f"in {pc.opened[0][2]}" and len(pc.opened[0][2]) == 6       # both show the same number
    for purpose, key in (("LAN", OTHER), ("RELAY", KEY), ("PAIR", KEY)):
        out, pc = run(go(purpose, key))
        assert out == ["refused The computer refused this phone's key"] and not pc.opened


def test_the_phone_refuses_a_computer_without_the_key(java):
    """Somebody else on the Wi-Fi answers with a handshake of its own key."""
    async def go(change):
        async def answer(reader, writer):
            wire = wifi_link.Wire(reader, writer)
            hello = (await wire.read_plain()).decode()
            await wire.write_plain(change(crypto.PcHandshake(lambda kid: OTHER, crypto.LAN).answer(hello)).encode())
            answers.append(await wire.read_plain())
            writer.close()
        answers = []
        server = await asyncio.start_server(answer, "127.0.0.1", 0)
        phone = await asyncio.create_subprocess_exec(*java, "dial", "LAN", KEY.hex(),
                                                     str(server.sockets[0].getsockname()[1]), stdout=subprocess.PIPE)
        out = (await phone.communicate())[0].decode()
        server.close()
        return out, answers
    for change in (lambda a: a, lambda a: "{}", lambda a: a.replace('"nonce": "', '"nonce": " ')):
        out, answers = run(go(change))
        assert out == "refused Couldn't verify the computer\n" and answers == [None]      # it sent no proof


# ----------------------------------------------------------------- attacks --
def test_wrong_keys_and_other_handshakes_get_no_answer():
    async def go():
        async with Computer() as pc:
            for key, purpose in ((OTHER, crypto.LAN), (KEY, crypto.RELAY), (KEY, crypto.PAIR), (SECRET, crypto.LAN)):
                with pytest.raises((crypto.RelayError, OSError)):
                    await wifi_link.call("127.0.0.1", pc.port, key, {"open": "control"}, purpose)
                hello = crypto.PhoneHandshake(key, purpose).hello()
                assert await raw(pc.port, framed(hello)) == b""
            good = crypto.PhoneHandshake(KEY, crypto.LAN)
            for hello in ("[]", "null", "\"x\"", "{", "[" * 2000, b"\xff\xfe", json.dumps({"kid": [1]}),
                          good.hello().replace('"nonce": "', '"nonce": " '),
                          json.dumps({**json.loads(good.hello()), "nonce": crypto.b64(b"short")}),
                          json.dumps({**json.loads(good.hello()), "pub": crypto.b64(b"0" * 91)}),
                          json.dumps({**json.loads(good.hello()), "pub": crypto.b64(crypto.P256 + b"1" * 64)})):
                assert await raw(pc.port, framed(hello)) == b""
            assert not pc.opened and not pc.door.waiting
            wire, _ = await wifi_link.call("127.0.0.1", pc.port, KEY, {"open": "control"})     # and it still works
            await wire.send_message(b"hi")
            assert await wire.recv_message() == b"hi"
            wire.close()
    run(go())


def test_a_proof_of_another_conversation_is_worthless():
    async def go():
        async with Computer() as pc:
            for reveal_only in (False, True):
                shake = crypto.PhoneHandshake(SECRET if reveal_only else KEY, crypto.PAIR if reveal_only else crypto.LAN)
                wire = wifi_link.Wire(*await asyncio.open_connection("127.0.0.1", pc.port))
                await wire.write_plain(shake.hello().encode())
                proof = json.loads(shake.finish((await wire.read_plain()).decode())[0])
                if reveal_only:
                    proof["reveal"] = crypto.b64(b"r" * 32)       # another number than it promised
                else:
                    recorded = proof["mac"]
                    proof["mac"] = recorded[::-1]
                await wire.write_plain(json.dumps(proof).encode())
                assert await asyncio.wait_for(wire.reader.read(), 5) == b""
                wire.close()
            assert not pc.opened
    run(go())


class Tapped:
    """A phone that is let in, whose raw frames can be tampered with."""

    def __init__(self, port):
        self.port = port

    async def __aenter__(self):
        self.wire, _ = await wifi_link.call("127.0.0.1", self.port, KEY, {"open": "control"})
        return self

    async def __aexit__(self, *_):
        self.wire.abort()

    async def ends(self):
        try:
            return await asyncio.wait_for(self.wire.reader.read(), 5)
        except ConnectionError:
            return b""


def test_changed_reordered_reflected_and_cut_frames_end_it():
    async def go():
        async with Computer() as pc:
            async with Tapped(pc.port) as t:                                            # changed
                sealed = bytearray(t.wire.box.seal(b"\0hello"))
                sealed[2] ^= 1
                await t.wire.write_plain(bytes(sealed))
                assert await t.ends() == b""
            async with Tapped(pc.port) as t:                                            # out of order
                first, second = t.wire.box.seal(b"\0one"), t.wire.box.seal(b"\0two")
                await t.wire.write_plain(second)
                assert await t.ends() == b""
            async with Tapped(pc.port) as t:                                            # its own answer sent back
                await t.wire.send_message(b"hello")
                back = await t.wire.read_plain(100)
                await t.wire.write_plain(back)
                assert await t.ends() == b""
            async with Tapped(pc.port) as t:                                            # too large, announced only
                t.wire.writer.write((wifi_link.MAX_FRAME + 17).to_bytes(4, "big"))
                assert await t.ends() == b""
            async with Tapped(pc.port) as t:                                            # more parts than allowed
                for _ in range(5):
                    await t.wire.send(b"\1" + b"x" * (wifi_link.MAX_FRAME - 1))
                assert await t.ends() == b""
            async with Tapped(pc.port) as t:                                            # an unknown kind
                await t.wire.send(b"\7hello")
                assert await t.ends() == b""
            async with Tapped(pc.port) as t:                                            # cut in the middle
                t.wire.writer.write((50).to_bytes(4, "big") + b"half")
                t.wire.writer.write_eof()
                assert await t.ends() == b""
            async with Tapped(pc.port) as t:
                await t.wire.send_message(b"still fine")
                assert await t.wire.recv_message() == b"still fine"
    run(go())


def test_a_repeated_message_arrives_once():
    got = []

    async def use(wire):
        while (message := await wire.recv_message()) is not None:
            got.append(message)

    async def go():
        async with Computer(use) as pc:
            async with Tapped(pc.port) as t:
                sealed = t.wire.box.seal(b"\0lock the screen")
                await t.wire.write_plain(sealed)
                await t.wire.write_plain(sealed)
                assert await t.ends() == b""
    run(go())
    assert got == [b"lock the screen"]


def test_before_the_proof_only_small_frames_a_few_callers_and_ten_seconds(monkeypatch):
    async def go():
        async with Computer() as pc:
            for size in (0, wifi_link.MAX_HELLO + 1, 0xFFFFFFFF):
                assert await raw(pc.port, size.to_bytes(4, "big")) == b""
            idle = [await asyncio.open_connection("127.0.0.1", pc.port) for _ in range(3)]
            await asyncio.sleep(0.2)
            assert await raw(pc.port, framed(crypto.PhoneHandshake(KEY, crypto.LAN).hello())) == b""     # a 4th here
            assert pc.door.waiting == {"127.0.0.1": 3}
            pc.door.waiting = {"127.0.0.1": 2, "other": 6}                                               # the 9th of all
            assert await raw(pc.port, framed(crypto.PhoneHandshake(KEY, crypto.LAN).hello())) == b""
            pc.door.waiting = {"127.0.0.1": 3}
            for reader, _ in idle:
                assert await asyncio.wait_for(reader.read(), 5) == b""                                   # too slow
            assert not pc.door.waiting
            async with Tapped(pc.port) as t:                                                             # room again
                await asyncio.sleep(1.2)                                                                 # no limit now
                await t.wire.send_message(b"hi")
                assert await t.wire.recv_message() == b"hi"
    monkeypatch.setattr(wifi_link, "HANDSHAKE_S", 1)
    run(go())
