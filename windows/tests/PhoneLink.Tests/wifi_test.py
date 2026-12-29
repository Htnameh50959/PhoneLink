"""The real Windows listener, called by the Linux code: python3 wifi_test.py <PhoneLink.Tests program...>"""
import asyncio
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[3] / "desktop"))
import relay_crypto as crypto  # noqa: E402
import wifi_link  # noqa: E402

KEY, SECRET, OTHER = bytes(range(32)), b"s" * 32, b"x" * 32
bad = 0


def check(ok, what):
    global bad
    bad += not ok
    print("PASS " if ok else "FAIL ", what)


async def main():
    pc = await asyncio.create_subprocess_exec(*sys.argv[1:], "lan", stdin=asyncio.subprocess.PIPE,
                                              stdout=asyncio.subprocess.PIPE)
    said = []

    async def heard(start):
        while True:
            line = (await asyncio.wait_for(pc.stdout.readline(), 20)).decode().strip()
            assert line, "the program ended"
            said.append(line)
            if line.startswith(start):
                return line

    async def closed(reader):
        try:
            return await asyncio.wait_for(reader.read(), 5) == b""
        except ConnectionError:
            return True

    port = int((await heard("port")).split()[1])
    wire, _ = await wifi_link.call("127.0.0.1", port, KEY, {"open": "control"})
    check(await heard("in") == "in pixel control", "a phone with the key gets in")
    for size in (0, 5, wifi_link.MAX_FRAME - 1, wifi_link.MAX_FRAME, wifi_link.MAX_MESSAGE):
        message = bytes(i % 251 for i in range(size))
        _, back = await asyncio.wait_for(asyncio.gather(wire.send_message(message), wire.recv_message()), 20)
        check(back == message, f"a message of {size} bytes there and back")
    sealed = wire.box.seal(b"\0once")
    await wire.write_plain(sealed)
    check(await wire.recv_message() == b"once", "a frame")
    await wire.write_plain(sealed)
    check(await closed(wire.reader), "the same frame again ends it")

    wire, shake = await wifi_link.call("127.0.0.1", port, SECRET, {"open": "control"}, crypto.PAIR)
    check((await heard("in")).split()[-1] == shake.number, "pairing: both show the same six digits")
    wire.close()
    for key, purpose in ((OTHER, crypto.LAN), (KEY, crypto.RELAY), (KEY, crypto.PAIR), (SECRET, crypto.LAN)):
        try:
            await wifi_link.call("127.0.0.1", port, key, {"open": "control"}, purpose)
            check(False, "a wrong key is refused")
        except (crypto.RelayError, OSError):
            check(True, "a wrong key is refused")
    for frame in (b"\0\0\0\0", b"\xff\xff\xff\xff", (2049).to_bytes(4, "big"), b"\0\0\0\2[]", b"\0\0\0\1{",
                  b"\0\0\x07\xd0" + b"[" * 2000):
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        writer.write(frame)
        check(await closed(reader), f"nonsense gets no answer: {frame[:8]!r}")
        writer.close()
    idle = [await asyncio.open_connection("127.0.0.1", port) for _ in range(3)]
    await asyncio.sleep(0.2)
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    check(await closed(reader), "a fourth waiting caller is turned away")
    check(all([await closed(r) for r, _ in idle]), "and the slow ones hung up on")
    wire, _ = await wifi_link.call("127.0.0.1", port, KEY, {"open": "control"})
    await wire.send_message(b"hi")
    check(await wire.recv_message() == b"hi", "after all that it still works")
    wire.close()
    pc.stdin.close()
    await asyncio.wait_for(pc.wait(), 10)

asyncio.run(main())
print(f"{bad} failed")
sys.exit(bool(bad))
