import json
import os
import threading

from filetransfer import Session, TransferNode, safe_name, unique_path


def test_safe_name_strips_directory_traversal():
    assert safe_name("../../etc/passwd") == "passwd"
    assert safe_name("..\\..\\Windows\\System32\\cmd.exe") == "cmd.exe"
    assert safe_name("/etc/shadow") == "shadow"


def test_safe_name_removes_nul_and_separators():
    assert "\x00" not in safe_name("evil\x00.png")
    assert "/" not in safe_name("a/b")
    assert "\\" not in safe_name("a\\b")


def test_safe_name_keeps_ordinary_names():
    assert safe_name("holiday photo.jpg") == "holiday photo.jpg"
    assert safe_name("archive.tar.gz") == "archive.tar.gz"


def test_safe_name_has_a_fallback():
    assert safe_name("") == "file"
    assert safe_name(None) == "file"
    assert len(safe_name("a" * 500)) == 200


def test_unique_path_returns_the_name_when_free(tmp_path):
    assert unique_path(str(tmp_path), "note.txt") == os.path.join(str(tmp_path), "note.txt")


def test_unique_path_avoids_existing_file_and_part(tmp_path):
    (tmp_path / "note.txt").write_text("x")
    (tmp_path / "note (1).txt.part").write_text("x")
    assert unique_path(str(tmp_path), "note.txt") == os.path.join(str(tmp_path), "note (2).txt")


def test_cancel_incoming_discards_partial_files(tmp_path):
    final = tmp_path / "incoming.bin"
    partial = tmp_path / "incoming.bin.part"
    partial.write_bytes(b"partial")
    session = Session("session", "phone", {"file": {"path": str(final), "done": False}}, {})
    node = TransferNode.__new__(TransferNode)
    node.lock = threading.Lock()
    node.session = session
    node.progress = {"finished": False}
    node.log = lambda _message: None

    assert node.cancel_incoming()
    assert session.cancelled
    assert not partial.exists()
    assert node.progress["finished"] and node.progress["failed"]
    assert not node.cancel_incoming()


def test_upload_offset_only_exposes_valid_partner_session(tmp_path):
    part = tmp_path / "document.pdf.part"
    part.write_bytes(b"partial")
    session = Session("sid", "192.0.2.10", {
        "fid": {"token": "token", "path": str(tmp_path / "document.pdf"),
                "size": 20, "done": False}
    }, {})
    node = TransferNode.__new__(TransferNode)
    node.lock = threading.Lock()
    node.session = session

    class Handler:
        client_address = ("192.0.2.10", 1234)

        def send_response(self, code):
            self.code = code

        def send_header(self, *_args):
            pass

        def end_headers(self):
            pass

        class Writer:
            data = b""

            def write(self, data):
                self.data = data

        wfile = Writer()

    handler = Handler()
    node._offset(handler, "192.0.2.10", {
        "sessionId": "sid", "fileId": "fid", "token": "token"
    })

    assert handler.code == 200
    assert json.loads(handler.wfile.data) == {"offset": len(b"partial"), "done": False}

    denied = Handler()
    node._offset(denied, "192.0.2.11", {
        "sessionId": "sid", "fileId": "fid", "token": "token"
    })
    assert denied.code == 403


def test_resumable_path_reuses_matching_partial(tmp_path):
    import json as _json
    from filetransfer import resumable_path
    part = tmp_path / "video.mp4.part"
    part.write_bytes(b"x" * 10)
    (tmp_path / "video.mp4.part.json").write_text(_json.dumps({"size": 100, "sha256": "ab", "from": "fp"}))
    assert resumable_path(str(tmp_path), "video.mp4", 100, "ab", "fp") == str(tmp_path / "video.mp4")
    # a different file (size, hash or sender) never continues someone else's partial
    assert resumable_path(str(tmp_path), "video.mp4", 101, "ab", "fp") is None
    assert resumable_path(str(tmp_path), "video.mp4", 100, "cd", "fp") is None
    assert resumable_path(str(tmp_path), "video.mp4", 100, "ab", "other") is None
