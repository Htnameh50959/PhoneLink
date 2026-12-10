"""
A shell on this computer for the phone's Terminal tab (Remote PC).

Bluetooth only, like the rest of remote control:

  phone -> computer  {"type": "terminal", "action": "open", "cols": 60, "rows": 30}
                     {"type": "terminal", "action": "input", "data": "ls\\n"}
                     {"type": "terminal", "action": "resize", "cols": 60, "rows": 30}
                     {"type": "terminal", "action": "close"}
  computer -> phone  {"type": "terminal_output", "data": "...", "replay": false}
                     {"type": "terminal_closed", "reason": "..."}

The shell is the user's own shell, started interactive in a pseudo-terminal in
$HOME, so `cd`, prompts (sudo's password too) and Ctrl-C (input "\\x03") behave
as they do in a terminal window. Colours and cursor codes are stripped because
the phone shows plain text. Output is batched (FLUSH_S) and capped
(MAX_BACKLOG), so a flood like `cat bigfile` can't hold up the touchpad and keys
that share the link.

A session outlives a dropped Bluetooth link: when the phone opens the tab
again, it gets the recent output back ("replay") and carries on. A session
closes after IDLE_CLOSE_S without input, or when the phone closes it.
"""

import codecs
import fcntl
import os
import pty
import pwd
import re
import select
import signal
import struct
import subprocess
import termios
import threading
import time

FLUSH_S = 0.05            # gather output this long before sending it
CHUNK = 3000              # characters per Bluetooth message
MAX_BACKLOG = 64_000      # unsent output kept; older output is dropped
SCROLLBACK = 12_000       # recent output kept for a phone that reconnects
MAX_INPUT = 8192          # characters accepted in one input message
IDLE_CLOSE_S = 30 * 60
TRIMMED = "\n[… output trimmed …]\n"

# CSI / OSC / charset / keypad escape sequences.
ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]"
                  r"|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"
                  r"|\x1b[()*+][0-9A-Za-z]"
                  r"|\x1b[=>78DEHMNOZc]")
# Control characters the phone can't show (keeps \b, \t, \n, \r).
CONTROL = re.compile(r"[\x00-\x07\x0b\x0c\x0e-\x1a\x1c-\x1f\x7f]")


def clean(text):
    """Plain text for the phone: no escape codes, \\r\\n as \\n."""
    text = ANSI.sub("", text)
    text = text.replace("\x1b", "")
    text = CONTROL.sub("", text)
    return text.replace("\r\n", "\n")


def terminal_allowed(policy):
    return bool((policy or {}).get("terminal", True))


def _shell():
    shell = os.environ.get("SHELL")
    if not shell:
        try:
            shell = pwd.getpwuid(os.getuid()).pw_shell
        except KeyError:
            shell = None
    return shell if shell and os.path.exists(shell) else "/bin/sh"


def _clamp(value, low, high, default):
    try:
        return min(max(int(value), low), high)
    except (TypeError, ValueError):
        return default


