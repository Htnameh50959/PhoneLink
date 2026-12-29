"""Continue on another device, the clipboard history on the phone, and what each side may ask for."""

import os
import sqlite3
import threading
import time

import pytest

import arrival
import clipboard_filter
import fastlink
import hub
from filetransfer import Peer, TransferNode
from remote import command_allowed, remote_policy
from url_utils import first_link, only_link

PNG = b"\x89PNG\r\n\x1a\n" + b"x" * 20


class Link:
    def __init__(self, **more):
        self.sent = []
        self.__dict__.update(more)

    def send(self, message):
        self.sent.append(message)


@pytest.fixture
def bridge(tmp_path, monkeypatch):
    b = fastlink.Bridge.__new__(fastlink.Bridge)
    b.lock = threading.RLock()
    b.logged, b.opened, b.copied = [], [], []
    b.log = b.logged.append
    b.phone_devices, b.selected_phone, b.phone, b.bt = {}, None, {}, None
    b.set_clipboard = b.copied.append
    b.settings = {}
    b.remote = type("R", (), {"policy": lambda _self: remote_policy(b.settings)})()
    monkeypatch.setattr(fastlink, "load_settings", lambda: dict(b.settings))
    monkeypatch.setattr("remote.subprocess.Popen", lambda cmd, **_k: b.opened.append(cmd))
    monkeypatch.setattr(hub, "WORKSPACE_DB", str(tmp_path / "w.sqlite3"))
    return b


# ---------------------------------------------------------------- capabilities
def test_hello_names_what_this_computer_can_do(bridge):
    bridge.node = type("N", (), {"me": type("M", (), {"fingerprint": "f", "port": 1, "alias": "pc"})})()
    link = Link()
    bridge._send_hello(link, ["1.2.3.4"])
    assert {"open_url", "clip_history", "open_transfer"} <= set(link.sent[0]["capabilities"])


def test_renamed_phone_keeps_its_model_for_the_backup(bridge):
    bridge._use_link = lambda link: None
    link = Link(address="AA:BB:CC:DD:EE:FF")
    bridge.on_phone_hello({"fingerprint": "f", "phone": "My\u202e\nphone\x00", "model": "Acme One"}, link)
    assert link.name == "My phone (EEFF)" and link.device["model"] == "Acme One (EEFF)"
    old = Link(address="AA:BB:CC:DD:EE:FF")
    bridge.on_phone_hello({"fingerprint": "f", "phone": "Acme One"}, old)       # an app before 1.6
    assert old.device["model"] == old.name == "Acme One (EEFF)"


@pytest.mark.parametrize("value,name", [(None, "phone"), (7, "phone"), ({}, "phone"), ("  ", "phone"),
                                        ("a" * 500, "a" * 60), ("\u200bA\tB", "A B")])
def test_names_from_the_phone_are_cleaned(value, name):
    assert arrival.device_name(value) == name


# ----------------------------------------------------------------------- links
def test_link_from_the_phone_opens(bridge):
    link = Link()
    bridge.on_bt_message({"type": "open_url", "url": "https://example.com/a?b=1"}, "p", link)
    assert bridge.opened == [["xdg-open", "https://example.com/a?b=1"]]
    assert link.sent == [{"type": "open_url_result", "ok": True}]


@pytest.mark.parametrize("url", ["file:///etc/passwd", "javascript:alert(1)", "smb://x/y", "", None, 5, ["https://a.b"],
                                 "https://u:p@bank.com", "https://a.b/ --flag", "--help", "ftp://a.b"])
def test_anything_but_a_web_link_is_refused(bridge, url):
    link = Link()
    bridge.on_bt_message({"type": "open_url", "url": url}, "p", link)
    if bridge.opened:                       # a word without a scheme is at most a (dead) https address
        assert bridge.opened[0][1].startswith("https://") and " " not in bridge.opened[0][1]
    else:
        assert link.sent[0]["ok"] is False


def test_links_have_their_own_permission_that_starts_as_power():
    assert remote_policy({})["links"] is True
    assert remote_policy({"remote": {"power": False}})["links"] is False        # off before: stays off
    only_links = remote_policy({"remote": {"power": False, "links": True}})
    assert command_allowed(only_links, "power", "open-url") and not command_allowed(only_links, "power", "lock")
    no_links = remote_policy({"remote": {"links": False}})
    assert command_allowed(no_links, "power", "lock") and not command_allowed(no_links, "power", "open-url")


def test_link_refused_when_turned_off(bridge):
    bridge.settings = {"remote": {"power": False}}
    link = Link()
    bridge.on_bt_message({"type": "open_url", "url": "https://example.com"}, "p", link)
    assert not bridge.opened and "turned off" in link.sent[0]["error"]


