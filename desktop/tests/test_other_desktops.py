"""PhoneLink on a desktop that isn't GNOME; GleamOS (Cutefish) first of all."""
import os
import re
import sys
import time

import pytest

gi = pytest.importorskip("gi")
from gi.repository import GLib  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import desktop_session  # noqa: E402
import fastlink  # noqa: E402
import plain_session  # noqa: E402
import remote as remote_module  # noqa: E402
import screen_lock  # noqa: E402

DESKTOP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def on(monkeypatch, desktop, tools, display=":0", wayland="cutefish-0"):
    for key, value in (("XDG_CURRENT_DESKTOP", desktop), ("DISPLAY", display), ("WAYLAND_DISPLAY", wayland)):
        monkeypatch.setenv(key, value) if value else monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(desktop_session.shutil, "which", lambda tool: f"/usr/bin/{tool}" if tool in tools else None)


def test_which_clipboard_tool(monkeypatch):
    every = ("wl-copy", "wl-paste", "xclip")
    on(monkeypatch, "Cutefish", every)          # wl-paste opens a window there, which closes menus
    assert desktop_session.x11_clipboard() and not desktop_session.wayland_clipboard()
    on(monkeypatch, "ubuntu:GNOME", every, wayland="wayland-0")
    assert desktop_session.x11_clipboard() and not desktop_session.wayland_clipboard()
    on(monkeypatch, "ubuntu:GNOME", every[:2], wayland="wayland-0")
    assert desktop_session.wayland_clipboard()
    on(monkeypatch, "Cutefish", ("xclip",))
    assert desktop_session.x11_clipboard()
    on(monkeypatch, "", ())
    assert not desktop_session.x11_clipboard() and not desktop_session.wayland_clipboard()


class Owner:
    def __init__(self, there):
        self.there, self.asked = there, 0

    def call_sync(self, *_args):
        self.asked += 1
        return GLib.Variant("(b)", (self.there,))


def make(there):
    r = remote_module.Remote.__new__(remote_module.Remote)
    r.bus, r._control, r.told_at, r.screen_off, r.input_error_at = Owner(there), (0.0, True), 0.0, False, 0.0
    r._portal = (0.0, False)
    r.logged, r.told = [], []
    r.log = r.logged.append
    r.policy = lambda: remote_module.remote_policy({})
    r.work = type("W", (), {"submit": staticmethod(lambda f, *a, **k: f(*a, **k))})()
    r._tell = lambda phone, **message: r.told.append((phone, message))
    r._session = lambda: pytest.fail("a control session was tried")
    return r


def ask_screen(r):
    refused = []
    r.tokens = {"t": time.time() + 60}
    r.tokens_changed = remote_module.threading.Condition()
    r._refuse = lambda _h, code, text: refused.append((code, text))
    r.serve_screen(None, {"token": "t"}, "192.0.2.1")
    return refused


def test_control_without_any_way_is_said_once_not_per_movement(monkeypatch):
    on(monkeypatch, "Cutefish", ())
    monkeypatch.setattr(plain_session, "can_input", lambda: False)
    monkeypatch.setattr(plain_session, "can_screen", lambda _bus: False)
    r = make(False)
    for _ in range(20):
        r.on_input({"type": "input", "e": "move", "dx": 1, "dy": 1}, "phone1")
    assert len(r.told) == 1 and r.bus.asked == 1
    phone, message = r.told[0]
    assert phone == "phone1" and "GleamOS" in message["error"] and "setup.sh control" in message["error"]
    assert ask_screen(r) == [(503, r.no_screen())]
    with pytest.raises(RuntimeError, match="GNOME"):
        r.start_extension()


class Pipe:
    """A virtual device that remembers what was written."""

    def __init__(self, name, log):
        self.name, self.log = name, log

    def write(self, kind, code, value):
        self.log.append((self.name, kind, code, value))

    def syn(self):
        pass

    def close(self):
        self.log.append((self.name, "closed"))


