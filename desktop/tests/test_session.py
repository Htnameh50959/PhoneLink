"""Tests for the session layer: pairing codes, HMAC handshake, replay and ledger."""

import datetime
import json
import time

import pytest

import session


ADDRESS = "AA:BB:CC:DD:EE:FF"


# --------------------------------------------------------------- pairing code
def test_pairing_code_roundtrip():
    code = session.PairingCode(ADDRESS, "Workstation", ttl=600)
    payload = code.payload()
    assert payload.startswith("BTPAIR2|" + ADDRESS + "|Workstation|")
    parsed = session.parse_code(payload)
    assert parsed["version"] == 2
    assert parsed["address"] == ADDRESS
    assert parsed["name"] == "Workstation"
    assert parsed["secret"] == code.secret
    assert parsed["expired"] is False
    assert not parsed["error"]


def test_pairing_code_rejects_bad_address():
    with pytest.raises(ValueError):
        session.PairingCode("not-an-address")


def test_legacy_code_is_address_trust_only():
    parsed = session.parse_code("BTPAIR|aa:bb:cc:dd:ee:ff|Old PC")
    assert parsed["version"] == 1
    assert parsed["address"] == ADDRESS
    assert parsed["secret"] is None
    assert session.trust_mode(session.entry_from_code(parsed)) == "address"


def test_code_without_secret_is_rejected():
    parsed = session.parse_code("BTPAIR2|AA:BB:CC:DD:EE:FF|PC|short|" + str(int(time.time() + 60)))
    assert parsed is not None
    assert parsed["error"]
    with pytest.raises(ValueError):
        session.entry_from_code(parsed)


def test_expired_code_is_flagged():
    expired = session.PairingCode(ADDRESS, "PC", ttl=1)
    expired.expires = time.time() - 5
    assert session.parse_code(expired.payload() + f"|{int(expired.expires)}")["expired"] is True   # older codes say when
    assert session.parse_code(expired.payload())["expired"] is False    # new ones don't: the clocks may differ
    entry = expired.entry()
    assert session.entry_problem(entry) == "the pairing code expired"


def test_pending_entry_is_only_a_problem_when_expired():
    fresh = session.PairingCode(ADDRESS, "PC", ttl=600).entry()
    assert fresh["pending"] is True
    assert session.entry_problem(fresh) == ""
    fresh["expires"] = (datetime.datetime.now() - datetime.timedelta(minutes=1)).isoformat()
    assert session.entry_problem(fresh)


def test_not_a_pairing_code():
    assert session.parse_code("https://example.com") is None
    assert session.parse_code("") is None
    assert session.parse_code(None) is None


def test_names_cannot_break_the_code_format():
    code = session.PairingCode(ADDRESS, "Desk|Top", ttl=60)
    assert "|" not in code.name
    parsed = session.parse_code(code.payload())
    assert parsed["secret"] == code.secret


# ------------------------------------------------------------------ handshake
def test_response_matches_both_sides():
    secret = session.new_secret()
    nonce = session.new_nonce()
    mac = session.response_mac(secret, nonce, ADDRESS)
    authenticator = session.Authenticator(secret, ADDRESS)
    challenge = authenticator.challenge()
    assert challenge["nonce"] != nonce
    authenticator._nonce = nonce  # pin the challenge for a deterministic exchange
    assert authenticator.verify({"type": "auth_response", "nonce": nonce, "mac": mac}) == (True, "")
    assert authenticator.verified


def test_wrong_key_is_rejected_and_counted():
    secret = session.new_secret()
    authenticator = session.Authenticator(secret, ADDRESS, max_attempts=2)
    nonce = authenticator.challenge()["nonce"]
    forged = session.response_mac(session.new_secret(), nonce, ADDRESS)
    ok, reason = authenticator.verify({"type": "auth_response", "nonce": nonce, "mac": forged})
    assert not ok
    assert reason == "wrong session key"
    assert authenticator.attempts == 1
    assert not authenticator.exhausted
    authenticator.verify({"type": "auth_response", "nonce": nonce, "mac": forged})
    assert authenticator.exhausted


def test_replayed_response_is_rejected():
    secret = session.new_secret()
    authenticator = session.Authenticator(secret, ADDRESS)
    nonce = authenticator.challenge()["nonce"]
    message = {"type": "auth_response", "nonce": nonce,
               "mac": session.response_mac(secret, nonce, ADDRESS)}
    assert authenticator.verify(message)[0] is True
    ok, reason = authenticator.verify(message)
    assert not ok
    assert "already verified" in reason


