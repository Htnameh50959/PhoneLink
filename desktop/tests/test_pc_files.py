import os
import time

import pytest

import pc_files
from remote import remote_policy


@pytest.fixture
def fake_home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("HOME", str(h))
    return h


def _files(policy=None, sent=None, expected=None, trashed=None):
    sent = [] if sent is None else sent
    replies = []

    def send_files(paths, phone):
        sent.append((paths, phone))
        return len(paths)

    def expect(phone, folder):
        if expected is not None:
            expected.append((phone, folder))
        return True

    pf = pc_files.PcFiles(log=lambda _m: None, send=lambda m, _p: replies.append(m) or True,
                          policy=lambda: policy if policy is not None else {"files": True},
                          send_files=send_files, expect_upload=expect,
                          trash=(lambda paths: trashed.extend(paths)) if trashed is not None else None)
    return pf, replies


def _ask(pf, replies, msg, phone="phone-1"):
    pf._run(msg, phone)
    return replies[-1]


def test_files_permission_defaults_on():
    assert remote_policy({})["files"] is True
    assert remote_policy({"remote": {"files": False}})["files"] is False


def test_listing_puts_folders_first_and_hides_dotfiles(fake_home):
    (fake_home / "b.txt").write_text("hello")
    (fake_home / "A folder").mkdir()
    (fake_home / ".secret").write_text("x")
    (fake_home / "a.txt").write_text("")
    page = pc_files.listing(str(fake_home))
    assert [e["n"] for e in page["entries"]] == ["A folder", "a.txt", "b.txt"]
    assert page["entries"][0]["d"] is True and page["entries"][2]["s"] == 5
    assert page["path"] == str(fake_home) and page["parent"] == str(fake_home.parent)
    shown = pc_files.listing(str(fake_home), hidden=True)
    assert ".secret" in [e["n"] for e in shown["entries"]]


def test_listing_pages(fake_home):
    for i in range(7):
        (fake_home / f"f{i}").write_text("")
    first = pc_files.listing(str(fake_home), page=3)
    assert len(first["entries"]) == 3 and first["more"] and first["total"] == 7
    last = pc_files.listing(str(fake_home), offset=6, page=3)
    assert [e["n"] for e in last["entries"]] == ["f6"] and not last["more"]


def test_empty_path_is_home_and_broken_links_are_listed(fake_home):
    os.symlink(str(fake_home / "gone"), str(fake_home / "dangling"))
    page = pc_files.listing("")
    assert page["path"] == str(fake_home)
    assert page["entries"] == [{"n": "dangling", "d": False, "s": 0, "m": 0}]


def test_root_is_browsable(fake_home):
    pf, replies = _files()
    reply = _ask(pf, replies, {"type": "pc_files", "id": 3, "action": "list", "path": "/"})
    assert reply["ok"] and reply["id"] == 3 and reply["path"] == "/" and reply["parent"] == ""
    assert reply["writable"] is False


def test_unreadable_folder_is_an_error_not_a_crash(fake_home):
    pf, replies = _files()
    reply = _ask(pf, replies, {"id": 1, "action": "list", "path": str(fake_home / "missing")})
    assert reply == {"type": "pc_files_reply", "id": 1, "action": "list", "ok": False,
                     "error": "Not found"}


def test_turned_off_refuses_everything(fake_home):
    pf, replies = _files(policy={"files": False})
    reply = _ask(pf, replies, {"id": 2, "action": "list", "path": ""})
    assert not reply["ok"] and reply["error"] == pc_files.OFF


def test_get_sends_files_only(fake_home):
    (fake_home / "a.pdf").write_text("pdf")
    (fake_home / "dir").mkdir()
    sent = []
    pf, replies = _files(sent=sent)
    reply = _ask(pf, replies, {"id": 4, "action": "get",
                               "paths": [str(fake_home / "a.pdf"), str(fake_home / "dir")]})
    assert reply["ok"] and reply["count"] == 1 and reply["skipped"] == 1
    assert sent == [([str(fake_home / "a.pdf")], "phone-1")]


def test_get_a_folder_alone_is_refused(fake_home):
    (fake_home / "dir").mkdir()
    sent = []
    pf, replies = _files(sent=sent)
    reply = _ask(pf, replies, {"id": 5, "action": "get", "paths": [str(fake_home / "dir")]})
    assert not reply["ok"] and "folders" in reply["error"] and sent == []


def test_upload_expects_a_folder_inside_home(fake_home, tmp_path):
    (fake_home / "Documents").mkdir()
    expected = []
    pf, replies = _files(expected=expected)
    reply = _ask(pf, replies, {"id": 6, "action": "upload", "dir": str(fake_home / "Documents")})
    assert reply["ok"] and expected == [("phone-1", str(fake_home / "Documents"))]
    outside = _ask(pf, replies, {"id": 7, "action": "upload", "dir": str(tmp_path)})
    assert not outside["ok"] and "home folder" in outside["error"] and len(expected) == 1


