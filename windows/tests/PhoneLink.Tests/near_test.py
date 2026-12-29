"""Windows' whole link for a phone on the same Wi-Fi, called by the Linux code: python3 near_test.py <PhoneLink.Tests program...>"""
import asyncio
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[3] / "desktop"))
import wifi_link  # noqa: E402

KEY = bytes(range(32))
bad = 0


def check(ok, what):
    global bad
    bad += not ok
    print("PASS " if ok else "FAIL ", what)


async def main():
    pc = await asyncio.create_subprocess_exec(*sys.argv[1:], "near", stdin=asyncio.subprocess.PIPE,
                                              stdout=asyncio.subprocess.PIPE, limit=1 << 23)
    said = []

    async def heard(start):
        while True:
            line = (await asyncio.wait_for(pc.stdout.readline(), 10)).decode().strip()
            assert line, f"the program ended: {said}"
            said.append(line)
            if line.startswith(start):
                return line

    port = int((await heard("port")).split()[1])

    async def call():
        wire, _ = await wifi_link.call("127.0.0.1", port, KEY, {"open": "control"})

        async def send(message):
            await wire.send_message(json.dumps(message).encode())
        await send({"type": "hello", "phone": "Pixel", "fingerprint": "someone else", "capabilities": []})
        return wire, send

    async def answer(wire):
        got = await asyncio.wait_for(wire.recv_message(), 5)
        return got and json.loads(got)

    wire, send = await call()
    check(await heard("ready") == "ready Pixel lan=True far=False " + "f" * 64, "it is the phone its key says")
    check(await answer(wire) == {"type": "pc_hello", "os": "windows"}, "it hears what the computer runs")
    await send({"type": "relay_ping", "t": 7})
    check(await answer(wire) == {"type": "relay_pong", "t": 7}, "a ping is answered")
    await send({"type": "remote_use", "on": True})
    check(await heard("use") == "use True", "in use")
    await send({"type": "auth_response"})
    await send({"type": "remote_input", "text": "x" * 2_000_000})
    check('"remote_input"' in (await heard("message"))[:60], "messages arrive, Bluetooth's own don't")
    again, _ = await call()
    check(await answer(again) == {"type": "pc_hello", "os": "windows"}, "a second call takes over")
    check(await answer(wire) is None, "and the first is closed")
    pc.stdin.write(b"forget\n")
    check(await answer(again) is None, "a forgotten phone is hung up on")
    check("message leaked" not in said, "Wi-Fi Direct isn't arranged here")
    pc.stdin.close()
    await asyncio.wait_for(pc.wait(), 10)

asyncio.run(main())
print(f"{bad} failed")
sys.exit(bool(bad))