def test_finding_links():
    assert first_link("see (https://a.org/x_(y)) now") == "https://a.org/x_(y)"
    assert first_link("go to www.a.org/b.") == "https://www.a.org/b"
    assert first_link("mail me@a.org or file:///x") is None
    assert only_link(" https://a.org/x \n") == "https://a.org/x"
    assert only_link("https://a.org and more") is None and only_link("word") is None


# ------------------------------------------------------------------- clipboard
def test_each_direction_and_kind_has_its_switch(bridge):
    bridge.remote_clip = ("", 0)
    bridge.set_image_clipboard = lambda data, mime: bridge.copied.append(mime)
    picture = {"type": "clipboard_image", "mime": "image/png", "data": "iVBORw0KGgo="}
    bridge.settings = {"clipboard_from_phone": False, "clipboard_image_from_phone": True}
    bridge.on_bt_message({"type": "clipboard", "text": "hello"}, "p")
    bridge.on_bt_message(picture, "p")
    assert bridge.copied == ["image/png"]
    assert fastlink.pictures_from_phone({}) is True
    assert fastlink.pictures_from_phone({"clipboard_image_sync": False}) is False      # off before: stays off
    assert fastlink.pictures_from_phone({"clipboard_image_sync": False, "clipboard_image_from_phone": True})


@pytest.mark.parametrize("message", [{"text": None}, {"text": 5}, {"text": {"a": 1}}, {}])
def test_odd_clipboard_messages_are_ignored(bridge, message):
    bridge.on_bt_message({"type": "clipboard", **message}, "p")
    bridge.on_bt_message({"type": "clipboard_image", "mime": 5, "data": 9}, "p")
    bridge.on_bt_message({"type": "clipboard_image", "mime": "image/png", "data": "bm90IGEgcGljdHVyZQ=="}, "p")
    assert bridge.copied == []


def test_history_of_1_2_7_gets_the_new_columns(tmp_path):
    path = tmp_path / "old.sqlite3"
    old = sqlite3.connect(path)
    old.execute("CREATE TABLE clipboard_history (id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL "
                "DEFAULT 'text', content TEXT NOT NULL, source TEXT NOT NULL DEFAULT 'PC', created_at TEXT NOT NULL)")
    old.execute("INSERT INTO clipboard_history(content, created_at) VALUES ('kept', '2026-01-01T10:00:00')")
    old.commit()
    old.close()
    assert b"kept" in path.read_bytes()
    hub.record_clipboard("new", "PC", path=str(path))
    assert b"kept" not in path.read_bytes() and b"new" not in path.read_bytes().replace(b"new.", b"")
    assert [i["text"] for i in hub.clipboard_page(str(path))] == ["new", "kept"]
    hub.ensure_clipboard_schema(sqlite3.connect(path))      # and again, as the other process would


def test_pinned_survives_the_limit_and_codes_expire(tmp_path, monkeypatch):
    path = str(tmp_path / "h.sqlite3")
    monkeypatch.setattr(hub, "CLIPBOARD_KEEP", 3)
    monkeypatch.setattr("notification_policy.load_settings", lambda: {"clipboard_expire_minutes": 10})
    hub.record_clipboard("first", "PC", path=path)
    database = sqlite3.connect(path)
    assert hub.pin_clipboard(database, 1, True) and not hub.pin_clipboard(database, 99, True)
    for text in ("a", "b", "c", "d"):
        hub.record_clipboard(text, "PC", path=path)
    hub.record_clipboard("482 913", "Phone", path=path)
    hub.record_clipboard("note to self", "Phone", path=path, sensitive=True)
    assert [i["text"] for i in hub.clipboard_page(path)] == ["first", "note to self", "482 913", "d"]
    # the phone doesn't store what is about to be forgotten
    assert [i["soon"] for i in hub.clipboard_page(path)] == [False, True, True, False]
    later = time.time() + 601
    assert [i["text"] for i in hub.clipboard_page(path, later)] == ["first", "d"]


def test_expiry_can_be_turned_off_and_ignores_nonsense():
    assert hub.clipboard_expiry("482913", minutes=0) is None
    assert hub.clipboard_expiry("482913", minutes="soon") is None
    assert hub.clipboard_expiry("482913", minutes=1, now=100) == 160
    assert hub.clipboard_expiry("see you at 10", minutes=1) is None
    assert clipboard_filter.short_lived("Your verification code is 4821") and not clipboard_filter.short_lived("1234")