def test_symlink_out_of_home_is_not_writable(fake_home, tmp_path):
    (tmp_path / "elsewhere").mkdir()
    os.symlink(str(tmp_path / "elsewhere"), str(fake_home / "link"))
    pf, replies = _files()
    reply = _ask(pf, replies, {"id": 8, "action": "mkdir", "path": str(fake_home / "link"),
                               "name": "x"})
    assert not reply["ok"] and not (tmp_path / "elsewhere" / "x").exists()


def test_mkdir_and_rename(fake_home):
    pf, replies = _files()
    assert _ask(pf, replies, {"id": 9, "action": "mkdir", "path": str(fake_home), "name": "New"})["ok"]
    assert (fake_home / "New").is_dir()
    bad = _ask(pf, replies, {"id": 10, "action": "mkdir", "path": str(fake_home), "name": "../x"})
    assert not bad["ok"]
    assert _ask(pf, replies, {"id": 11, "action": "rename", "path": str(fake_home / "New"),
                              "name": "Old"})["ok"]
    assert (fake_home / "Old").is_dir() and not (fake_home / "New").exists()
    (fake_home / "taken").write_text("")
    clash = _ask(pf, replies, {"id": 12, "action": "rename", "path": str(fake_home / "Old"),
                               "name": "taken"})
    assert not clash["ok"] and "already" in clash["error"]
    home_rename = _ask(pf, replies, {"id": 13, "action": "rename", "path": str(fake_home),
                                     "name": "x"})
    assert not home_rename["ok"]


def test_trash_stays_inside_home(fake_home, tmp_path):
    (fake_home / "junk.txt").write_text("")
    (tmp_path / "system.txt").write_text("")
    trashed = []
    pf, replies = _files(trashed=trashed)
    assert _ask(pf, replies, {"id": 14, "action": "trash",
                              "paths": [str(fake_home / "junk.txt")]})["ok"]
    assert trashed == [str(fake_home / "junk.txt")]
    refused = _ask(pf, replies, {"id": 15, "action": "trash", "paths": [str(tmp_path / "system.txt")]})
    assert not refused["ok"] and trashed == [str(fake_home / "junk.txt")]
    assert not _ask(pf, replies, {"id": 16, "action": "trash", "paths": [str(fake_home)]})["ok"]


def test_handle_runs_off_the_bluetooth_thread(fake_home):
    pf, replies = _files()
    pf.handle({"id": 17, "action": "list", "path": ""}, "phone-1")
    deadline = time.time() + 3
    while not replies and time.time() < deadline:
        time.sleep(0.02)
    assert replies and replies[0]["ok"]


def test_expected_upload_lands_in_the_folder_once(tmp_path, monkeypatch):
    import filetransfer
    monkeypatch.setattr(filetransfer, "ID_PATH", str(tmp_path / "id.json"))
    node = filetransfer.TransferNode(log=lambda _m: None, notify=lambda *a: None,
                                     is_partner=lambda fp: fp == "fp")
    node.expect_upload("fp", str(tmp_path))
    assert node._take_expected("other") is None
    assert node._take_expected("fp") == str(tmp_path)
    assert node._take_expected("fp") is None          # one use
    node.expect_upload("fp", str(tmp_path), ttl=-1)
    assert node._take_expected("fp") is None          # expired


@pytest.mark.parametrize("name", ["../x", "a/b", "/etc/x", "..", ".", "", "  ", "a\x00b", "x" * 300, None])
def test_rename_refuses_names_that_are_paths(fake_home, name):
    (fake_home / "a.txt").write_text("x")
    pf, replies = _files()
    assert _ask(pf, replies, {"action": "rename", "path": str(fake_home / "a.txt"), "name": name})["ok"] is False
    assert [p.name for p in fake_home.iterdir()] == ["a.txt"]


def test_a_link_outside_that_points_home_cant_be_renamed_or_trashed(fake_home, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (fake_home / "docs").mkdir()
    link = outside / "shortcut"
    link.symlink_to(fake_home / "docs")
    trashed = []
    pf, replies = _files(trashed=trashed)
    assert _ask(pf, replies, {"action": "rename", "path": str(link), "name": "mine"})["ok"] is False
    assert _ask(pf, replies, {"action": "trash", "paths": [str(link)]})["ok"] is False
    assert link.is_symlink() and not trashed
    assert _ask(pf, replies, {"action": "rename", "path": str(fake_home / "docs"), "name": "Docs 2"})["ok"] is True
    assert _ask(pf, replies, {"action": "rename", "path": str(fake_home / "gone"), "name": "y"})["ok"] is False
