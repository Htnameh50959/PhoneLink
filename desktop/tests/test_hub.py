"""The desktop UI reads every value through hub; these pin its pure logic."""

import datetime
import os

import hub


def test_when_formats_relative_times():
    now = datetime.datetime.now()
    assert hub.when(now.isoformat(timespec="seconds")) == "now"
    earlier = (now - datetime.timedelta(minutes=7)).isoformat(timespec="seconds")
    assert hub.when(earlier) == "7 min ago"
    yesterday = (now - datetime.timedelta(days=1)).isoformat(timespec="seconds")
    assert hub.when(yesterday) in ("Yesterday",)


def test_when_rejects_garbage():
    assert hub.when(None) == ""
    assert hub.when("not a date") == ""


def test_human_size_units():
    assert hub.human_size(512) == "512 B"
    assert hub.human_size(2048) == "2.0 KB"
    assert hub.human_size(5 * 1024 * 1024) == "5.0 MB"
    assert hub.human_size(None) == "—"


def test_media_kind_classification():
    assert hub.media_kind("IMG_0001.JPG") == "photo"
    assert hub.media_kind("clip.mp4") == "video"
    assert hub.media_kind("song.opus") == "audio"
    assert hub.media_kind("report.pdf") == "document"


def test_battery_text_never_invents_a_level():
    assert hub.battery_text({}) == "Not reported"
    assert hub.battery_text({"battery": None}) == "Not reported"
    assert hub.battery_text({"battery": 87}) == "87%"
    assert hub.battery_text({"battery": 87, "charging": True}) == "87% · charging"
    assert hub.battery_text({"battery": "bad"}) == "Not reported"


def test_phones_ignores_malformed_entries():
    data = {"ok": True, "phones": [
        {"id": "AA:BB", "name": "Pixel", "status": {"battery": 40}},
        {"id": "CC:DD"},
        "nonsense",
    ]}
    phones = hub.phones(data)
    assert [phone["id"] for phone in phones] == ["AA:BB", "CC:DD"]
    assert phones[1]["name"] == "CC:DD"
    assert hub.phone_status("AA:BB", data) == {"battery": 40}
    assert hub.phone_status("missing", data) == {}


def test_trusted_roundtrip(tmp_path, monkeypatch):
    path = os.path.join(tmp_path, "trusted.json")
    monkeypatch.setattr(hub, "TRUST_PATH", path)
    monkeypatch.setattr(hub, "DATA_DIR", str(tmp_path))
    assert hub.trusted() == {}
    hub.save_trusted({"AA:BB": {"name": "Pixel", "added": "2026-01-01"}})
    assert hub.trusted()["AA:BB"]["name"] == "Pixel"


def test_activity_handles_missing_log(tmp_path, monkeypatch):
    monkeypatch.setattr(hub, "LOG_PATH", os.path.join(tmp_path, "missing.jsonl"))
    assert hub.activity() == []
    assert hub.last_sync_text([]) == "Never"


def test_pairing_state_tracks_pending_verified_and_legacy(tmp_path, monkeypatch):
    monkeypatch.setattr(hub, "TRUST_PATH", os.path.join(tmp_path, "trusted.json"))
    monkeypatch.setattr(hub, "DATA_DIR", str(tmp_path))
    address = "AA:BB:CC:DD:EE:FF"
    assert hub.pairing_state(address)["state"] == "none"

    expired = (datetime.datetime.now() - datetime.timedelta(minutes=1)).isoformat()
    hub.save_trusted_entry(address, {"name": "Pixel", "pending": True,
                                     "secret": "a" * 64, "expires": expired})
    assert hub.pairing_state(address)["state"] == "expired"

    future = (datetime.datetime.now() + datetime.timedelta(minutes=5)).isoformat()
    hub.save_trusted_entry(address, {"name": "Pixel", "pending": True,
                                     "secret": "a" * 64, "expires": future})
    assert hub.pairing_state(address)["state"] == "pending"

    hub.save_trusted_entry(address, {"name": "Pixel", "secret": "a" * 64})
    assert hub.pairing_state(address)["state"] == "verified"

    hub.save_trusted_entry(address, {"name": "Old PC"})
    assert hub.pairing_state(address)["state"] == "address"

    hub.remove_trusted(address)
    assert hub.trusted() == {}