def test_history_page_hides_secrets_and_stays_small(tmp_path):
    path = str(tmp_path / "h.sqlite3")
    database = sqlite3.connect(path)
    hub.ensure_clipboard_schema(database)
    for text in ["Tr0ub4dor&3xyz", *("x" * 30_000 + str(i) for i in range(20)), "Hidden: looked like a password (9 characters)"]:
        database.execute("INSERT INTO clipboard_history(content, created_at) VALUES (?, 'garbage')", (text,))
    database.commit()
    page = hub.clipboard_page(path)
    assert page and all(set(i["text"]) == {"x"} and i["cut"] and i["at"] == 0 for i in page)
    assert sum(len(i["text"]) for i in page) <= hub.CLIP_PAGE_TOTAL


def test_history_request_answers_the_phone_that_asked(bridge):
    hub.record_clipboard("hello", "PC")
    link = Link()
    bridge._clip_history({"type": "clip_history"}, link)
    assert link.sent[0]["ok"] and [i["text"] for i in link.sent[0]["items"]] == ["hello"]
    row = link.sent[0]["items"][0]["id"]
    bridge._clip_history({"action": "pin", "id": row, "pinned": True}, link)
    assert link.sent[1]["items"][0]["pinned"] is True
    for bad in ("1 OR 1=1", None, True, 2 ** 80, -1, {}):
        bridge._clip_history({"action": "pin", "id": bad, "pinned": True}, link)
        assert link.sent[-1]["error"] == "That entry is gone"
    bridge._clip_history({"action": "delete", "id": row}, link)
    assert len(link.sent[-1]["items"]) == 1                      # the phone can't delete
    bridge.settings = {"clipboard_history_on_phone": False}
    bridge._clip_history({}, link)
    assert link.sent[-1]["ok"] is False and link.sent[-1]["items"] == []


# ------------------------------------------------------------- open on arrival
@pytest.mark.parametrize("name,data,ok", [
    ("a.png", PNG, True), ("a.JPG", b"\xff\xd8\xff\xe0", True), ("a.pdf", b"%PDF-1.7", True),
    ("a.webp", b"RIFF1234WEBPVP8 ", True), ("a.webp", b"RIFF1234WAVEfmt ", False),
    ("a.png", b"#!/bin/sh\nrm -rf ~", False), ("a.sh", PNG, False), ("a.desktop", PNG, False),
    ("a.svg", b"<svg/>", False), ("a.html", b"<html>", False), ("a.png.exe", PNG, False), ("a", PNG, False)])
def test_only_real_pictures_and_pdfs_may_open(tmp_path, name, data, ok):
    path = tmp_path / name
    path.write_bytes(data)
    assert arrival.may_open(str(path)) is ok


def test_no_links_folders_or_missing_files_open(tmp_path):
    (tmp_path / "real.png").write_bytes(PNG)
    (tmp_path / "link.png").symlink_to(tmp_path / "real.png")
    (tmp_path / "dir.png").mkdir()
    assert not any(arrival.may_open(str(tmp_path / n)) for n in ("link.png", "dir.png", "gone.png"))


def test_opens_only_for_a_device_that_was_allowed(bridge, tmp_path):
    picture = tmp_path / "a.png"
    picture.write_bytes(PNG)
    bridge.phone_devices = {"f1": {"id": "f1", "address": "aa:bb"}}
    assert bridge._open_arrived(str(picture), "f1") is False
    bridge.settings = {"open_on_arrival": ["AA:BB"]}
    assert bridge._open_arrived(str(picture), "f1") is True and bridge.opened == [["xdg-open", str(picture)]]
    assert bridge._open_arrived(str(picture), "stranger") is False and bridge._open_arrived(str(picture), None) is False


def _transfer(tmp_path, monkeypatch, files, ask_open):
    monkeypatch.setattr("filetransfer.RECEIVE_DIR", str(tmp_path / "in"))
    arrived, notes = [], []
    node = TransferNode(log=lambda _m: None, notify=lambda *a: notes.append(a), is_partner=lambda _fp: True)
    node._ask = lambda *_a: True
    node.on_arrival = lambda path, fp: arrived.append(os.path.basename(path))
    server = _serve(node)
    try:
        paths = []
        for name in files:
            (tmp_path / name).write_bytes(PNG)
            paths.append(str(tmp_path / name))
        node.send(Peer("127.0.0.1", {"port": server.server_address[1], "fingerprint": "f", "alias": "me"}),
                  paths, open_there=ask_open)
        for _ in range(100):
            if notes:
                break
            time.sleep(0.02)
        time.sleep(0.05)
    finally:
        server.shutdown()
        server.server_close()
    return arrived, notes


