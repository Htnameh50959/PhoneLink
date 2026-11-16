import os

from filetransfer import safe_name, unique_path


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
