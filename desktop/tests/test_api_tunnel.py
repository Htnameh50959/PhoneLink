"""PhoneApi over Bluetooth (api_tunnel) and the client's tunnel / Wi-Fi Direct modes."""

import base64
import http.client
import threading
import types
import urllib.parse

import pytest

import api_tunnel
import phone_client as pc
from fake_phone import FakePhone


def _raw_http(fake, method, route, query, body=b""):
    """What PhoneApiTunnel.java sends back: the phone's raw HTTP response."""
    c = http.client.HTTPConnection("127.0.0.1", fake.port, timeout=10)
    target = f"/api/notifybridge/v1/phone/{route}?{urllib.parse.urlencode(query)}"
    c.request(method, target, body=body or None,
              headers={"Content-Length": str(len(body))} if method == "POST" else {})
    r = c.getresponse()
    data = r.read()
    c.close()
    head = f"HTTP/1.1 {r.status} X\r\n" + "".join(f"{k}: {v}\r\n" for k, v in r.getheaders())
    return head.encode() + b"\r\n" + data


class Phone:
    """A fake phone at the other end of a Tunnel: answers in small chunks, on a thread."""

    def __init__(self, fake, chunk=1000):
        self.fake, self.chunk, self.sent = fake, chunk, []
        self.tunnel = api_tunnel.Tunnel(send=self.send)

    def send(self, msg, _phone):
        self.sent.append(msg)
        body = base64.b64decode(msg.get("body") or "")

        def answer():
            raw = _raw_http(self.fake, msg["method"], msg["route"], msg["query"], body)
            pieces = [raw[i:i + self.chunk] for i in range(0, len(raw), self.chunk)] or [b""]
            for seq, piece in enumerate(pieces):
                self.tunnel.on_reply({"type": "phone_api_reply", "id": msg["id"], "seq": seq,
                                      "last": seq == len(pieces) - 1,
                                      "data": base64.b64encode(piece).decode()})
        threading.Thread(target=answer, daemon=True).start()
        return True


@pytest.fixture
def fake(tmp_path):
    root = tmp_path / "phone"
    (root / "Download").mkdir(parents=True)
    (root / "Download" / "a.txt").write_text("hello")
    f = FakePhone(str(root))
    f.media.append({"id": 7, "kind": "image", "name": "p.jpg", "album": "Camera", "size": 4,
                    "taken": 0, "data": b"\xff\xd8jpg", "width": 1, "height": 1})
    yield f
    f.close()


def _client(phone, via="bluetooth", lan=None):
    """A PhoneClient whose receiver says: no shared Wi-Fi, use the tunnel."""
    asked = []

    def control(req, timeout=3):
        asked.append(req)
        if req["cmd"] == "phone_api":
            if req.get("wifi_direct") and lan:
                return {"ok": True, **lan, "via": "wifi_direct"}
            if req.get("allow_tunnel"):
                return {"ok": True, "tunnel": True, "key": "k" * 64, "phone": "p1", "via": via}
            return {"ok": False, "error": "The phone isn't on this computer's Wi-Fi"}
        if req["cmd"] == "phone_api_tunnel":
            try:
                raw = phone.tunnel.call(req["phone"], req["method"], req["route"], req["params"],
                                        base64.b64decode(req["body"]))
            except api_tunnel.TunnelError as error:
                return {"ok": False, "error": str(error)}
            return {"ok": True, "data": base64.b64encode(raw).decode()}
        if req["cmd"] == "touch":
            return {"ok": True}
        return {"ok": False, "error": "unknown"}

    client = pc.PhoneClient("p1", control=control)
    return client, asked


def test_browsing_works_over_bluetooth(fake):
    phone = Phone(fake)
    client, _ = _client(phone)
    assert client.via() == "bluetooth"
    listing = client.list("Download")
    assert [e["name"] for e in listing["entries"]] == ["a.txt"]
    assert client.thumb("image", 7)                       # raw bytes survive the trip
    client.mkdir("Download", "New")
    assert (fake.resolve("Download/New") is not None)
    assert all(m["type"] == "phone_api_call" for m in phone.sent)


