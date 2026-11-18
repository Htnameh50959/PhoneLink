"""
Phone calls on the computer, the KDE Connect way.

The phone sends {"type": "call", "key", "state": ringing | active | ended,
"name", "detail", "app", "can_answer", "can_decline"} over Bluetooth for the
dialer's (or WhatsApp's…) call notification. Here that becomes a desktop
notification that stays until the call is answered or over:

  ringing   "Mom is calling" with Answer / Decline
  active    "On a call with Mom" with Hang up
  ended     the notification goes away

Media playing on the computer is paused when the phone starts ringing and
resumed when the last call ends. The buttons go back as {"type":
"call_action", "key", "action": answer | decline | hangup}.
"""

import threading

from gi.repository import Gio, GLib

NOTIFY = ("org.freedesktop.Notifications", "/org/freedesktop/Notifications", "org.freedesktop.Notifications")


class Calls:
    def __init__(self, log, send, remote):
        self.log = log
        self.send = send          # dict → phone over Bluetooth
        self.remote = remote      # pauses / resumes media
        self.bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        self.lock = threading.Lock()
        self.calls = {}           # phone notification key → {"id": desktop notification id, "state", "name"}
        self.paused = []          # players we paused for the call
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
                if call:
                    del self.calls[call_key]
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
            app = msg.get("app") or "Phone"
            detail = msg.get("detail") or ""
            if state == "ringing":
                summary = f"{name} is calling"
                body = " · ".join(x for x in (detail, f"{app} on {phone}") if x)
                actions = (["answer", "Answer"] if msg.get("can_answer") else []) + \
                          (["decline", "Decline"] if msg.get("can_decline") else [])
                urgency = 2  # critical: stays on screen until the call is answered or over
            else:
                summary = f"On a call with {name}"
                body = f"{app} on {phone}"
                actions = ["hangup", "Hang up"] if msg.get("can_decline") else []
                urgency = 1
            # A fresh notification for every change, never an in-place update: the
            # Custom Island keeps showing an updated one's old text, and holds on to it.
            if call:
                self._close(call["id"])
            nid = self._notify(0, summary, body, actions, urgency, state == "ringing")
            self.calls[call_key] = {"id": nid, "state": state, "name": name, "phone": phone, "key": key}
            if not call or call["state"] != state:
                self.log(f"Call: {summary}")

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

    # ------------------------------------------------------- notifications --
    def _notify(self, replaces, summary, body, actions, urgency, ringing):
        hints = {"urgency": GLib.Variant("y", urgency), "resident": GLib.Variant("b", True),
                 "category": GLib.Variant("s", "call.incoming" if ringing else "call"),
                 "desktop-entry": GLib.Variant("s", "com.notifybridge.PhoneNotify")}
        if ringing:
            hints["sound-name"] = GLib.Variant("s", "phone-incoming-call")
        try:
            (nid,) = self.bus.call_sync(
                *NOTIFY, "Notify",
                GLib.Variant("(susssasa{sv}i)", ("PhoneLink", replaces, "call-start", summary, body,
                                                 actions, hints, 0)),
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
        if action not in ("answer", "decline", "hangup"):
            return
        with self.lock:
            call = next((c for c in self.calls.values() if c["id"] == nid), None)
        if not call:
            return
        self.log(f"Call: {action} (from the computer)")
        if not self.send({"type": "call_action", "key": call["key"], "action": action}, call["phone"]):
            self.log(f"Call: {call['phone']} isn't connected")
