"""Phone calls on the computer, the KDE Connect way.

The phone sends {"type": "call", "key", "state": ringing | active | ended,
"name", "detail", "app", "can_answer", "can_decline", "can_silence",
"can_reply"} over Bluetooth for each call. Here that becomes a desktop
notification that stays until the call is answered or over:

  ringing   "Mom is calling" with Answer / Decline / Silence
  active    "On a call with Mom" with Hang up
  ended     the notification goes away

Clicking the notification opens the call window (call_window.py), which also
offers "Reply with message"; the same window dials numbers ("Call a number").

Media playing on the computer is paused when the phone starts ringing and
resumed when the last call ends. Buttons go back as {"type": "call_action",
"key", "action": answer | decline | hangup | silence | reply, "text"?} and
dialling as {"type": "call_dial", "number"}. The phone answers Silence, Reply
and dialling with {"type": "call_result", "action", "ok", "message"}.
"""

import os
import subprocess
import sys
import threading
import time

from gi.repository import Gio, GLib

NOTIFY = ("org.freedesktop.Notifications", "/org/freedesktop/Notifications", "org.freedesktop.Notifications")
ACTIONS = ("answer", "decline", "hangup", "silence", "reply")
WINDOW = os.path.join(os.path.dirname(os.path.abspath(__file__)), "call_window.py")