def test_session_history_reads_the_receiver_ledger(tmp_path, monkeypatch):
    monkeypatch.setattr(hub, "HISTORY_PATH", os.path.join(tmp_path, "history.json"))
    assert hub.session_history() == []
    import session

    ledger = session.ReconnectLedger(hub.HISTORY_PATH)
    ledger.record("AA:BB:CC:DD:EE:FF", "Pixel", "connected")
    ledger.record("AA:BB:CC:DD:EE:FF", "Pixel", "auth_ok")
    assert hub.session_history(limit=5)[0]["event"] == "auth_ok"
    summary = hub.session_summary("AA:BB:CC:DD:EE:FF")
    assert summary["connects"] == 1
    assert summary["auth_ok"] == 1


def test_phones_pass_through_session_details():
    data = {"ok": True, "phones": [{
        "id": "fp", "name": "Pixel", "status": {},
        "address": "AA:BB:CC:DD:EE:FF",
        "session": {"mode": "session", "app": "2.0", "protocol": 2,
                    "capabilities": ["auth", "screen"]},
    }]}
    phone = hub.phones(data)[0]
    assert phone["session"]["mode"] == "session"
    assert phone["address"] == "AA:BB:CC:DD:EE:FF"
    assert phone["capabilities"] == ["auth", "screen"]


def test_control_reports_a_stopped_receiver(monkeypatch):
    monkeypatch.setattr(hub, "socket_path", lambda: "/nonexistent/phone-notify.sock")
    response = hub.control({"cmd": "status"})
    assert response["ok"] is False
    assert "not running" in response["error"].lower()


def _status_with(phone):
    return {"ok": True, "phones": [phone]}


def test_known_devices_lists_online_then_offline_trusted(tmp_path, monkeypatch):
    monkeypatch.setattr(hub, "NAMES_PATH", os.path.join(tmp_path, "names.json"))
    monkeypatch.setattr(hub, "DATA_DIR", str(tmp_path))
    data = _status_with({"id": "fp1", "name": "vivo (283E)", "address": "aa:bb:cc:dd:28:3e",
                         "status": {"battery": 36},
                         "link": {"rtt_ms": 50, "quality": {"score": 98, "label": "Excellent"}},
                         "mirror": {"running": True, "fps": 30}})
    trust = {"AA:BB:CC:DD:28:3E": {"name": "vivo", "secret": "x"},
             "11:22:33:44:55:66": {"name": "Old phone"},
             "BROKEN": "not a dict"}
    rows = hub.known_devices(data, trust)
    assert [row["online"] for row in rows] == [True, False]
    online, offline = rows
    assert online["key"] == "AA:BB:CC:DD:28:3E"
    assert online["phone"]["link"]["rtt_ms"] == 50
    assert online["phone"]["mirror"]["fps"] == 30
    assert online["trust"]["secret"] == "x"
    assert offline["name"] == "Old phone" and offline["id"] is None


def test_display_names_override_and_reset(tmp_path, monkeypatch):
    monkeypatch.setattr(hub, "NAMES_PATH", os.path.join(tmp_path, "names.json"))
    monkeypatch.setattr(hub, "DATA_DIR", str(tmp_path))
    assert hub.set_display_name("aa:bb:cc:dd:ee:ff", "  Work   phone ") == "Work phone"
    assert hub.display_name("AA:BB:CC:DD:EE:FF", "fallback") == "Work phone"
    rows = hub.known_devices({"ok": True, "phones": []}, {"AA:BB:CC:DD:EE:FF": {"name": "x"}})
    assert rows[0]["name"] == "Work phone"
    hub.set_display_name("AA:BB:CC:DD:EE:FF", "")
    assert hub.display_name("AA:BB:CC:DD:EE:FF", "fallback") == "fallback"


def test_device_key_falls_back_to_id_without_address():
    assert hub.device_key({"id": "fp9"}) == "id:fp9"
    assert hub.device_key({"id": "fp9", "address": "aa:bb:cc:dd:ee:ff"}) == "AA:BB:CC:DD:EE:FF"


def test_record_clipboard_masks_secrets_and_skips_repeats(tmp_path):
    import sqlite3
    path = str(tmp_path / "w.sqlite3")
    assert hub.record_clipboard("hello", "PC", path=path) == "hello"
    assert hub.record_clipboard("hello", "PC", path=path) is None          # same copy twice
    shown = hub.record_clipboard("4111 1111 1111 1111", "Phone · vivo", path=path)
    assert shown.startswith("Hidden: looked like a card number")
    rows = hub.clipboard_rows(sqlite3.connect(path))
    assert sorted((r["content"], r["source"]) for r in rows) == [(shown, "Phone · vivo"), ("hello", "PC")]
    assert b"hello" not in open(path, "rb").read()