class FakeDevices:
    def __init__(self):
        self.e = pytest.importorskip("evdev").ecodes
        self.log = []
        self.mouse, self.tablet, self.keyboard = (Pipe(n, self.log) for n in ("mouse", "tablet", "keyboard"))

    def close(self):
        for d in (self.mouse, self.tablet, self.keyboard):
            d.close()

    def take(self):
        got, self.log[:] = list(self.log), []
        return got


@pytest.fixture
def plain(monkeypatch):
    monkeypatch.setattr(plain_session.screen_lock, "is_locked", lambda: False)
    table = plain_session.key_table("us")
    assert table, "libxkbcommon isn't here"
    session = plain_session.PlainSession(None, lambda _t: None, devices=FakeDevices(), table=table)
    r = make(False)
    r._session, r.can_control = lambda: session, lambda: True
    r.set_clipboard = lambda text: r.told.append(("clipboard", text))
    return r, session


def keys(session):
    session.settle()
    return [(code, value) for _n, _k, code, value in session.devices.take()]


def test_touchpad_becomes_a_mouse(plain):
    r, s = plain
    e = s.devices.e
    for _ in range(4):
        r.on_input({"e": "move", "dx": 0.5, "dy": -1.25})
    s.settle()
    moved = s.devices.take()
    assert sum(v for *_x, c, v in moved if c == e.REL_X) == 2
    assert sum(v for *_x, c, v in moved if c == e.REL_Y) == -5     # no part of a pixel is lost
    r.on_input({"e": "button", "b": "right", "a": "click"})
    assert keys(s) == [(e.BTN_RIGHT, 1), (e.BTN_RIGHT, 0)]
    r.on_input({"e": "scroll", "dx": 0, "dy": 30})                 # fingers' way: down
    assert keys(s) == [(e.REL_WHEEL_HI_RES, -240), (e.REL_WHEEL, -2)]
    for _ in range(10):
        r.on_input({"e": "scroll", "dx": 0, "dy": -1.5})
    turned = keys(s)
    assert sum(v for c, v in turned if c == e.REL_WHEEL_HI_RES) == 120
    assert [v for c, v in turned if c == e.REL_WHEEL] == [1]
    s.size = (1280, 800)
    r.on_input({"e": "abs", "x": 1.0, "y": 0.5})
    s.settle()
    assert [(n, c, v) for n, _k, c, v in s.devices.take()] == [
        ("tablet", e.ABS_X, 65535), ("tablet", e.ABS_Y, 32768)]


def test_keyboard_types_what_the_phone_sends(plain):
    r, s = plain
    e = s.devices.e
    r.on_input({"e": "text", "text": "aB\n"})
    assert keys(s) == [(e.KEY_A, 1), (e.KEY_A, 0), (e.KEY_LEFTSHIFT, 1), (e.KEY_B, 1), (e.KEY_B, 0),
                       (e.KEY_LEFTSHIFT, 0), (e.KEY_ENTER, 1), (e.KEY_ENTER, 0)]
    r.on_input({"e": "key", "key": "c", "mods": ["Control"]})
    assert keys(s) == [(e.KEY_LEFTCTRL, 1), (e.KEY_C, 1), (e.KEY_C, 0), (e.KEY_LEFTCTRL, 0)]
    r.on_input({"e": "zoom", "steps": 1})
    assert keys(s) == [(e.KEY_LEFTCTRL, 1), (e.REL_WHEEL_HI_RES, 120), (e.REL_WHEEL, 1), (e.KEY_LEFTCTRL, 0)]
    r.on_input({"e": "text", "text": "é"})          # not on this layout: pasted
    assert r.told == [("clipboard", "é")]
    assert keys(s) == [(e.KEY_LEFTCTRL, 1), (e.KEY_V, 1), (e.KEY_V, 0), (e.KEY_LEFTCTRL, 0)]


