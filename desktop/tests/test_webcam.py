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


def test_other_apps_always_get_the_same_size():
    """Upright or sideways, the virtual camera's picture keeps its size."""
    import gi
    gi.require_version("Gst", "1.0")
    from gi.repository import Gst
    Gst.init(None)
    for width, height in ((640, 480), (480, 640)):
        branch = webcam.sink("/dev/video10", 1280, 720).replace(
            "v4l2sink device=/dev/video10 sync=false", "appsink name=out")
        pipe = Gst.parse_launch(f"videotestsrc num-buffers=2 ! video/x-raw,width={width},height={height} "
                                "! tee name=t " + branch)
        pipe.set_state(Gst.State.PLAYING)
        sample = pipe.get_by_name("out").emit("try-pull-sample", 5 * Gst.SECOND)
        caps = sample.get_caps().get_structure(0)
        assert (caps.get_value("width"), caps.get_value("height")) == (1280, 720)
        pipe.set_state(Gst.State.NULL)


def test_setup_says_when_it_was_cancelled(monkeypatch):
    class Result:
        returncode, stdout, stderr = 126, "", ""
    monkeypatch.setattr(webcam.subprocess, "run", lambda *_a, **_k: Result())
    assert webcam.set_up() == "Virtual camera: cancelled"


def test_camera_or_microphone_only():
    assert webcam.mode({}) == webcam.mode(None) == webcam.mode({"mode": "nonsense"}) == "both"
    assert [(webcam.uses_camera(m), webcam.uses_mic(m)) for m, _label in webcam.MODES] == [
        (True, True), (True, False), (False, True)]
    assert webcam.MODES[webcam.mode_index("mic")][0] == "mic"
    assert "mode" in webcam.CONFIG_KEYS         # or the phone would never hear of it
