"""
The phone's encrypted link over the same Wi-Fi (or cable, hotspot, Wi-Fi Direct),
for when Bluetooth isn't there. (Files and the live picture go to the transfer
server directly, as they do next to Bluetooth.)

The phone always calls: a TCP connection to our port, then frames of a 4-byte
length and that many bytes. The first three are the handshake of relay_crypto.py
with the key this phone got over Bluetooth; everything after is encrypted. The first
of it is {"open":"control"}: then come the messages Bluetooth would carry. Each frame
starts with LAST or MORE, as a long message comes in parts.

Whoever can't prove a key gets no answer and no reason, and there is room for only
a few such callers at once.
"""

import asyncio
import json

import relay_crypto as crypto

HANDSHAKE_S = 10
MAX_WAITING, MAX_WAITING_EACH = 8, 3      # callers that haven't proved a key yet: all, and per address
MAX_HELLO = 2048                          # a frame before that
MAX_FRAME = 1 << 20                       # and after, plus the 16 bytes of the cipher
MAX_MESSAGE = 4 << 20
LAST, MORE = b"\0", b"\1"
PORTS = (53321, 53322, 53323, 0)          # the first free one; the phone is told which


class Wire:
    """Frames on a TCP connection; encrypted once ``box`` is set."""

    def __init__(self, reader, writer):
        self.reader, self.writer = reader, writer
        self.box = None
        self._turn = asyncio.Lock()       # frames must leave in the order they were sealed

    async def read_plain(self, most=MAX_HELLO):
        """One frame, or None when the other side closed between two frames."""
        try:
            head = await self.reader.readexactly(4)
        except asyncio.IncompleteReadError as error:
            if error.partial:
                raise OSError("the connection was cut") from error
            return None
        size = int.from_bytes(head, "big")
        if not 0 < size <= most:          # before any memory is set aside for it
            raise crypto.RelayError("a frame of the wrong size")
        try:
            return await self.reader.readexactly(size)
        except asyncio.IncompleteReadError as error:
            raise OSError("the connection was cut") from error

    async def write_plain(self, data):
        self.writer.write(len(data).to_bytes(4, "big") + data)
        await self.writer.drain()

    async def recv(self):
        data = await self.read_plain(MAX_FRAME + 16)
        return None if data is None else self.box.open(data)

    async def send(self, data):
        if len(data) > MAX_FRAME:
            raise ValueError("too much for one frame")
        async with self._turn:
            await self.write_plain(self.box.seal(data))

    async def recv_message(self):
        """A message of the control connection, put together again."""
        parts, size = [], 0
        while True:
            frame = await self.recv()
            if frame is None:
                if parts:
                    raise OSError("the connection was cut")
                return None
            size += len(frame) - 1
            if frame[:1] not in (LAST, MORE) or size > MAX_MESSAGE:
                raise crypto.RelayError("a message of the wrong kind or size")
            parts.append(frame[1:])
            if frame[:1] == LAST:
                return b"".join(parts)

    async def send_message(self, data):
        if len(data) > MAX_MESSAGE:
            raise ValueError("the message is too long")
        step = MAX_FRAME - 1
        for at in range(0, max(len(data), 1), step):
            await self.send((MORE if at + step < len(data) else LAST) + data[at:at + step])

    def close(self):
        self.writer.close()

    def abort(self):
        self.writer.transport.abort()


async def call(host, port, key, opening, purpose=crypto.LAN):
    """The phone's side, for tests and tests/fake_phone.py: (wire, handshake)."""
    wire = Wire(*await asyncio.open_connection(host, port))
    try:
        shake = crypto.PhoneHandshake(key, purpose)
        await wire.write_plain(shake.hello().encode())
        answer = await wire.read_plain()
        if answer is None:
            raise crypto.RelayError("The computer refused this phone's key")
        proof, box = shake.finish(answer.decode())
        await wire.write_plain(proof.encode())
        wire.box = box
        await wire.send(json.dumps(opening).encode())
        return wire, shake
    except BaseException:
        wire.abort()
        raise


class Door:
    """Listens, and lets in only who proves a key.

    ``find(kid)`` gives (key, purpose, who) or None; ``opened(wire, who, opening,
    handshake)`` is a coroutine that uses the connection until it ends."""

    def __init__(self, log, find, opened):
        self.log, self.find, self.opened = log, find, opened
        self.server = None
        self.waiting = {}                 # address -> callers that haven't proved a key
        self.busy = set()                 # the connections being used

    async def start(self, host="0.0.0.0", ports=(0,)):
        for port in ports:
            try:
                self.server = await asyncio.start_server(self._call, host, port, limit=256 * 1024)
                return self.port
            except OSError:
                continue
        raise OSError("no free port for the Wi-Fi link")

    @property
    def port(self):
        return self.server.sockets[0].getsockname()[1] if self.server else 0

    async def stop(self):
        if self.server:
            self.server.close()
        for wire in list(self.busy):
            wire.abort()

    async def _call(self, reader, writer):
        wire = Wire(reader, writer)
        address = (writer.get_extra_info("peername") or ("?",))[0]
        if sum(self.waiting.values()) >= MAX_WAITING or self.waiting.get(address, 0) >= MAX_WAITING_EACH:
            wire.abort()
            return
        self.waiting[address] = self.waiting.get(address, 0) + 1
        try:
            who, opening, shake = await asyncio.wait_for(self._prove(wire), HANDSHAKE_S)
        except (crypto.RelayError, asyncio.TimeoutError, OSError, ValueError, TypeError, AttributeError,
                RecursionError) as error:
            self.log(f"Wi-Fi link: refused a connection from {address} ({error or 'too slow'})")
            wire.abort()
            return
        finally:
            self.waiting[address] -= 1
            if not self.waiting[address]:
                del self.waiting[address]
        self.busy.add(wire)
        try:
            await self.opened(wire, who, opening, shake)
        except (crypto.RelayError, OSError, ValueError, TypeError, AttributeError) as error:
            self.log(f"Wi-Fi link: a connection ended ({error or type(error).__name__})")
            wire.abort()
        finally:
            self.busy.discard(wire)
            wire.close()

    async def _prove(self, wire):
        hello = await wire.read_plain()
        if hello is None:
            raise crypto.RelayError("it hung up")
        found = self.find(str(json.loads(hello).get("kid")))
        if found is None:
            raise crypto.RelayError("unknown key")
        key, purpose, who = found
        shake = crypto.PcHandshake(lambda kid: key, purpose)
        await wire.write_plain(shake.answer(hello.decode()).encode())
        proof = await wire.read_plain()
        if proof is None:
            raise crypto.RelayError("it hung up")
        wire.box = shake.finish(proof.decode())
        first = await wire.read_plain(MAX_HELLO)
        if first is None:
            raise crypto.RelayError("it hung up")
        opening = json.loads(wire.box.open(first))
        if not isinstance(opening, dict):
            raise crypto.RelayError("bad opening")
        return who, opening, shake