def test_other_keyboard_layouts():
    e = pytest.importorskip("evdev").ecodes
    german, greek = plain_session.key_table("de"), plain_session.key_table("gr")
    assert german[ord("z")][0] == e.KEY_Y and german[ord("@")] == (e.KEY_Q, False, True)
    assert ord("a") not in greek
    s = plain_session.PlainSession(None, lambda _t: None, devices=FakeDevices(), table=greek)
    s.latin = plain_session.key_table("us")
    assert not s.can_type("abc") and s.can_type("12\n")
    s.held.add(plain_session.CONTROL)
    assert s._find(ord("v"))[0] == e.KEY_V


def test_nothing_is_typed_on_the_lock_screen(plain, monkeypatch):
    r, s = plain
    monkeypatch.setattr(plain_session.screen_lock, "is_locked", lambda: True)
    end = plain_session.time.monotonic() + 5
    while not s.locked[1] and plain_session.time.monotonic() < end:     # asked once a second
        plain_session.time.sleep(0.02)
    r.on_input({"e": "text", "text": "secret"})
    r.on_input({"e": "button", "b": "left"})
    s.settle()
    assert s.devices.take() == []


def test_a_slow_lock_answer_does_not_hold_the_pointer(plain, monkeypatch):
    r, s = plain
    s.lock_known.wait(5)
    monkeypatch.setattr(plain_session.screen_lock, "is_locked", lambda: plain_session.time.sleep(3))
    plain_session.time.sleep(1.2)       # now the question is under way
    began = plain_session.time.monotonic()
    r.on_input({"e": "move", "dx": 5, "dy": 0})
    s.settle()
    assert plain_session.time.monotonic() - began < 0.5 and s.devices.take()


def test_the_devices_go_away_with_the_session(plain):
    r, s = plain
    s.stop()
    s.stop()
    r.on_input({"e": "move", "dx": 9, "dy": 9})
    assert s.devices.take() == [("mouse", "closed"), ("tablet", "closed"), ("keyboard", "closed")]


class FakeCast:
    made = []

    def __init__(self, _log):
        self.answered, self.error, self.over = remote_module.threading.Event(), None, False
        self.ask_again_at, self.node, self.size = 0.0, 7, (1366, 768)
        FakeCast.made.append(self)


def test_a_declined_question_is_not_asked_at_every_retry(plain, monkeypatch):
    r, s = plain
    monkeypatch.setattr(plain_session, "Cast", FakeCast)
    monkeypatch.setattr(remote_module.screen_lock, "is_locked", lambda: False)
    monkeypatch.setattr(remote_module, "Gst", object())
    r.can_screen = lambda: True
    FakeCast.made.clear()
    assert s.watch(0.01) is False and s.watch(0.01) is False
    assert len(FakeCast.made) == 1                       # one question, however often the phone comes
    cast = FakeCast.made[0]
    cast.error, cast.ask_again_at = "declined", time.monotonic() + 45
    cast.answered.set()
    assert ask_screen(r) == [(503, "declined")] and len(FakeCast.made) == 1
    cast.ask_again_at = 0.0
    s.watch(0.01)
    assert len(FakeCast.made) == 2
    FakeCast.made[1].answered.set()
    assert s.watch(0.01) is True and (s.node, s.size) == (7, (1366, 768)) and s.watching()
    FakeCast.made[1].over = True
    assert not s.watching()


def test_the_screen_permission_is_kept_private(monkeypatch, tmp_path):
    path = tmp_path / "deep" / "screen-permission"
    monkeypatch.setattr(plain_session, "TOKEN_PATH", str(path))
    assert plain_session.read_token() == ""
    plain_session.save_token("abc")
    assert plain_session.read_token() == "abc" and path.stat().st_mode & 0o777 == 0o600
    plain_session.save_token("")
    assert plain_session.read_token() == ""
    plain_session.save_token("")