def test_permission_error_comes_through_the_tunnel(fake):
    fake.permissions["files"] = False
    client, _ = _client(Phone(fake))
    with pytest.raises(pc.PhoneError) as caught:
        client.list("")
    assert caught.value.permission == "files"


def test_file_contents_never_use_bluetooth(fake, tmp_path):
    phone = Phone(fake)
    client, asked = _client(phone)                       # no Wi-Fi Direct available
    with pytest.raises(pc.PhoneError):
        client.download("files/get", {"path": "Download/a.txt"}, str(tmp_path / "a.txt"))
    content_asks = [r for r in asked if r["cmd"] == "phone_api" and r.get("wifi_direct")]
    assert content_asks and not content_asks[0]["allow_tunnel"]
    assert not any(m["route"] == "files/get" for m in phone.sent)
    with pytest.raises(api_tunnel.TunnelError):
        phone.tunnel.call("p1", "GET", "media/file", {})


def test_file_contents_use_wifi_direct_when_offered(fake, tmp_path):
    client, asked = _client(Phone(fake), lan=fake.endpoint)
    client.download("files/get", {"path": "Download/a.txt"}, str(tmp_path / "a.txt"))
    assert (tmp_path / "a.txt").read_text() == "hello"
    assert client.list("Download")["entries"]             # browsing still over Bluetooth


def test_disconnect_fails_waiters_at_once():
    sent = []
    tunnel = api_tunnel.Tunnel(send=lambda m, _p: sent.append(m) or True)
    errors = []

    def call():
        try:
            tunnel.call("p1", "GET", "status", {}, timeout=10)
        except api_tunnel.TunnelError as error:
            errors.append(str(error))

    t = threading.Thread(target=call)
    t.start()
    while not sent:
        pass
    tunnel.fail_all("p1")
    t.join(2)
    assert not t.is_alive() and errors == ["The phone disconnected"]


def test_unknown_or_late_replies_are_ignored():
    tunnel = api_tunnel.Tunnel(send=lambda m, _p: True)
    tunnel.on_reply({"id": 99, "seq": 0, "last": True, "data": "aGk="})
    tunnel.on_reply({"id": "x", "data": "!!"})


def test_parse_http():
    status, headers, body = api_tunnel.parse_http(
        b"HTTP/1.1 404 Not Found\r\nContent-Type: application/json\r\nContent-Length: 2\r\n\r\n{}junk")
    assert status == 404 and headers["content-type"] == "application/json" and body == b"{}"


def test_background_sync_never_tunnels_or_starts_wifi_direct(monkeypatch):
    import fastlink
    monkeypatch.setattr(fastlink, "load_settings", lambda: {})
    reached = []
    device = {"id": "p1", "api": {"key": "k"}, "fingerprint": "fp"}
    fake_self = types.SimpleNamespace(
        _device=lambda phone: device, _bt_send=lambda *a: True, lock=threading.Lock(),
        _reach_phone=lambda dev, wifi_direct=True: reached.append(wifi_direct) or None,
        p2p_up=False, log=lambda m: None, _touch=lambda: None)
    with pytest.raises(RuntimeError, match="isn't on this computer's Wi-Fi"):
        _bridge_class(fastlink).phone_api(fake_self, "p1")
    assert reached == [False]                              # looked on the Wi-Fi only
    tunnel = _bridge_class(fastlink).phone_api(fake_self, "p1", allow_tunnel=True)
    assert tunnel["tunnel"] and tunnel["via"] == "bluetooth"
    assert reached == [False]                              # "no Wi-Fi" was remembered


def _bridge_class(fastlink):
    return next(v for v in vars(fastlink).values()
                if isinstance(v, type) and "phone_api" in vars(v))
