"""Book-keeping for live phone-screen sessions, one per phone.

Before Phase 4 the receiver kept a single ``mirror_proc``: a second phone's
share killed the first phone's window, and clicks in any window went to
whichever phone was "active". Sessions are now keyed by the phone that sent the
one-time screen token, so each phone owns its own window, its own input path and
its own live statistics.

The statistics come from the window itself (``phone_screen.py`` writes a
``{"e": "stats", …}`` line every two seconds) plus the byte count the receiver
relays, so every number here is measured, never estimated.

Standard library only; the receiver passes in ``subprocess.Popen`` objects and
the tests pass in fakes.
"""

import threading
import time

STATS_KEYS = ("fps", "kbps", "width", "height", "decoder", "control", "recording",
              "frames", "dropped", "paused", "latency_ms", "target_kbps", "preset",
              "device", "facing", "mode")


class MirrorSession:
    def __init__(self, phone_id, name, proc, now=None):
        self.phone_id = phone_id
        self.name = name
        self.proc = proc
        self.started = now if now is not None else time.time()
        self.bytes = 0
        self.stats = {}
        self.stats_at = None

    def alive(self):
        return self.proc is not None and self.proc.poll() is None

    def snapshot(self, now=None):
        now = now if now is not None else time.time()
        elapsed = max(0.001, now - self.started)
        data = {
            "phone": self.phone_id,
            "name": self.name,
            "running": self.alive(),
            "started": self.started,
            "seconds": int(elapsed),
            "bytes": self.bytes,
            "avg_kbps": round(self.bytes * 8 / 1000 / elapsed),
        }
        if self.stats:
            data.update(self.stats)
            data["stats_age_s"] = round(now - (self.stats_at or now), 1)
        return data


class MirrorSessions:
    def __init__(self):
        self.lock = threading.Lock()
        self.sessions = {}          # phone id -> MirrorSession

    def start(self, phone_id, name, proc, now=None):
        """Register a new window; returns the session it replaces (if any)."""
        key = str(phone_id or "")
        session = MirrorSession(key, name, proc, now)
        with self.lock:
            previous = self.sessions.get(key)
            self.sessions[key] = session
        return session, previous

    def get(self, phone_id):
        with self.lock:
            return self.sessions.get(str(phone_id or ""))

    def finish(self, session):
        """Drop a session once its stream ended (only if it is still the current one)."""
        with self.lock:
            if self.sessions.get(session.phone_id) is session:
                self.sessions.pop(session.phone_id, None)

    def stop(self, phone_id):
        """Close one phone's window; returns True when there was one to close."""
        session = self.get(phone_id)
        if session is None or not session.alive():
            return False
        session.proc.terminate()
        return True

    @staticmethod
    def handle_line(session, event):
        """A JSON line from the window. Returns True when it was a stats line
        (kept here), False when it is input meant for the phone."""
        if not isinstance(event, dict) or event.get("e") != "stats":
            return False
        session.stats = {key: event[key] for key in STATS_KEYS if key in event}
        session.stats_at = time.time()
        return True

    def status(self, now=None):
        with self.lock:
            sessions = list(self.sessions.values())
        return {session.phone_id: session.snapshot(now) for session in sessions
                if session.alive()}