def test_volume_without_pactl(monkeypatch):
    on(monkeypatch, "Cutefish", ("wpctl",))
    r, ran = make(False), []
    r._wpctl = lambda *args: ran.append(args) or type("R", (), {"stdout": "Volume: 0.45 [MUTED]\n"})()
    assert r._get_volume() == (0.45, True)
    ran.clear()
    r._volume("up", None)
    r._volume("set", 7)
    r._volume("mute", None)
    assert [a for a in ran if a[0] != "get-volume"] == [
        ("set-volume", remote_module.SINK, "0.50"), ("set-mute", remote_module.SINK, "0"),
        ("set-volume", remote_module.SINK, "1.00"), ("set-mute", remote_module.SINK, "0"),
        ("set-mute", remote_module.SINK, "toggle")]
    on(monkeypatch, "Cutefish", ())
    assert r._get_volume() == (None, False)


def test_lock_uses_the_desktops_own_action(monkeypatch):
    done = []

    class Bus:
        def call_sync(self, name, _path, _iface, method, args, *_more):
            if name == "org.gnome.ScreenSaver":
                raise GLib.Error("no such service")
            done.append((name, method, args.unpack()))
    monkeypatch.setattr(screen_lock, "_session_bus", Bus)
    monkeypatch.setattr(screen_lock, "_session_call", lambda method: done.append(method))
    on(monkeypatch, "Cutefish", ())
    screen_lock.lock()
    on(monkeypatch, "KDE", (), wayland="wayland-0")
    screen_lock.lock()
    assert done == [("org.cutefish.Shortcuts1", "performAction", ("lock-screen",)), "Lock"]


TEXT = "text/plain\nUTF8_STRING\n"
SECRET = (TEXT + "x-kde-passwordManagerHint\n", "hunter2")


class Result:
    def __init__(self, out="", said="", code=0):
        self.stdout, self.stderr, self.returncode = out.encode(), said.encode(), code


@pytest.fixture
def clipboard(monkeypatch):
    """A bridge with a pretend clipboard: ``clip["now"]`` is (types, text), or None when it hangs."""
    link = fastlink.Bridge.__new__(fastlink.Bridge)
    link.clip, link.sent, link.asked, link.logged = {"now": ("", "")}, [], [], []
    link.settings = {"clipboard_auto_sync": True}
    link.phone_devices, link.lock = {"p": {"id": "p"}}, fastlink.threading.RLock()
    link.clipboard_from_pc, link.log = link.sent.append, link.logged.append
    monkeypatch.setattr(fastlink, "load_settings", lambda: link.settings)
    monkeypatch.setattr(desktop_session, "x11_clipboard", lambda: False)
    monkeypatch.setattr(fastlink.screen_lock, "in_use", lambda: True)

    def run(command, **_more):
        link.asked.append(command)
        if link.clip["now"] is None:
            raise fastlink.subprocess.TimeoutExpired(command, 4)
        kinds, text = link.clip["now"]
        if not kinds:
            return Result(said="Nothing is copied\n", code=1)
        if "--list-types" in command or "TARGETS" in command:
            return Result(kinds)
        return Result(text) if "text" in kinds else Result(said="not available as requested type", code=1)
    monkeypatch.setattr(fastlink.subprocess, "run", run)
    return link


def test_copies_are_reported_without_the_gnome_extension(clipboard):
    link = clipboard

    def copies(before, *changes):
        def lines():
            for link.clip["now"] in changes:
                yield "\n"
        link.sent.clear()
        link._report_copies(type("P", (), {"stdout": lines()})(), before)
        return list(link.sent)
    assert copies("old", (TEXT, "old"), (TEXT, "first"), (TEXT, "first"), (TEXT, "second")) == ["first", "second"]
    assert copies("", ("", ""), (TEXT, "first")) == ["first"]        # nothing was copied before
    assert copies("", (TEXT, "first")) == ["first"]                  # no line for what was there
    assert copies("", SECRET, ("image/png\n", ""), (TEXT, "x")) == ["x"]
    assert copies("old", SECRET, (TEXT, "old")) == []                # a password manager puts the old text back
    link.settings["clipboard_auto_sync"] = False
    assert copies("", (TEXT, "first")) == []


class Enough(Exception):
    """Ends the endless loop under test."""


