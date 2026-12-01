"""Link quality is computed from measured pings only; these pin the rules."""

import datetime

import pytest

import quality


def test_round_trip_is_measured_from_matching_pong():
    monitor = quality.LinkMonitor(now=0)
    ping = monitor.next_ping(mono=100.0)
    assert ping == {"type": "ping", "seq": 1}
    assert monitor.pong({"seq": 1}, mono=100.045) == pytest.approx(0.045)
    snap = monitor.snapshot(now=1, mono=100.1)
    assert snap["rtt_ms"] == 45
    assert snap["samples"] == 1
    assert snap["supports_ping"] is True


def test_unknown_or_repeated_pong_is_ignored():
    monitor = quality.LinkMonitor(now=0)
    monitor.next_ping(mono=1.0)
    assert monitor.pong({"seq": 99}, mono=1.1) is None
    assert monitor.pong({"seq": "junk"}, mono=1.1) is None
    assert monitor.pong({"seq": 1}, mono=1.2) is not None
    assert monitor.pong({"seq": 1}, mono=1.3) is None   # replayed
    assert monitor.snapshot(now=0, mono=1.4)["samples"] == 1


def test_unanswered_pings_count_as_lost_after_timeout():
    monitor = quality.LinkMonitor(now=0)
    monitor.next_ping(mono=0.0)
    snap = monitor.snapshot(now=0, mono=quality.PING_TIMEOUT_S + 1)
    assert snap["lost"] == 1


def test_no_measurement_is_not_scored():
    verdict = quality.score({"rtt_ms": None, "supports_ping": None, "idle_s": 3})
    assert verdict["score"] is None
    assert verdict["label"] == "Measuring…"
    old_app = quality.score({"rtt_ms": None, "supports_ping": False, "idle_s": 3})
    assert old_app["score"] is None
    assert old_app["label"] == "Not measured"


def test_silent_link_without_pings_is_stalled():
    verdict = quality.score({"rtt_ms": None, "supports_ping": False, "idle_s": 120})
    assert verdict["label"] == "Stalled"
    assert verdict["tone"] == "error"


def test_fast_clean_link_is_excellent():
    verdict = quality.score({"rtt_ms": 40, "jitter_ms": 5, "lost": 0, "answered": 10,
                             "idle_s": 2})
    assert verdict["score"] == 100
    assert verdict["label"] == "Excellent"


def test_latency_loss_and_drops_lower_the_score():
    clean = quality.score({"rtt_ms": 60, "lost": 0, "answered": 12, "idle_s": 1})["score"]
    slow = quality.score({"rtt_ms": 1200, "lost": 0, "answered": 12, "idle_s": 1})
    lossy = quality.score({"rtt_ms": 60, "lost": 6, "answered": 6, "idle_s": 1})
    unstable = quality.score({"rtt_ms": 60, "lost": 0, "answered": 12, "idle_s": 1},
                             drops_last_hour=3)
    assert slow["score"] < clean and any("latency" in r for r in slow["reasons"])
    assert lossy["score"] < clean and any("unanswered" in r for r in lossy["reasons"])
    assert unstable["score"] < clean and any("drops" in r for r in unstable["reasons"])
    worst = quality.score({"rtt_ms": 900, "jitter_ms": 300, "lost": 10, "answered": 2,
                           "idle_s": 200}, drops_last_hour=5)
    assert worst["label"] == "Poor"
    assert 0 <= worst["score"] < 40


def test_drops_since_counts_only_recent_disconnects_of_that_phone():
    now = datetime.datetime.now()
    recent = (now - datetime.timedelta(minutes=10)).isoformat(timespec="seconds")
    old = (now - datetime.timedelta(hours=3)).isoformat(timespec="seconds")
    events = [
        {"event": "disconnected", "address": "AA:BB:CC:DD:EE:FF", "at": recent},
        {"event": "disconnected", "address": "aa:bb:cc:dd:ee:ff", "at": recent},
        {"event": "disconnected", "address": "AA:BB:CC:DD:EE:FF", "at": old},
        {"event": "connected", "address": "AA:BB:CC:DD:EE:FF", "at": recent},
        {"event": "disconnected", "address": "11:22:33:44:55:66", "at": recent},
        {"event": "disconnected", "address": "AA:BB:CC:DD:EE:FF", "at": "garbage"},
    ]
    since = (now - datetime.timedelta(hours=1)).timestamp()
    assert quality.drops_since(events, "AA:BB:CC:DD:EE:FF", since) == 2


def test_idle_bluetooth_sniff_latency_is_not_penalised():
    """Measured on a real phone: ~320 ms ±165 ms with zero loss is a healthy link."""
    verdict = quality.score({"rtt_ms": 324, "jitter_ms": 165, "lost": 0, "answered": 11,
                             "idle_s": 0.6})
    assert verdict["score"] == 100
    assert verdict["label"] == "Excellent"
