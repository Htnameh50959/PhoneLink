"""Connection quality for one phone link, from measurements only.

The receiver pings each phone over Bluetooth every PING_INTERVAL_S and the
phone answers with a pong (apps that predate the ping capability never answer,
and that is reported as such, not guessed). Quality is then derived from four
things that were actually observed:

* round-trip time of recent pings (median and jitter),
* how many recent pings went unanswered,
* how long ago the phone last said anything at all,
* how often the link dropped in the last hour (from the reconnect ledger).

Standard library only, so it is unit-tested without Bluetooth.
"""

import statistics
import time

PING_INTERVAL_S = 10
# Calibrated on a real phone (vivo V2307, Android 15, 2026-11-30): an idle
# classic-Bluetooth RFCOMM link sits in sniff mode, giving round trips of
# ~190–360 ms with ±140–175 ms jitter and no losses. That is a healthy link, so
# latency only counts against the score above these levels.
LATENCY_OK_MS = 400
LATENCY_HIGH_MS = 800
JITTER_OK_MS = 250
PING_TIMEOUT_S = 6
SAMPLES = 12


class LinkMonitor:
    """Round trips and liveness for one link. Thread-safe enough for the GIL:
    every mutation is a single append/assignment on the owning thread."""

    def __init__(self, now=None):
        self.connected_at = now if now is not None else time.time()
        self.last_rx = self.connected_at
        self.rtts = []              # seconds, newest last
        self.sent = {}              # seq -> monotonic send time
        self.lost = 0               # unanswered pings in the current window
        self.answered = 0
        self.seq = 0
        self.supports_ping = None   # True after a pong, False if the app can't answer
        self.supports_ping_capability = False  # set from the phone's hello

    # ------------------------------------------------------------ traffic
    def received(self, now=None):
        self.last_rx = now if now is not None else time.time()

    def next_ping(self, mono=None):
        """Register an outgoing ping; returns the message to send."""
        mono = mono if mono is not None else time.monotonic()
        self._expire(mono)
        self.seq += 1
        self.sent[self.seq] = mono
        return {"type": "ping", "seq": self.seq}

    def pong(self, message, mono=None):
        """A pong arrived; returns the round trip in seconds or None if unknown."""
        mono = mono if mono is not None else time.monotonic()
        try:
            seq = int(message.get("seq"))
        except (TypeError, ValueError):
            return None
        started = self.sent.pop(seq, None)
        if started is None:
            return None
        rtt = max(0.0, mono - started)
        self.rtts.append(rtt)
        del self.rtts[:-SAMPLES]
        self.answered += 1
        self.supports_ping = True
        return rtt

    def _expire(self, mono):
        for seq, started in list(self.sent.items()):
            if mono - started > PING_TIMEOUT_S:
                self.sent.pop(seq, None)
                self.lost += 1
        # Keep the loss counter about the recent window, not the whole session.
        window = self.lost + self.answered
        if window > SAMPLES:
            scale = SAMPLES / window
            self.lost = int(round(self.lost * scale))
            self.answered = int(round(self.answered * scale))

    # ------------------------------------------------------------ reading
    def snapshot(self, now=None, mono=None):
        now = now if now is not None else time.time()
        mono = mono if mono is not None else time.monotonic()
        self._expire(mono)
        rtts = list(self.rtts)
        return {
            "connected_at": self.connected_at,
            "idle_s": round(max(0.0, now - self.last_rx), 1),
            "rtt_ms": round(statistics.median(rtts) * 1000) if rtts else None,
            "jitter_ms": round(statistics.pstdev(rtts) * 1000) if len(rtts) >= 2 else None,
            "samples": len(rtts),
            "lost": self.lost,
            "answered": self.answered,
            "supports_ping": self.supports_ping,
        }


def score(snapshot, drops_last_hour=0):
    """Rate a link from a LinkMonitor snapshot.

    Returns {"score": 0..100 | None, "label", "tone", "reasons": [...]}. The
    score is None (label "Measuring…" or "Not measured") when there is nothing
    real to rate yet.
    """
    reasons = []
    snapshot = snapshot or {}
    rtt = snapshot.get("rtt_ms")
    jitter = snapshot.get("jitter_ms")
    lost = int(snapshot.get("lost") or 0)
    answered = int(snapshot.get("answered") or 0)
    idle = float(snapshot.get("idle_s") or 0.0)
    supports = snapshot.get("supports_ping")

    if rtt is None:
        if supports is False:
            label = "Not measured"
            reasons.append("This phone app does not answer pings; update it to measure latency")
        else:
            label = "Measuring…"
            reasons.append("Waiting for the first round trip")
        if idle > 90:
            return {"score": 10, "label": "Stalled", "tone": "error",
                    "reasons": reasons + [f"Nothing heard from the phone for {int(idle)} s"]}
        return {"score": None, "label": label, "tone": "off", "reasons": reasons}

    value = 100.0
    if rtt > LATENCY_OK_MS:
        value -= min(40.0, (rtt - LATENCY_OK_MS) / 20.0)
        if rtt > LATENCY_HIGH_MS:
            reasons.append(f"High latency ({rtt} ms)")
    if jitter is not None and jitter > JITTER_OK_MS:
        value -= min(15.0, (jitter - JITTER_OK_MS) / 20.0)
        reasons.append(f"Unsteady latency (±{jitter} ms)")
    total = lost + answered
    if total and lost:
        loss = lost / total
        value -= min(40.0, loss * 80.0)
        reasons.append(f"{lost} of the last {total} pings went unanswered")
    if idle > 45:
        value -= min(30.0, (idle - 45) / 2.0)
        reasons.append(f"Quiet for {int(idle)} s")
    if drops_last_hour:
        value -= min(25.0, drops_last_hour * 8.0)
        reasons.append(f"{drops_last_hour} drop{'s' if drops_last_hour != 1 else ''} in the last hour")

    value = int(max(0.0, min(100.0, round(value))))
    if value >= 85:
        label, tone = "Excellent", "good"
    elif value >= 65:
        label, tone = "Good", "good"
    elif value >= 40:
        label, tone = "Fair", "warn"
    else:
        label, tone = "Poor", "error"
    if not reasons:
        reasons.append(f"{rtt} ms round trip, no losses (normal for an idle Bluetooth link)")
    return {"score": value, "label": label, "tone": tone, "reasons": reasons}


def drops_since(events, address, since):
    """Count "disconnected" ledger events for one address after a timestamp."""
    import datetime

    count = 0
    wanted = str(address or "").upper()
    for event in events or []:
        if event.get("event") != "disconnected":
            continue
        if wanted and str(event.get("address") or "").upper() != wanted:
            continue
        try:
            moment = datetime.datetime.fromisoformat(str(event.get("at"))).timestamp()
        except (TypeError, ValueError):
            continue
        if moment >= since:
            count += 1
    return count
