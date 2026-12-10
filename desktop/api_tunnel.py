"""
The phone's data API over Bluetooth, for when the computer and the phone share
no network (android …/PhoneApiTunnel.java).

File EasyShare and Gallery normally talk HTTP to the phone on the same Wi-Fi.
Without one, their small requests (folder lists, thumbnails and previews,
status, calendar, new folder / rename / delete) are relayed over the Bluetooth
link instead, so browsing works and this computer stays on its own Wi-Fi. File
contents never take this path (CONTENT_ROUTES): they go over Wi-Fi Direct, and
only when the person asks for a file.

  computer -> phone  {"type": "phone_api_call", "id": 3, "method": "GET",
                      "route": "files/list", "query": {...}, "body": "<b64>"}
  phone -> computer  {"type": "phone_api_reply", "id": 3, "seq": 0, "last": true,
                      "data": "<b64 of the raw HTTP response>"}

At most MAX_IN_FLIGHT requests are out at once, so a Gallery full of
thumbnails can't crowd out the touchpad, terminal and calls on the same link.
"""

import base64
import itertools
import threading

CONTENT_ROUTES = frozenset(("files/get", "media/file", "files/put", "media/upload"))
MAX_IN_FLIGHT = 2
MAX_REPLY = 6 * 1024 * 1024


class TunnelError(RuntimeError):
    pass


class Tunnel:
    def __init__(self, send, max_in_flight=MAX_IN_FLIGHT):
        self.send = send                     # send(obj, phone) -> bool, over Bluetooth
        self.lock = threading.Lock()
        self.pending = {}                    # id -> {"phone", "event", "chunks", "size", "error"}
        self.slots = threading.BoundedSemaphore(max_in_flight)
        self.ids = itertools.count(1)

    def call(self, phone, method, route, query=None, body=b"", timeout=30):
        """The phone's raw HTTP response (bytes) to one request. Raises TunnelError."""
        route = str(route or "")
        if route in CONTENT_ROUTES or ".." in route or route.startswith("/"):
            raise TunnelError("Files move over Wi-Fi or Wi-Fi Direct, not Bluetooth")
        if not self.slots.acquire(timeout=timeout):
            raise TunnelError("The Bluetooth link is busy; try again")
        rid = next(self.ids)
        entry = {"phone": phone, "event": threading.Event(), "chunks": {}, "size": 0, "error": None}
        try:
            with self.lock:
                self.pending[rid] = entry
            message = {"type": "phone_api_call", "id": rid, "method": method, "route": route,
                       "query": {k: str(v) for k, v in (query or {}).items() if v is not None}}
            if body:
                message["body"] = base64.b64encode(body).decode("ascii")
            if not self.send(message, phone):
                raise TunnelError("The phone isn't connected over Bluetooth")
            if not entry["event"].wait(timeout):
                raise TunnelError("The phone didn't answer over Bluetooth")
            if entry["error"]:
                raise TunnelError(entry["error"])
            return b"".join(entry["chunks"][k] for k in sorted(entry["chunks"]))
        finally:
            with self.lock:
                self.pending.pop(rid, None)
            self.slots.release()

    def on_reply(self, msg):
        try:
            rid = int(msg.get("id"))
            seq = int(msg.get("seq") or 0)
            data = base64.b64decode(msg.get("data") or "")
        except (TypeError, ValueError):
            return
        with self.lock:
            entry = self.pending.get(rid)
            if entry is None:
                return
            entry["chunks"][seq] = data
            entry["size"] += len(data)
            if entry["size"] > MAX_REPLY:
                entry["error"] = "The phone's answer was too large for Bluetooth"
                entry["event"].set()
            elif msg.get("last"):
                entry["event"].set()

    def fail_all(self, phone=None, reason="The phone disconnected"):
        """The Bluetooth link dropped: don't leave callers waiting for a timeout."""
        with self.lock:
            for entry in self.pending.values():
                if phone is None or entry["phone"] == phone:
                    entry["error"] = reason
                    entry["event"].set()


def parse_http(raw):
    """(status, headers, body) from a raw HTTP/1.1 response."""
    head, _sep, body = bytes(raw).partition(b"\r\n\r\n")
    lines = head.decode("iso-8859-1").split("\r\n")
    try:
        status = int(lines[0].split()[1])
    except (IndexError, ValueError):
        raise TunnelError("The phone sent an unreadable answer") from None
    headers = {}
    for line in lines[1:]:
        name, _c, value = line.partition(":")
        headers[name.strip().lower()] = value.strip()
    length = headers.get("content-length")
    if length and length.isdigit():
        body = body[:int(length)]
    return status, headers, body
