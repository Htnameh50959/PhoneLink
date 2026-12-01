"""Parser tests for discovery: BlueZ, Avahi and adb output, using real captures."""

import discovery


ADAPTER = """Controller 8C:F8:C5:52:7A:7D (hemanth-Inspiron-15-3520)
\tName: hemanth-Inspiron-15-3520
\tAlias: hemanth-Inspiron-15-3520
\tClass: 0x00000000 (0)
\tPowered: no
\tDiscoverable: no
\tDiscoverableTimeout: 180
\tPairable: yes
"""

BROWSE = (
    '+;wlp0s20f3;IPv4;PhoneLink-Test;_phonelink._tcp;local\n'
    '=;wlp0s20f3;IPv4;PhoneLink-Test;_phonelink._tcp;local;hemanth.local;192.168.1.8;4711;'
    '"v=2" "bt=AA:BB:CC:DD:EE:FF"\n'
    '=;docker0;IPv4;PhoneLink-Test;_phonelink._tcp;local;hemanth.local;172.17.0.1;4711;'
    '"v=2" "bt=AA:BB:CC:DD:EE:FF"\n'
    '=;lo;IPv4;PhoneLink-Test;_phonelink._tcp;local;hemanth.local;127.0.0.1;4711;'
    '"v=2" "bt=AA:BB:CC:DD:EE:FF"\n'
)

ADB = """List of devices attached
R58M12345XY\tdevice usb:1-1 product:beyond1lte model:SM_G973F device:beyond1 transport_id:3
emulator-5554\toffline
"""


def test_parse_adapter_reads_flags_and_identity():
    info = discovery.parse_adapter(ADAPTER)
    assert info["address"] == "8C:F8:C5:52:7A:7D"
    assert info["alias"] == "hemanth-Inspiron-15-3520"
    assert info["powered"] is False
    assert info["discoverable"] is False
    assert info["pairable"] is True


def test_parse_adapter_without_controller():
    assert discovery.parse_adapter("No default controller available") == {}


def test_parse_browse_resolves_txt_records():
    services = discovery.parse_browse(BROWSE)
    assert len(services) == 3
    first = services[0]
    assert first["interface"] == "wlp0s20f3"
    assert first["name"] == "PhoneLink-Test"
    assert first["host"] == "hemanth.local"
    assert first["address"] == "192.168.1.8"
    assert first["port"] == 4711
    assert first["bt"] == "AA:BB:CC:DD:EE:FF"
    assert first["txt"]["v"] == "2"


def test_merge_services_prefers_a_routable_address():
    merged = discovery.merge_services(discovery.parse_browse(BROWSE))
    assert len(merged) == 1
    assert merged[0]["address"] == "192.168.1.8"
    assert merged[0]["interface"] == "wlp0s20f3"


def test_parse_browse_ignores_unresolved_lines():
    assert discovery.parse_browse("+;wlp0s20f3;IPv4;PhoneLink;_phonelink._tcp;local") == []


def test_quoted_words_handles_spaces_in_values():
    assert discovery._quoted_words('"v=2" "bt=AA:BB"') == ["v=2", "bt=AA:BB"]
    assert discovery._quoted_words("") == []


def test_parse_adb_lists_devices_and_states():
    devices = discovery.parse_adb(ADB)
    assert [device["serial"] for device in devices] == ["R58M12345XY", "emulator-5554"]
    assert devices[0]["state"] == "device"
    assert devices[0]["model"] == "SM_G973F"
    assert devices[1]["state"] == "offline"


def test_parse_adb_empty_list():
    assert discovery.parse_adb("List of devices attached\n\n") == []


def test_advertiser_refuses_without_an_address():
    advertiser = discovery.Advertiser("PhoneLink", 4711, "")
    assert advertiser.start() is False
    assert "address" in advertiser.error.lower()
    assert advertiser.status()["running"] is False