class Calls:
    def __init__(self, log, send, remote):
        self.log = log
        self.send = send          # dict → phone over Bluetooth
        self.remote = remote      # pauses / resumes media
        self.bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        self.lock = threading.Lock()
        self.calls = {}           # (phone, key) → {"id", "state", "name", "phone", "key", ...}
        self.paused = []          # players we paused for the call
        self.windows = {}         # (phone, key) → call window process
        self.history = {}         # phone → {"calls": [...], "at": time, "error"}
        self.auto_window = True   # a new call opens the call window by itself
        self.dialled_at = None    # when a number was last dialled in the call window
        self.bus.signal_subscribe(None, NOTIFY[2], "ActionInvoked", NOTIFY[1], None, 0, self._on_action)

    def on_call(self, msg, phone):
        key, state = msg.get("key"), msg.get("state")
        if not key or state not in ("ringing", "active", "ended"):
            return
        call_key = (phone, key)
        name = msg.get("name") or "Unknown caller"
        with self.lock:
            call = self.calls.get(call_key)
            if state == "ended":
                getattr(self, "windows", {}).pop(call_key, None)  # it closes itself
                if call:
                    del self.calls[call_key]
                    # the phone writes the call to its log as it ends: fetch the new one
                    threading.Timer(2.5, self.request_log, args=(phone,)).start()
                    self._close(call["id"])
                    self.log(f"Call with {call['name']} ended")
                if not self.calls and self.paused:
                    players, self.paused = self.paused, []
                    threading.Thread(target=self.remote.resume_media, args=(players,), daemon=True).start()
                return
            if call and call["state"] == state and call["name"] == name:
                return  # nothing new to show
            if not self.calls and not self.paused:
                self.paused = self.remote.pause_media()
            fresh = {
                "id": call["id"] if call else 0, "state": state, "name": name, "phone": phone, "key": key,
                "app": msg.get("app") or "Phone", "detail": msg.get("detail") or "",
                "can_answer": msg.get("can_answer", True), "can_decline": msg.get("can_decline", True),
                "can_silence": bool(msg.get("can_silence")) and state == "ringing",
                "can_reply": bool(msg.get("can_reply")) and state == "ringing",
                "silenced": bool(call and call.get("silenced")) and state == "ringing",
            }
            self.calls[call_key] = fresh
            self._show(fresh)
            if (not call and not self._dialled_here(state) and getattr(self, "auto_window", False)
                    and self._window_wanted()):
                # The window has every button, whatever the notification popup draws. A call
                # made on the phone never rings: it is "active" from the start.
                self.open_window(phone, key)
            if not call or call["state"] != state:
                self.log(f"Call: {self._summary(fresh)}")

    def _dialled_here(self, state):
        """Is this new call the number just dialled in the call window? That window turns
        into the call by itself, so it needs no second one."""
        dialled_at = getattr(self, "dialled_at", None)
        if state != "active" or dialled_at is None:
            return False
        self.dialled_at = None  # one dial is one call
        return time.monotonic() - dialled_at < 30

    def end_all(self):
        """The phone's link dropped: we won't hear how its calls end, so end them here."""
        with self.lock:
            calls = list(self.calls.values())
        for call in calls:
            self.on_call({"key": call["key"], "state": "ended"}, call["phone"])

    def end_phone(self, phone):
        with self.lock:
            calls = [call for call in self.calls.values() if call["phone"] == phone]
        for call in calls:
            self.on_call({"key": call["key"], "state": "ended"}, phone)

    # ------------------------------------------------------------ actions --
    def act(self, phone, key, action, text=""):
        """A button pressed here (notification or call window). Raises if it can't go."""
        if action not in ACTIONS:
            raise ValueError("Unsupported call action")
        with self.lock:
            call = self.calls.get((phone, key)) if phone else None
            if call is None:
                call = next((c for c in self.calls.values() if c["key"] == key), None)
        if not call:
            raise ValueError("That call is over")
        message = {"type": "call_action", "key": call["key"], "action": action}
        if action == "reply":
            text = str(text or "").strip()[:500]
            if not text:
                raise ValueError("Type a message first")
            message["text"] = text
        self.log(f"Call: {action} (from the computer)")
        if not self.send(message, call["phone"]):
            self.log(f"Call: couldn't send {action}, the phone isn't connected")
            raise RuntimeError("The phone isn't connected")
        if action == "silence":
            with self.lock:
                live = self.calls.get((call["phone"], call["key"]))
                if live and live["state"] == "ringing" and not live.get("silenced"):
                    live["silenced"] = True
                    self._show(live)

    def dial(self, number, phone=None, from_window=False):
        digits = "".join(ch for ch in str(number or "") if ch.isdigit() or ch in "+*#")
        if not any(ch.isdigit() for ch in digits):
            raise ValueError("Enter a phone number")
        self.log(f"Call: dialling {digits} (from the computer)")
        if not self.send({"type": "call_dial", "number": digits}, phone):
            raise RuntimeError("The phone isn't connected")
        self.dialled_at = time.monotonic() if from_window else None
        return digits

    def on_result(self, msg, _phone):
        """The phone's answer to Silence, Reply with message or a dial request."""
        text = str(msg.get("message") or "")
        self.log(f"Call {msg.get('action')}: {text}")
        if msg.get("action") == "silence" and msg.get("ok"):
            return  # the notification already says "silenced"
        title = "PhoneLink" if msg.get("ok") else "PhoneLink: that didn't work"
        self._notify(0, title, text, [], 1, False, transient=True)

    # ------------------------------------------------------------ call log --
    def request_log(self, phone=None, limit=50):
        """Ask the phone for its recent calls (the answer comes back as "call_log")."""
        return bool(self.send({"type": "call_log_request", "limit": int(limit)}, phone))

    def on_log(self, msg, phone):
        calls = msg.get("calls") if isinstance(msg.get("calls"), list) else []
        with self.lock:
            self.history[phone] = {"calls": calls[:100], "at": time.time(), "error": msg.get("error")}

    def call_log(self, phone=None):
        """The latest call log from ``phone`` (or the most recent from any phone)."""
        with self.lock:
            history = getattr(self, "history", {})
            if phone and phone in history:
                return dict(history[phone], phone=phone)
            if history:
                newest = max(history, key=lambda p: history[p]["at"])
                return dict(history[newest], phone=newest)
        return {"calls": [], "at": 0, "error": None, "phone": None}

    def snapshot(self):
        """Current calls for the call window, without the desktop notification ids."""
        with self.lock:
            return [{k: v for k, v in call.items() if k != "id"} for call in self.calls.values()]

    @staticmethod
    def _window_wanted():
        try:
            from notification_policy import load_settings
            return bool(load_settings().get("call_window", True))
        except Exception:  # noqa: BLE001 - unreadable settings: use the default
            return True

    def open_window(self, phone=None, key=None):
        windows = getattr(self, "windows", {})
        live = windows.get((phone, key))
        if key and live is not None and live.poll() is None:
            return  # already open for this call
        args = [sys.executable, WINDOW]
        if key:
            args += ["--call", key]
        if phone:
            args += ["--phone", phone]
        try:
            proc = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, start_new_session=True)
            if key:
                windows[(phone, key)] = proc
                self.windows = windows
        except OSError as e:
            self.log(f"Call window: {e}")

    # ------------------------------------------------------- notifications --
    @staticmethod
    def _summary(call):
        if call["state"] == "ringing":
            return f"{call['name']} is calling" + (" (silenced)" if call.get("silenced") else "")
        return f"On a call with {call['name']}"

    def _show(self, call):
        """(Re)draw a call's notification; the caller holds the lock."""
        ringing = call["state"] == "ringing"
        if ringing:
            body = " · ".join(x for x in (call["detail"], call["app"]) if x)
            # Answer last so GNOME makes it the main button.
            actions = ["default", "Open", "decline", "Decline"]
            if call.get("can_silence") and not call.get("silenced"):
                actions += ["silence", "Silence"]
            if call.get("can_answer", True):
                actions += ["answer", "Answer"]
            urgency = 2  # critical: stays on screen until the call is answered or over
        else:
            body = call["app"]
            actions = ["default", "Open", "hangup", "Hang up"]
            urgency = 1
        # A fresh notification for every change, so call state updates are visible.
        if call["id"]:
            self._close(call["id"])
        call["id"] = self._notify(0, self._summary(call), body, actions, urgency,
                                  ringing and not call.get("silenced"))

    def _notify(self, replaces, summary, body, actions, urgency, ringing, transient=False):
        hints = {"urgency": GLib.Variant("y", urgency),
                 "desktop-entry": GLib.Variant("s", "com.notifybridge.PhoneNotify")}
        if transient:
            hints["transient"] = GLib.Variant("b", True)
        else:
            hints["resident"] = GLib.Variant("b", True)
            hints["category"] = GLib.Variant("s", "call.incoming" if urgency == 2 else "call")
        if ringing:
            hints["sound-name"] = GLib.Variant("s", "phone-incoming-call")
        try:
            (nid,) = self.bus.call_sync(
                *NOTIFY, "Notify",
                GLib.Variant("(susssasa{sv}i)", ("PhoneLink", replaces, "call-start", summary, body,
                                                 actions, hints, 5000 if transient else 0)),
                GLib.VariantType("(u)"), 0, 3000, None).unpack()
            return nid
        except GLib.Error as e:
            self.log(f"Call notification: {e.message}")
            return replaces

    def _close(self, nid):
        try:
            self.bus.call_sync(*NOTIFY, "CloseNotification", GLib.Variant("(u)", (nid,)), None, 0, 3000, None)
        except GLib.Error:
            pass

    def _on_action(self, _conn, _sender, _path, _iface, _signal, params):
        nid, action = params.unpack()
        if action not in ACTIONS and action != "default":
            return
        with self.lock:
            call = next((c for c in self.calls.values() if c["id"] == nid), None)
        if not call:
            return
        if action == "default":
            self.open_window(call["phone"], call["key"])
            return
        try:
            self.act(call["phone"], call["key"], action)
        except RuntimeError:
            pass  # act() logged it
        except ValueError as e:
            self.log(f"Call: {e}")
