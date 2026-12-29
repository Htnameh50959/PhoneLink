"""A phone pairs with a computer that never saw it: the real receiver code over a socket.

The phone and the computer have different Bluetooth addresses here, as they do in life.
The phone's half does what BluetoothSender.answerChallenge does."""
import ast
import datetime
import json
import os
import socket
import threading
import time
from pathlib import Path
from unittest.mock import MagicMock

import pytest

import hub
import session
import store

RECEIVER = Path(__file__).parent.parent / "phone_notify_receiver.py"
PC, PHONE, OTHER = "11:22:33:44:55:66", "AA:BB:CC:DD:EE:FF", "77:88:99:AA:BB:CC"


class Fd:
    def __init__(self, fd): self.fd = fd
    def take(self): return self.fd


@pytest.fixture
def pc(tmp_path, monkeypatch):
    path = str(tmp_path / "trusted.json")
    monkeypatch.setattr(hub, "TRUST_PATH", path)
    monkeypatch.setattr(hub, "DATA_DIR", str(tmp_path))
    # Only these: importing the receiver would need D-Bus.
    tree = ast.parse(RECEIVER.read_text())
    wanted = ("mark_verified", "refuse", "handle_connection")
    body = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in wanted]
    profile = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "Profile")
    connect = next(n for n in profile.body if isinstance(n, ast.FunctionDef) and n.name == "NewConnection")
    connect.decorator_list = []

    class Link:
        def __init__(self, sock, name): self.sock, self.name = sock, name
        def send(self, message): self.sock.sendall(json.dumps(message).encode() + b"\n")

    bridge = MagicMock()
    bridge.on_phone_hello.return_value = "fp"
    names = dict(os=os, socket=socket, json=json, time=time, datetime=datetime, threading=threading,
                 session_layer=session, BtLink=Link, connected={}, bridge=bridge, TRUST_PATH=path,
                 session_ledger=MagicMock(), write_state=lambda: None, log=lambda *_: None,
                 load_trusted=store.load_trusted, save_trusted=store.save_trusted, deliver=MagicMock())
    exec(compile(ast.Module(body + [connect], []), str(RECEIVER), "exec"), names)

    class Computer:
        delivered = names["deliver"]

        def show_code(self, ttl=600):
            code = session.PairingCode(PC, "Laptop", ttl=ttl)
            hub.save_trusted_entry(PC, code.entry())
            return code

        def call(self, address, secret, scanned=PC):
            """The phone connects and says hello. What the computer answered, last message last."""
            ours, phone = socket.socketpair()
            profile = MagicMock()
            profile.device_name.return_value, profile.device_address.return_value = "Pixel", address
            names["NewConnection"](profile, "/dev", Fd(ours.detach()), {})
            phone.settimeout(5)
            got = []
            with phone, phone.makefile("rb") as lines:
                phone.sendall(b'{"type": "hello"}\n{"type": "notification", "title": "hi"}\n')
                phone.settimeout(1)
                try:
                    for raw in lines:
                        got.append(json.loads(raw))
                        if got[-1]["type"] != "auth_challenge":
                            break
                        nonce = got[-1]["nonce"]
                        phone.sendall(json.dumps({
                            "type": "auth_response", "v": 1, "nonce": nonce,
                            "mac": session.response_mac(secret, nonce, scanned)}).encode() + b"\n")
                        got[-1]["proof"] = session.server_mac(secret, nonce)
                except TimeoutError:
                    pass
            return got

    return Computer()


def scan(code):
    parsed = session.parse_code(code.payload())
    assert parsed["address"] == PC and not parsed["error"]
    return parsed["secret"]


def paired(answers):
    return [a["type"] for a in answers] == ["auth_challenge", "auth_ok"] and answers[1]["mac"] == answers[0]["proof"]


