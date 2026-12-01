"""Quality requests sent to the phone's encoder are normalised and clamped."""

from remote import mirror_quality


def test_preset_alone_selects_the_phone_preset():
    assert mirror_quality({"preset": "sharp"}) == {"preset": "sharp"}
    assert mirror_quality({"preset": "balanced", "fps": 30}) == {"preset": "balanced"}


def test_custom_values_are_clamped():
    out = mirror_quality({"preset": "custom", "max_short": 9999, "fps": 5, "bitrate": 1})
    assert out == {"max_short": 2160, "fps": 10, "bitrate": 500_000}


def test_garbage_is_dropped_and_adaptive_kept():
    out = mirror_quality({"preset": "nonsense", "fps": "fast", "adaptive": 0})
    assert out == {"adaptive": False}
    assert mirror_quality(None) == {}