def _serve(node):
    """The node's own request handling on a free local port; no multicast, nothing outside this computer."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *_):
            pass

        def do_GET(self):
            node._route(self, "GET")

        def do_POST(self):
            node._route(self, "POST")

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def test_open_travels_with_one_file_only(tmp_path, monkeypatch):
    assert _transfer(tmp_path, monkeypatch, ["a.png"], True)[0] == ["a.png"]


def test_ordinary_sends_and_batches_never_ask_to_open(tmp_path, monkeypatch):
    arrived, notes = _transfer(tmp_path, monkeypatch, ["a.png"], False)
    assert arrived == [] and len(notes) == 1 and len(notes[0]) == 3
    assert _transfer(tmp_path, monkeypatch, ["b.png", "c.png"], True)[0] == []


# ------------------------------------------------------------ continue on phone
def test_continue_picks_link_text_and_files(bridge, monkeypatch):
    sent, files = [], []
    bridge.phone = {"id": "f", "alias": "P"}
    bridge._bt_send = lambda message, phone=None: sent.append(message) or True
    bridge.send_files = lambda paths, phone, open_there=False: files.append((paths, open_there))
    assert bridge.continue_on_phone("https://a.org") == "link" and sent[-1] == {"type": "open_url", "url": "https://a.org"}
    assert bridge.continue_on_phone("some words") == "text" and sent[-1]["type"] == "clipboard"
    monkeypatch.setattr(fastlink, "_clipboard_files", lambda: ["/x/a.pdf"])
    assert bridge.continue_on_phone() == "file" and files == [(["/x/a.pdf"], True)]
    with pytest.raises(RuntimeError):
        bridge.continue_on_phone("  ")
    bridge.phone = None
    with pytest.raises(RuntimeError):
        bridge.continue_on_phone("text")


def test_files_in_a_uri_list(tmp_path):
    (tmp_path / "a b.txt").write_text("x")
    listed = f"# comment\r\nfile://{tmp_path}/a%20b.txt\r\nfile://server/share/x\r\nhttps://a.org\r\nfile:///gone\r\n"
    assert fastlink.files_in(listed) == [str(tmp_path / "a b.txt")]


# ----------------------------------------------------- encryption of the history
def test_nothing_is_written_without_a_key(tmp_path, monkeypatch):
    import vault

    def none(_prompt):
        raise vault.NoKey("locked")
    monkeypatch.setattr(vault, "_from_store", none)
    path = str(tmp_path / "h.sqlite3")
    with pytest.raises(vault.NoKey):
        hub.record_clipboard("private words", "PC", path=path)
    assert vault.why() == "locked" and b"private words" not in open(path, "rb").read()


def test_changed_or_foreign_entries_are_left_out(tmp_path, monkeypatch):
    import vault
    path = str(tmp_path / "h.sqlite3")
    hub.record_clipboard("one", "PC", path=path)
    hub.record_clipboard("two", "PC", path=path)
    database = sqlite3.connect(path)
    stored = database.execute("SELECT content FROM clipboard_history WHERE id=1").fetchone()[0]
    database.execute("UPDATE clipboard_history SET content=? WHERE id=1", (("A" if stored[0] != "A" else "B") + stored[1:],))
    database.commit()
    assert [i["text"] for i in hub.clipboard_page(path)] == ["two"]
    monkeypatch.setattr(vault, "_key", b"z" * 32)
    assert hub.clipboard_page(path) == []


def test_a_code_is_cleared_only_while_it_is_still_there(monkeypatch):
    import phone_notify_receiver as receiver
    clip, timers = {"text": "", "locked": False}, []

    def run(command, input=None, **_more):
        if input is not None:
            clip["text"] = input
        return type("R", (), {"stdout": clip["text"]})()
    monkeypatch.setattr(receiver, "_clipboard_backend", lambda: "x11")
    monkeypatch.setattr(receiver.screen_lock, "is_locked", lambda: clip["locked"])
    monkeypatch.setattr(receiver.subprocess, "run", run)
    monkeypatch.setattr(receiver.threading, "Timer", lambda _s, clear: timers.append(clear) or type(
        "T", (), {"start": lambda _self: None})())
    assert receiver.copy_otp_for_one_minute("482913") and clip["text"] == "482913"
    timers.pop()()
    assert clip["text"] == ""
    receiver.copy_otp_for_one_minute("482913")
    clip["text"] = "my own copy"
    timers.pop()()
    assert clip["text"] == "my own copy"
    clip["locked"] = True
    assert receiver.copy_otp_for_one_minute("482913") is False and clip["text"] == "my own copy"
