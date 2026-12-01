import os

import webcam


def _fake(tmp_path, number, name):
    entry = tmp_path / f"video{number}"
    entry.mkdir()
    (entry / "name").write_text(name + "\n")


def test_finds_phonelink_loopback_first(tmp_path):
    _fake(tmp_path, 0, "Integrated_Webcam_HD: Integrate")
    _fake(tmp_path, 7, "Dummy video device (0x0000)")
    _fake(tmp_path, 10, "PhoneLink Camera")
    assert webcam.loopback_device(str(tmp_path)) == "/dev/video10"


def test_no_loopback(tmp_path):
    _fake(tmp_path, 0, "Integrated_Webcam_HD")
    assert webcam.loopback_device(str(tmp_path)) is None


def test_flip_and_size():
    assert webcam.flip_methods(90, False) == ("clockwise", "none")
    assert webcam.flip_methods(-90, True) == ("counterclockwise", "horizontal-flip")
    assert webcam.output_size(1280, 720, 90) == (720, 1280)
    assert webcam.output_size(1280, 720, 180) == (1280, 720)