def look(link, monkeypatch, steps, problem="Watch mode requires a compositor that supports the wlroots data-control protocol"):
    """Run the watcher where --watch ends at once; each step happens before one look."""
    started, naps = [], []

    class Watch:
        stdout = ()

        def __init__(self, command, **_more):
            started.append(command)

        def kill(self):
            pass

        def communicate(self):
            return "", problem
    steps = iter(steps)

    def sleep(seconds):
        naps.append(seconds)
        try:
            step = next(steps)
        except StopIteration:
            raise Enough from None
        step() if callable(step) else link.clip.update(now=step)
    monkeypatch.setattr(fastlink.subprocess, "Popen", Watch)
    monkeypatch.setattr(fastlink.time, "sleep", sleep)
    monkeypatch.setattr(fastlink.shutil, "which", lambda tool: "/usr/bin/" + tool)
    with pytest.raises(Enough):
        link._watch_text_clipboard()
    return started, naps


def test_looks_every_two_seconds_where_copies_cannot_be_watched(clipboard, monkeypatch):
    on(monkeypatch, "Cutefish", ("wl-copy", "wl-paste", "xclip"))
    monkeypatch.setattr(desktop_session, "x11_clipboard", lambda: True)
    link = clipboard
    link.clip["now"] = (TEXT, "there before")
    started, naps = look(link, monkeypatch, [
        (TEXT, "there before"), (TEXT, "first"), (TEXT, "first"), None, (TEXT, "first"), SECRET,
        ("image/png\n", ""), ("", ""), (TEXT, "second"), (TEXT, "first")])
    assert link.sent == ["first", "second", "first"]
    assert len(started) == 1 and set(naps) == {2} and len(link.logged) == 1     # no restarts, no endless log


def test_does_not_look_without_a_phone_or_a_person(clipboard, monkeypatch):
    on(monkeypatch, "Cutefish", ("wl-copy", "wl-paste", "xclip"))
    monkeypatch.setattr(desktop_session, "x11_clipboard", lambda: True)
    link, here, asked = clipboard, {"in_use": True}, []
    monkeypatch.setattr(fastlink.screen_lock, "in_use", lambda: here["in_use"])

    def then(text, **change):
        def step():
            asked.append(len(link.asked))
            link.clip["now"] = (TEXT, text)
            if "phone" in change:
                link.phone_devices = {"p": {"id": "p"}} if change["phone"] else {}
            if "in_use" in change:
                here["in_use"] = change["in_use"]
            if "sync" in change:
                link.settings["clipboard_auto_sync"] = change["sync"]
        return step
    for off, back in (({"phone": False}, {"phone": True}), ({"in_use": False}, {"in_use": True}),
                      ({"sync": False}, {"sync": True})):
        link.sent.clear()
        asked.clear()
        look(link, monkeypatch, [then("a"), then("b"), then("away", **off), then("away 2"),
                                 then("away 2", **back), then("c")])
        assert link.sent == ["b", "c"], off      # what was copied meanwhile stays here
        assert asked[2] == asked[3] == asked[4], off     # not even looked


def test_text_from_the_phone_is_not_sent_back(clipboard, monkeypatch):
    on(monkeypatch, "Cutefish", ("wl-copy", "wl-paste", "xclip"))
    monkeypatch.setattr(desktop_session, "x11_clipboard", lambda: True)
    link, wire = clipboard, []
    del link.clipboard_from_pc                   # the real one
    link._bt_send = lambda message, phone: wire.append(message["text"]) or True
    link.remote_clip = ("", 0.0)
    monkeypatch.setattr(fastlink.hub, "record_clipboard", lambda *_a, **_k: None)

    def from_phone():
        link.remote_clip = ("from the phone", time.time())
        link.clip["now"] = (TEXT, "from the phone")
    look(link, monkeypatch, [("", ""), from_phone, (TEXT, "mine"), (TEXT, "Tr0ub4dor&3xyz")])
    assert wire == ["mine"]