def test_new_phone_on_a_new_computer(pc):
    code = pc.show_code()
    assert hub.trusted() == {} and hub.known_devices({"ok": True, "phones": []}) == []   # a code isn't a phone
    assert hub.code_state(code)["state"] == "pending"
    secret = scan(code)
    assert paired(pc.call(PHONE, secret))
    state = hub.code_state(code)
    assert (state["state"], state["address"]) == ("verified", PHONE)
    assert list(hub.trusted()) == [PHONE] and hub.trusted()[PHONE]["name"] == "Pixel"
    assert PC not in store.load_trusted(hub.TRUST_PATH)
    # and it comes back by itself, also while a code for another phone is on screen
    assert paired(pc.call(PHONE, secret))
    second = pc.show_code()
    assert paired(pc.call(PHONE, secret))
    assert hub.code_state(second)["state"] == "pending"
    assert paired(pc.call(OTHER, scan(second)))
    assert sorted(hub.trusted()) == sorted([PHONE, OTHER])


def test_one_code_is_for_one_phone(pc):
    secret = scan(pc.show_code())
    assert paired(pc.call(PHONE, secret))
    answers = pc.call(OTHER, secret)
    assert [a["type"] for a in answers] == ["auth_failed"] and "scan the QR code" in answers[0]["reason"]
    assert list(hub.trusted()) == [PHONE]


def test_phone_that_lost_its_key_scans_again(pc):
    assert paired(pc.call(PHONE, scan(pc.show_code())))
    new = scan(pc.show_code())
    assert paired(pc.call(PHONE, new))
    assert paired(pc.call(PHONE, new))
    assert hub.trusted()[PHONE]["secret"] == new


def test_wrong_key_is_told(pc):
    code = pc.show_code()
    answers = pc.call(PHONE, "cd" * 32)
    assert [a["type"] for a in answers] == ["auth_challenge", "auth_failed"]
    assert hub.code_state(code)["state"] == "pending" and hub.trusted() == {}
    time.sleep(0.1)
    pc.delivered.assert_not_called()


def test_expired_code_is_told(pc):
    code = pc.show_code()
    entry = code.entry()
    entry["expires"] = (datetime.datetime.now() - datetime.timedelta(minutes=1)).isoformat()
    hub.save_trusted_entry(PC, entry)
    answers = pc.call(PHONE, code.secret)
    assert [a["type"] for a in answers] == ["auth_failed"] and "expired" in answers[0]["reason"]
    assert hub.code_state(code)["state"] == "expired" and hub.trusted() == {}


def test_phone_from_before_keys_keeps_working(pc):
    hub.save_trusted_entry(PHONE, {"added": "2026-11-16T20:42:21"})
    code = pc.show_code()
    assert pc.call(PHONE, "ab" * 32) == []      # never asked for a key it may not have
    pc.delivered.assert_called_once()
    assert hub.trusted() == {PHONE: {"added": "2026-11-16T20:42:21"}}
    hub.remove_trusted(PHONE)                   # and removing it leaves the code usable
    assert paired(pc.call(PHONE, scan(code)))


def test_first_phone_without_any_code_is_pinned(pc):
    assert pc.call(PHONE, "ab" * 32) == []
    assert list(hub.trusted()) == [PHONE]
    assert [a["type"] for a in pc.call(OTHER, "ab" * 32)] == ["auth_failed"]


def test_removed_phone_stays_away(pc):
    assert pc.call(PHONE, "ab" * 32) == []
    hub.remove_trusted(PHONE)
    assert [a["type"] for a in pc.call(PHONE, "ab" * 32)] == ["auth_failed"]
    assert hub.trusted() == {}
    assert paired(pc.call(PHONE, scan(pc.show_code())))


def test_damaged_key_lets_nobody_in(pc):
    hub.save_trusted_entry(PHONE, {"name": "Pixel", "secret": "short"})
    assert [a["type"] for a in pc.call(PHONE, "ab" * 32)] == ["auth_failed"]
    pc.delivered.assert_not_called()


def test_reply_to_an_earlier_connection_is_passed_over():
    auth = session.Authenticator("ab" * 32, PC)
    assert auth.stale({"nonce": "0" * 32} if auth.challenge() else {})
