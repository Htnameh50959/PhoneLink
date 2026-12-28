"""A phone connected twice (Bluetooth and internet) stays reachable when one link closes."""
import threading

import fastlink


class Link:
    def __init__(self, internet=False):
        self.internet = internet
        self.name = "phone"
        self.address = "AA:BB:CC:DD:EE:FF"
        self.sent = []

    def send(self, obj):
        self.sent.append(obj)


class Recorder:
    def __init__(self):
        self.ended = []

    def end_phone(self, phone):
        self.ended.append(phone)

    def end_all(self):
        self.ended.append("all")

    def fail_all(self, _phone=None):
        pass


def make_bridge(monkeypatch):
    bridge = fastlink.Bridge.__new__(fastlink.Bridge)
    bridge.lock = threading.RLock()
    bridge.log = lambda _message: None
    bridge.bt = None
    bridge.bt_links = {}
    bridge.live_links = []
    bridge.phone_devices = {}
    bridge.phone_status = {}
    bridge.phone = {}
    bridge.selected_phone = None
    bridge.connection_epoch = 0
    bridge.remote = type("Remote", (), {})()
    bridge.calls = Recorder()
    bridge.tunnel = Recorder()
    bridge._send_hello = lambda *_args: None
    bridge._update_stay_awake = lambda: None
    monkeypatch.setattr(fastlink, "load_settings", lambda: {})
    return bridge


def connect(bridge, link):
    bridge.bt_attached(link)
    bridge.on_phone_hello({"fingerprint": "id", "phone": "vivo"}, link)
    link.sent.clear()


def test_bluetooth_is_used_again_when_the_internet_link_closes(monkeypatch):
    bridge = make_bridge(monkeypatch)
    bluetooth, internet = Link(), Link(internet=True)
    connect(bridge, bluetooth)
    connect(bridge, internet)
    bridge.selected_phone = "id"
    assert bridge._nearby()
    bridge.bt_detached(internet)
    assert bridge._bt_send({"type": "call_action"}, "id")
    assert bridge._bt_send({"type": "call_action"})
    assert len(bluetooth.sent) == 2
    assert bridge.phone_devices["id"]["link"] is bluetooth
    assert bridge.selected_phone == "id"
    assert bridge.calls.ended == []
    assert bridge._nearby()


def test_internet_takes_over_when_bluetooth_drops(monkeypatch):
    for first_is_bluetooth in (True, False):
        bridge = make_bridge(monkeypatch)
        bluetooth, internet = Link(), Link(internet=True)
        for link in (bluetooth, internet) if first_is_bluetooth else (internet, bluetooth):
            connect(bridge, link)
        bridge.bt_detached(bluetooth)
        assert bridge._bt_send({"type": "x"}, "id")
        assert internet.sent == [{"type": "x"}]
        assert not bridge._nearby()
        assert bridge.calls.ended == []


def test_last_link_closing_forgets_the_phone(monkeypatch):
    bridge = make_bridge(monkeypatch)
    bluetooth, internet = Link(), Link(internet=True)
    connect(bridge, bluetooth)
    connect(bridge, internet)
    bridge.bt_detached(internet)
    bridge.bt_detached(bluetooth)
    assert not bridge._bt_send({"type": "x"}, "id")
    assert not bridge._bt_send({"type": "x"})
    assert bridge.phone_devices == {} and bridge.bt_links == {} and bridge.bt is None
    assert bridge.calls.ended == ["id", "all"]
