"""One mirror session per phone: replacement, stats capture, stop, status."""

import mirror_sessions as ms


class FakeProc:
    def __init__(self):
        self.code = None
        self.terminated = False

    def poll(self):
        return self.code

    def terminate(self):
        self.terminated = True
        self.code = -15


def test_sessions_are_per_phone():
    sessions = ms.MirrorSessions()
    a, previous = sessions.start("phone-a", "A", FakeProc(), now=0)
    assert previous is None
    b, previous = sessions.start("phone-b", "B", FakeProc(), now=0)
    assert previous is None
    assert set(sessions.status(now=10)) == {"phone-a", "phone-b"}


def test_new_share_from_same_phone_returns_the_old_session():
    sessions = ms.MirrorSessions()
    first, _ = sessions.start("phone-a", "A", FakeProc())
    second, previous = sessions.start("phone-a", "A", FakeProc())
    assert previous is first
    assert sessions.get("phone-a") is second
    sessions.finish(first)          # the old stream ending must not drop the new one
    assert sessions.get("phone-a") is second
    sessions.finish(second)
    assert sessions.get("phone-a") is None


def test_stats_lines_are_kept_and_input_passes_through():
    sessions = ms.MirrorSessions()
    session, _ = sessions.start("p", "P", FakeProc(), now=0)
    assert ms.MirrorSessions.handle_line(session, {"e": "stroke", "pts": []}) is False
    assert ms.MirrorSessions.handle_line(session, "not a dict") is False
    assert ms.MirrorSessions.handle_line(
        session, {"e": "stats", "fps": 29.5, "kbps": 4200, "width": 1080, "height": 2400,
                  "decoder": "vah264dec", "unexpected": "dropped"}) is True
    session.bytes = 1_000_000
    snap = sessions.status(now=8)["p"]
    assert snap["fps"] == 29.5 and snap["width"] == 1080 and snap["decoder"] == "vah264dec"
    assert "unexpected" not in snap
    assert snap["avg_kbps"] == 1000
    assert snap["seconds"] == 8


def test_stop_terminates_only_a_live_window():
    sessions = ms.MirrorSessions()
    proc = FakeProc()
    sessions.start("p", "P", proc)
    assert sessions.stop("p") is True
    assert proc.terminated
    assert sessions.stop("p") is False          # already gone
    assert sessions.stop("missing") is False
    assert sessions.status() == {}              # dead windows are not reported