def test_response_for_another_challenge_is_rejected():
    secret = session.new_secret()
    authenticator = session.Authenticator(secret, ADDRESS)
    authenticator.challenge()
    other = session.new_nonce()
    ok, reason = authenticator.verify({
        "type": "auth_response", "nonce": other,
        "mac": session.response_mac(secret, other, ADDRESS)})
    assert not ok
    assert reason == "challenge mismatch"


def test_response_is_bound_to_the_address():
    secret = session.new_secret()
    authenticator = session.Authenticator(secret, ADDRESS)
    nonce = authenticator.challenge()["nonce"]
    mac = session.response_mac(secret, nonce, "11:22:33:44:55:66")
    assert authenticator.verify({"type": "auth_response", "nonce": nonce, "mac": mac})[0] is False


def test_accept_carries_a_server_proof():
    secret = session.new_secret()
    authenticator = session.Authenticator(secret, ADDRESS)
    nonce = authenticator.challenge()["nonce"]
    authenticator.verify({"type": "auth_response", "nonce": nonce,
                          "mac": session.response_mac(secret, nonce, ADDRESS)})
    reply = authenticator.accept()
    assert reply["type"] == "auth_ok"
    assert reply["mac"] == session.server_mac(secret, nonce)
    assert reply["mac"] != session.response_mac(secret, nonce, ADDRESS)


def test_accept_before_verification_fails():
    authenticator = session.Authenticator(session.new_secret(), ADDRESS)
    with pytest.raises(RuntimeError):
        authenticator.accept()


def test_authenticator_needs_a_real_secret():
    with pytest.raises(ValueError):
        session.Authenticator("not-a-secret", ADDRESS)


# --------------------------------------------------------------------- hello
def test_describe_hello_reads_capabilities():
    described = session.describe_hello({
        "type": "hello", "protocol": 2, "app": "2.0", "phone": "Pixel 8",
        "android": 14, "capabilities": ["notifications", "auth", "screen"], "auth": True,
    })
    assert described["protocol"] == 2
    assert described["model"] == "Pixel 8"
    assert session.supports(described, "screen")
    assert not session.supports(described, "camera")
    assert described["reports_auth"] is True


def test_describe_hello_handles_a_silent_phone():
    described = session.describe_hello({})
    assert described["capabilities"] == []
    assert described["protocol"] is None
    assert not session.supports(described, "auth")


# -------------------------------------------------------------------- ledger
def test_ledger_records_and_summarises(tmp_path):
    ledger = session.ReconnectLedger(str(tmp_path / "history.json"))
    ledger.record(ADDRESS, "Pixel", "connected")
    ledger.record(ADDRESS, "Pixel", "disconnected", "radio off")
    ledger.record(ADDRESS, "Pixel", "connected")
    ledger.record(ADDRESS, "Pixel", "auth_ok")
    summary = ledger.summary(ADDRESS)
    assert summary["connects"] == 2
    assert summary["reconnects"] == 1
    assert summary["drops"] == 1
    assert summary["auth_ok"] == 1
    assert summary["last_event"] == "auth_ok"
    assert summary["connected_since"] is None
    assert ledger.events(limit=2)[0]["event"] == "auth_ok"


def test_ledger_filters_by_address_and_caps_events(tmp_path):
    ledger = session.ReconnectLedger(str(tmp_path / "history.json"), max_events=10)
    for _ in range(8):
        ledger.record(ADDRESS, "Pixel", "connected")
    ledger.record("11:22:33:44:55:66", "Other", "rejected", "not trusted")
    assert len(ledger.events(limit=50, address=ADDRESS)) == 8
    other = ledger.events(limit=50, address="11:22:33:44:55:66")
    assert other[0]["event"] == "rejected"
    for _ in range(10):
        ledger.record(ADDRESS, "Pixel", "disconnected")
    assert len(json.loads((tmp_path / "history.json").read_text())["events"]) == 10


def test_ledger_survives_a_corrupt_file(tmp_path):
    path = tmp_path / "history.json"
    path.write_text("{not json")
    ledger = session.ReconnectLedger(str(path))
    assert ledger.events() == []
    ledger.record(ADDRESS, "Pixel", "connected")
    assert ledger.events()[0]["event"] == "connected"


def test_ledger_rejects_unknown_events(tmp_path):
    ledger = session.ReconnectLedger(str(tmp_path / "history.json"))
    with pytest.raises(ValueError):
        ledger.record(ADDRESS, "Pixel", "exploded")
