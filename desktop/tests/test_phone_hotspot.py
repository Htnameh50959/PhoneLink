"""Joining the phone's hotspot once it's on."""
from types import SimpleNamespace

from phone_hotspot import PhoneHotspot


class FakeNmcli:
    def __init__(self, visible_after=0, up_ok=True):
        self.saved = {"home": ("infrastructure", "Home"), "own": ("ap", "My phone"),
                      "phone": ("infrastructure", "My phone")}
        self.active, self.looks, self.ups = "home", 0, []
        self.visible_after, self.up_ok = visible_after, up_ok

    def __call__(self, *args, timeout=20):
        out, code = "", 0
        if "up" in args:
            self.ups.append(args[-1])
            code = 0 if self.up_ok else 4
            if self.up_ok:
                self.active = args[-1]
        elif "--active" in args:
            out = f"lo:loopback:activated\n{self.active}:802-11-wireless:activated\n"
        elif "UUID,TYPE,TIMESTAMP" in args:
            out = "lo:loopback:9\nown:802-11-wireless:8\nhome:802-11-wireless:7\nphone:802-11-wireless:6\n"
        elif "IP4.GATEWAY" in args:
            out = "10.1.2.3\n"
        elif "802-11-wireless.mode,802-11-wireless.ssid" in args:
            out = "\n".join(self.saved.get(args[-1], ())) + "\n"
        elif "list" in args:
            self.looks += 1
            out = "Home\n" + ("My phone\n" if self.looks > self.visible_after else "")
        return SimpleNamespace(returncode=code, stdout=out, stderr="" if code == 0 else "Error: no secrets\n")


def joiner(tmp_path, nm, **more):
    notes = []
    options = {"wait": 0.5, "every": 0.01, **more}
    h = PhoneHotspot(lambda _m: None, lambda title, body: notes.append(title), run=nm,
                     store=str(tmp_path / "hotspots.json"), **options)
    return h, notes


def test_leaves_the_router_for_the_hotspot_once_it_shows_up(tmp_path):
    nm = FakeNmcli(visible_after=3)
    h, notes = joiner(tmp_path, nm)
    h.expect("p1", lambda: "My phone").join(5)
    assert nm.ups == ["phone"] and nm.looks == 4 and not notes
    assert h.pending is None


def test_already_on_it(tmp_path):
    nm = FakeNmcli()
    nm.active = "phone"
    h, notes = joiner(tmp_path, nm)
    h.expect("p1", lambda: "My phone").join(5)
    assert not nm.ups and not notes


def test_nothing_without_a_request(tmp_path):
    nm = FakeNmcli()
    h, notes = joiner(tmp_path, nm)
    h.is_on("p1")
    assert not nm.ups and not notes and h.pending is None


def test_turned_off_again(tmp_path):
    nm = FakeNmcli(visible_after=10 ** 6)
    h, notes = joiner(tmp_path, nm, wait=30)
    thread = h.expect("p1", lambda: "My phone")
    h.is_on("p1")
    h.cancel()
    thread.join(5)
    assert not thread.is_alive() and not nm.ups and not notes


def test_waits_for_a_wifi_direct_transfer(tmp_path):
    nm = FakeNmcli()
    h, _notes = joiner(tmp_path, nm, busy=lambda: True)
    h.expect("p1", lambda: "My phone").join(5)
    assert not nm.ups


def test_never_joined_before_says_what_to_do(tmp_path):
    nm = FakeNmcli()
    h, notes = joiner(tmp_path, nm)
    thread = h.expect("p1", lambda: "Another name")
    h.is_on("p1")
    thread.join(5)
    assert notes == ["Phone hotspot is on"] and not nm.ups


def test_gives_up_after_a_few_failures(tmp_path):
    nm = FakeNmcli(up_ok=False)
    h, notes = joiner(tmp_path, nm)
    h.expect("p1", lambda: "My phone").join(5)
    assert len(nm.ups) == 3 and notes == ["Couldn't join the phone's hotspot"]


def test_silent_when_the_phone_never_turned_it_on(tmp_path):
    h, notes = joiner(tmp_path, FakeNmcli(visible_after=10 ** 6))
    h.expect("p1", lambda: "My phone").join(5)
    assert not notes


def test_remembers_a_hotspot_with_another_name(tmp_path):
    nm = FakeNmcli()
    h, _notes = joiner(tmp_path, nm)
    h.learn({"p1": {}}, lambda _device, _gateway: False)
    assert h.connection("p1") is None
    nm.active = "phone"
    h.learn({"p1": {}}, lambda _device, gateway: gateway == "10.1.2.3")
    assert h.connection("p1", "Renamed") == ("phone", "My phone")
    del nm.saved["phone"]       # forgotten in the Wi-Fi settings
    assert h.connection("p1", "Renamed") is None


def test_a_wifi_direct_network_is_not_remembered(tmp_path):
    h, _notes = joiner(tmp_path, FakeNmcli(), busy=lambda: True)
    h.learn({"p1": {}}, lambda _device, _gateway: True)
    assert h.connection("p1") is None


def test_turning_off_is_noticed_when_the_connection_drops(tmp_path):
    nm, seen = FakeNmcli(), []
    nm.active = "phone"
    h, notes = joiner(tmp_path, nm, wait=5, changed=lambda *a: seen.append(a))
    thread = h.expect_off("p1", lambda: "My phone")
    thread.join(0.1)
    assert thread.is_alive() and not seen
    nm.active = "home"
    thread.join(5)
    assert seen == [("p1", False)] and not nm.ups and not notes


def test_turning_off_from_another_network_says_nothing(tmp_path):
    nm, seen = FakeNmcli(), []
    h, _notes = joiner(tmp_path, nm, changed=lambda *a: seen.append(a))
    h.expect_off("p1", lambda: "My phone").join(5)
    assert not seen