def test_a_password_copied_between_the_questions_is_skipped(clipboard, monkeypatch):
    answers = iter([Result(TEXT), Result("hunter2"), Result(SECRET[0])])
    monkeypatch.setattr(fastlink.subprocess, "run", lambda *_a, **_k: next(answers))
    assert clipboard._copied_text() == ("", True)


def test_never_looks_again_and_again_with_wl_paste(clipboard, monkeypatch):
    """Each wl-paste opens a window on Cutefish and closed the menu that was open."""
    on(monkeypatch, "Cutefish", ("wl-copy", "wl-paste"))
    link = clipboard

    class Refused:
        stdout = ()

        def __init__(self, *_a, **_k):
            pass

        def kill(self):
            pass

        def communicate(self):
            return "", "Watch mode requires a compositor that supports the data-control protocol"
    monkeypatch.setattr(fastlink.subprocess, "Popen", Refused)
    monkeypatch.setattr(fastlink.time, "sleep", lambda _s: pytest.fail("looks again"))
    link._watch_text_clipboard()
    assert "xclip" in link.logged[0]
    link._watch_image_clipboard()               # returns: --watch ends at once in the pretend run


def test_quiet_clipboard(monkeypatch):
    every, ran = ("wl-copy", "wl-paste", "xclip"), []

    def run(command, **_more):
        ran.append(command)
        if watches:
            raise desktop_session.subprocess.TimeoutExpired(command, 1)
    monkeypatch.setattr(desktop_session.subprocess, "run", run)
    watches = False
    on(monkeypatch, "Cutefish", every)
    assert desktop_session.quiet_clipboard() and not ran
    on(monkeypatch, "Cutefish", every[:2])
    assert not desktop_session.quiet_clipboard()
    watches = True
    on(monkeypatch, "sway", every[:2], wayland="wayland-1")
    assert desktop_session.quiet_clipboard()
    on(monkeypatch, "", ())
    assert not desktop_session.quiet_clipboard()


def test_gnome_never_runs_wl_paste_for_this(clipboard, monkeypatch):
    on(monkeypatch, "ubuntu:GNOME", ("wl-copy", "wl-paste", "xclip"), wayland="wayland-0")
    monkeypatch.setattr(fastlink.subprocess, "Popen", lambda *_a, **_k: pytest.fail("started a watcher"))
    clipboard._watch_text_clipboard()
    assert clipboard.asked == []


def test_in_use(monkeypatch):
    state = {"Active": True, "locked": False}

    class Bus:
        def call_sync(self, *_args):
            if state["Active"] is None:
                raise GLib.Error("no logind")
            return GLib.Variant("(v)", (GLib.Variant("b", state["Active"]),))
    monkeypatch.setattr(screen_lock, "_system", Bus)
    monkeypatch.setattr(screen_lock, "_session_path", lambda: "/s")
    monkeypatch.setattr(screen_lock, "is_locked", lambda: state["locked"])
    for active, locked, expected in ((True, False, True), (True, True, False), (False, False, False),
                                     (True, None, True), (None, None, True), (None, True, False)):
        state.update(Active=active, locked=locked)
        assert screen_lock.in_use() is expected, (active, locked)


def test_a_picture_is_copied_although_wl_copy_stays(monkeypatch, tmp_path):
    """wl-copy leaves a child behind that holds its output open; waiting for it would time out."""
    tool = tmp_path / "wl-copy"
    tool.write_text("#!/bin/sh\ncat >/dev/null\nsleep 6 &\n")
    tool.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    monkeypatch.setattr(fastlink, "_clipboard_image_supported", lambda: True)
    monkeypatch.setattr(desktop_session, "x11_clipboard", lambda: False)
    started = time.time()
    fastlink.Bridge.__new__(fastlink.Bridge).set_image_clipboard(b"png", "image/png")
    assert time.time() - started < 3