class Session:
    """One shell in a pseudo-terminal, for one phone."""

    def __init__(self, phone, send, log, cols=80, rows=24, spawn=None):
        self.phone = phone
        self.send = send
        self.log = log
        self.lock = threading.Lock()
        self.pending = ""        # cleaned output not yet sent
        self.held_cr = False     # a \r at the end of a read: maybe half of \r\n
        self.scrollback = ""
        self.closed = False
        self.last_input = time.time()
        self.decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        self.pid, self.fd = (spawn or self._spawn)()
        self.resize(cols, rows)
        threading.Thread(target=self._read, name="terminal-read", daemon=True).start()
        threading.Thread(target=self._flush_loop, name="terminal-send", daemon=True).start()

    @staticmethod
    def _spawn():
        """Start the shell on a new pseudo-terminal: (pid, master fd).

        subprocess forks and execs in C, which is safe in this multi-threaded
        receiver (pty.fork would run Python in the child); `setsid -c` makes the
        terminal the shell's controlling terminal so Ctrl-C reaches what it runs."""
        home = os.path.expanduser("~")
        env = dict(os.environ)
        env.update({"TERM": "dumb", "PAGER": "cat", "GIT_PAGER": "cat", "MANPAGER": "cat",
                    "SYSTEMD_PAGER": "", "SYSTEMD_COLORS": "0", "NO_COLOR": "1",
                    "PHONELINK_TERMINAL": "1", "HOME": home})
        shell = _shell()
        # The phone sends whole lines, so bash's line editor only gets in the way
        # (it redraws long lines with "<" and carriage returns).
        args = [shell, "--noediting", "-i"] if os.path.basename(shell) == "bash" else [shell, "-i"]
        master, slave = pty.openpty()
        try:
            proc = subprocess.Popen(["setsid", "-c", *args], stdin=slave, stdout=slave, stderr=slave,
                                    cwd=home, env=env, close_fds=True)
        finally:
            os.close(slave)
        return proc.pid, master

    # ------------------------------------------------------------ input --
    def write(self, data):
        if self.closed:
            return
        data = str(data or "")[:MAX_INPUT]
        self.last_input = time.time()
        payload = data.encode("utf-8", "replace")
        while payload:
            written = os.write(self.fd, payload)
            payload = payload[written:]

    def resize(self, cols, rows):
        cols = _clamp(cols, 20, 400, 80)
        rows = _clamp(rows, 5, 200, 24)
        try:
            fcntl.ioctl(self.fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
        except OSError:
            pass

    # ----------------------------------------------------------- output --
    def feed(self, raw):
        """Output from the shell (bytes): cleaned and queued for the phone."""
        text = self.decoder.decode(raw)
        if self.held_cr:
            text = "\r" + text
            self.held_cr = False
        if text.endswith("\r"):
            text, self.held_cr = text[:-1], True
        text = clean(text)
        if not text:
            return
        with self.lock:
            self.pending += text
            if len(self.pending) > MAX_BACKLOG:
                self.pending = TRIMMED + self.pending[-MAX_BACKLOG:]
            self.scrollback = (self.scrollback + text)[-SCROLLBACK:]

    def _read(self):
        while not self.closed:
            try:
                ready, _, _ = select.select([self.fd], [], [], 1.0)
                if not ready:
                    continue
                raw = os.read(self.fd, 4096)
            except OSError:
                raw = b""
            if not raw:  # the shell exited
                self._ended("The shell on the computer exited")
                return
            self.feed(raw)

    def _flush_loop(self):
        while not self.closed:
            time.sleep(FLUSH_S)
            self.flush()
        self.flush()

    def flush(self):
        with self.lock:
            text, self.pending = self.pending[:CHUNK], self.pending[CHUNK:]
        if text:
            # Not connected: it's still in the scrollback for the next "open".
            self.send({"type": "terminal_output", "data": text}, self.phone)

    def replay(self):
        with self.lock:
            self.pending = ""
            text = self.scrollback
        self.send({"type": "terminal_output", "data": text, "replay": True}, self.phone)

    # ------------------------------------------------------------ close --
    def _ended(self, reason):
        if self.closed:
            return
        self.flush()
        self.closed = True
        self._reap()
        self.send({"type": "terminal_closed", "reason": reason}, self.phone)

    def close(self, reason="Closed"):
        if self.closed:
            return
        self.closed = True
        try:
            os.killpg(os.getpgid(self.pid), signal.SIGHUP)
        except OSError:
            pass
        self._reap(kill_after=1.0)
        self.send({"type": "terminal_closed", "reason": reason}, self.phone)

    def _reap(self, kill_after=0.0):
        deadline = time.time() + kill_after
        while True:
            try:
                pid, _status = os.waitpid(self.pid, os.WNOHANG)
            except ChildProcessError:
                break
            if pid:
                break
            if time.time() >= deadline:
                try:
                    os.kill(self.pid, signal.SIGKILL)
                    os.waitpid(self.pid, 0)
                except (OSError, ChildProcessError):
                    pass
                break
            time.sleep(0.05)
        try:
            os.close(self.fd)
        except OSError:
            pass


class Terminals:
    """The phones' shell sessions, one per phone."""

    def __init__(self, log, send, policy, spawn=None):
        self.log = log
        self.send = send          # (dict, phone) -> bool, over Bluetooth
        self.policy = policy      # () -> Remote PC permissions
        self.spawn = spawn        # for tests
        self.sessions = {}
        self.lock = threading.Lock()
        threading.Thread(target=self._idle_watch, name="terminal-idle", daemon=True).start()

    def handle(self, msg, phone):
        key = str(phone or "")
        action = msg.get("action")
        if not terminal_allowed(self.policy()):
            self.send({"type": "terminal_closed",
                       "reason": "Terminal is turned off on the computer (PhoneLink → Remote PC)"}, phone)
            return
        with self.lock:
            session = self.sessions.get(key)
            if session and session.closed:
                self.sessions.pop(key, None)
                session = None
        try:
            if action == "open":
                if session:
                    session.resize(msg.get("cols"), msg.get("rows"))
                    session.replay()
                    return
                session = Session(phone, self.send, self.log, msg.get("cols"), msg.get("rows"),
                                  spawn=self.spawn)
                with self.lock:
                    self.sessions[key] = session
                self.log("Terminal: opened from the phone")
            elif action == "input":
                if not session:
                    self.send({"type": "terminal_closed", "reason": "No shell open: tap Start"}, phone)
                    return
                session.write(msg.get("data"))
            elif action == "resize" and session:
                session.resize(msg.get("cols"), msg.get("rows"))
            elif action == "close" and session:
                with self.lock:
                    self.sessions.pop(key, None)
                session.close("Closed from the phone")
                self.log("Terminal: closed from the phone")
        except OSError as error:
            self.log(f"Terminal: {error}")
            self.send({"type": "terminal_closed", "reason": f"Terminal error: {error.strerror or error}"}, phone)

    def close_all(self, reason="PhoneLink stopped"):
        with self.lock:
            sessions, self.sessions = list(self.sessions.values()), {}
        for session in sessions:
            session.close(reason)

    def _idle_watch(self):
        while True:
            time.sleep(30)
            with self.lock:
                idle = [(k, s) for k, s in self.sessions.items()
                        if s.closed or time.time() - s.last_input > IDLE_CLOSE_S]
                for key, _s in idle:
                    self.sessions.pop(key, None)
            for _key, session in idle:
                session.close("Closed after 30 minutes without input")
