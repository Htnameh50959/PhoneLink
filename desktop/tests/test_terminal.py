import os
import time

import terminal


def test_clean_strips_colours_and_cursor_codes():
    raw = "\x1b[01;32muser@pc\x1b[00m:\x1b[01;34m~\x1b[00m$ \x1b[?2004h\x1b]0;title\x07ls\r\nfile\r\n\x07"
    assert terminal.clean(raw) == "user@pc:~$ ls\nfile\n"


def test_clean_keeps_overwrites_and_backspace():
    assert terminal.clean("10%\r50%\rdone\r\n") == "10%\r50%\rdone\n"
    assert terminal.clean("ab\bc") == "ab\bc"


def _session(sent):
    """A session around a pipe instead of a shell: what's written to `w` is the 'output'."""
    r, w = os.pipe()
    session = terminal.Session("phone", lambda message, _phone: sent.append(message) or True,
                               lambda _m: None, spawn=lambda: (os.getpid(), r))
    session._reap = lambda kill_after=0.0: None  # nothing to wait for
    return session, w


def test_output_is_batched_and_a_split_crlf_is_joined():
    sent = []
    session, w = _session(sent)
    os.write(w, b"line one\r")
    os.write(w, b"\nline two\r\n")
    time.sleep(0.4)
    session.closed = True
    data = "".join(m["data"] for m in sent if m["type"] == "terminal_output")
    assert data == "line one\nline two\n"


def test_backlog_is_capped():
    sent = []
    session, _w = _session(sent)
    session.closed = True  # stop the background sender; feed by hand
    session.feed(b"x" * (terminal.MAX_BACKLOG + 5000))
    assert session.pending.startswith(terminal.TRIMMED)
    assert len(session.pending) == terminal.MAX_BACKLOG + len(terminal.TRIMMED)
    assert len(session.scrollback) == terminal.SCROLLBACK


def test_turned_off_on_the_computer():
    sent = []
    terms = terminal.Terminals(lambda _m: None, lambda message, _phone: sent.append(message) or True,
                               policy=lambda: {"terminal": False})
    terms.handle({"action": "open"}, "phone")
    assert sent and sent[0]["type"] == "terminal_closed"
    assert "turned off" in sent[0]["reason"]
    assert not terms.sessions


def test_input_without_a_session_says_so():
    sent = []
    terms = terminal.Terminals(lambda _m: None, lambda message, _phone: sent.append(message) or True,
                               policy=lambda: {})
    terms.handle({"action": "input", "data": "ls\n"}, "phone")
    assert sent[0]["type"] == "terminal_closed"


def test_real_shell_keeps_its_directory_and_stops_on_ctrl_c():
    sent = []
    terms = terminal.Terminals(lambda _m: None, lambda message, _phone: sent.append(message) or True,
                               policy=lambda: {})
    terms.handle({"action": "open", "cols": 80, "rows": 24}, "phone")
    try:
        terms.handle({"action": "input", "data": "cd /; echo ready-$((1+1))\n"}, "phone")
        # Ctrl+C throws away what a shell that is still starting hasn't read yet
        deadline = time.time() + 20
        while time.time() < deadline and "ready-2" not in "".join(m.get("data", "") for m in sent):
            time.sleep(0.05)
        terms.handle({"action": "input", "data": "sleep 20\n"}, "phone")
        time.sleep(1)
        terms.handle({"action": "input", "data": "\x03"}, "phone")
        terms.handle({"action": "input", "data": "echo at-$(pwd)-ok\n"}, "phone")
        deadline = time.time() + 8
        text = ""
        while time.time() < deadline and "at-/-ok\n" not in text:
            time.sleep(0.1)
            text = "".join(m.get("data", "") for m in sent if m["type"] == "terminal_output")
        assert "at-/-ok\n" in text
        assert "\x1b" not in text
    finally:
        terms.close_all()