def test_only_icons_that_every_theme_has():
    """Adwaita dropped these; where nothing else provides them a broken picture is shown."""
    gone = re.compile(r"emblem-(photos|ok|synchronizing)-symbolic")
    for folder, _dirs, files in os.walk(DESKTOP):
        if "tests" in folder:
            continue
        for name in files:
            if name.endswith((".py", ".js")):
                with open(os.path.join(folder, name), encoding="utf-8") as f:
                    assert not gone.search(f.read()), name


def test_windows_leave_room_for_a_bar_and_a_dock(monkeypatch):
    theme = pytest.importorskip("theme")

    def screens(*sizes):
        monitors = [type("M", (), {"get_geometry": lambda _s, w=w, h=h: type("G", (), {"width": w, "height": h})})()
                    for w, h in sizes]
        display = type("D", (), {"get_monitors": lambda _s: monitors})()
        monkeypatch.setattr(theme.Gdk.Display, "get_default", staticmethod(lambda: display))
    screens((1280, 800))
    assert theme.fit_screen(1440, 900) == (1240, 630)
    screens((1920, 1080))
    assert theme.fit_screen(1440, 900) == (1440, 900)
    screens((3840, 2160), (1366, 768))
    assert theme.fit_screen(1440, 900) == (1326, 598)
    monkeypatch.setattr(theme.Gdk.Display, "get_default", staticmethod(lambda: None))
    assert theme.fit_screen(1440, 900) == (1440, 900)


@pytest.mark.parametrize("shape", ["", ",pixel-aspect-ratio=1080/1", ",pixel-aspect-ratio=1/1080"])
def test_the_picture_keeps_its_height_whatever_the_pixels_are_said_to_be(shape):
    Gst = remote_module.Gst
    if Gst is None:
        pytest.skip("no GStreamer")
    Gst.init(None)
    pipe = Gst.parse_launch(
        f"videotestsrc num-buffers=1 ! video/x-raw,format=BGRx,width=1920,height=1080{shape} "
        f"! videoconvert ! {remote_module.SQUARE_PIXELS} ! videoscale "
        "! video/x-raw,width=1280,pixel-aspect-ratio=1/1 ! appsink name=out sync=false")
    pipe.set_state(Gst.State.PLAYING)
    try:
        sample = pipe.get_by_name("out").emit("try-pull-sample", 5 * Gst.SECOND)
        assert sample is not None
        picture = sample.get_caps().get_structure(0)
        assert (picture.get_value("width"), picture.get_value("height")) == (1280, 720)
    finally:
        pipe.set_state(Gst.State.NULL)


def test_the_window_starts_small_and_keeps_a_chosen_size(monkeypatch):
    app = pytest.importorskip("phone_notify_app")
    monkeypatch.setattr(app.theme, "fit_screen", lambda width, height: (width, height))
    got = []
    window = type("W", (), {"database": None, "set_default_size": lambda _s, *size: got.append(size)})()
    for saved in ("", "1440x900", "broken", "1300x800", "900x400"):
        monkeypatch.setattr(app, "preference", lambda _db, _key, default, saved=saved: saved or default)
        app.Window._restore_geometry(window)
    assert got == [(1100, 700)] * 3 + [(1300, 800), (1100, 560)]


def test_the_new_sessions_screen_key_is_taken(monkeypatch, tmp_path):
    new, asked = tmp_path / "new", []
    new.touch()

    def run(command, **_more):
        asked.append(command)
        return type("R", (), {"stdout": f"DISPLAY=:2\nXAUTHORITY={new}\nPATH=/nowhere\n"})()
    monkeypatch.setattr(desktop_session.subprocess, "run", run)
    monkeypatch.setattr(desktop_session, "_renewed", -60.0)
    on(monkeypatch, "Cutefish", ("xclip",), display=":1")
    path = os.environ["PATH"]
    monkeypatch.setenv("XAUTHORITY", str(tmp_path / "gone"))
    assert desktop_session.x11_clipboard()
    assert (os.environ["DISPLAY"], os.environ["XAUTHORITY"], os.environ["PATH"]) == (":2", str(new), path)
    desktop_session.renew_display()
    assert len(asked) == 1          # a key that works is left alone
