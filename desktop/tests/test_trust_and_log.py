import json
import os

import store


def test_no_phone_is_trusted_initially(tmp_path):
    path = str(tmp_path / "trusted.json")
    assert store.load_trusted(path) == {}
    assert not store.is_trusted(path, "AA:BB:CC:DD:EE:FF")


def test_trusting_writes_and_matches_case_insensitively(tmp_path):
    path = str(tmp_path / "trusted.json")
    phones = store.load_trusted(path)
    phones["aa:bb:cc:dd:ee:ff"] = {"added": "now"}
    store.save_trusted(path, phones)

    assert json.loads((tmp_path / "trusted.json").read_text())["phones"]
    assert store.is_trusted(path, "AA:BB:CC:DD:EE:FF")
    assert store.is_trusted(path, "aa:bb:cc:dd:ee:ff")


def test_unknown_addresses_are_still_rejected(tmp_path):
    path = str(tmp_path / "trusted.json")
    store.save_trusted(path, {"AA:BB:CC:DD:EE:FF": {"added": "now"}})
    assert not store.is_trusted(path, "11:22:33:44:55:66")
    assert not store.is_trusted(path, None)
    assert not store.is_trusted(path, "")


def test_corrupt_trust_file_means_nothing_is_trusted(tmp_path):
    path = tmp_path / "trusted.json"
    path.write_text("{not json")
    assert store.load_trusted(str(path)) == {}
    assert not store.is_trusted(str(path), "AA:BB:CC:DD:EE:FF")


def test_rotation_keeps_bounded_files(tmp_path):
    log_path = tmp_path / "notifications.jsonl"
    log_path.write_text("x" * 20)

    assert store.rotate_log(str(log_path), 10, 3)
    assert not log_path.exists()
    assert os.path.getsize(str(log_path) + ".1") == 20

    for _ in range(4):
        log_path.write_text("y" * 20)
        store.rotate_log(str(log_path), 10, 3)

    assert os.path.exists(str(log_path) + ".3")
    assert not os.path.exists(str(log_path) + ".4")


def test_small_log_is_not_rotated(tmp_path):
    log_path = tmp_path / "notifications.jsonl"
    log_path.write_text("small")
    assert not store.rotate_log(str(log_path), 10_000, 3)
    assert log_path.exists()
