"""The "phone is ringing" popup on the computer (Find phone).

Ringing the phone shows a notification that stays on screen with a "Stop ringing" button. It
goes away when the phone says it stopped ({"type": "ring_state", "on": false}: stopped on the
phone, from here, or by itself) or, with an older phone app that doesn't say, after RING_S.
"""

import threading
import time

from gi.repository import Gio, GLib

NOTIFY = ("org.freedesktop.Notifications", "/org/freedesktop/Notifications", "org.freedesktop.Notifications")
RING_S = 20     # FastLink.java RING_MS: the phone stops by itself
STOP = "stop-ring"


class Ringing:
    def __init__(self, log, stop):
        self.log = log
        self.stop = stop            # phone id → asks that phone to stop; raises when it can't
        self.lock = threading.RLock()
        self.popups = {}            # phone id → {"id", "name", "until", "timer"}
        self.bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        self.bus.signal_subscribe(None, NOTIFY[2], "ActionInvoked", NOTIFY[1], None, 0, self._on_action)

    def started(self, phone, name):
        with self.lock:
            old = self.popups.get(phone)
            if old:
                old["timer"].cancel()
            timer = threading.Timer(RING_S + 1, lambda: self._over(phone, timer))
            timer.daemon = True
            self.popups[phone] = {"id": self._show(name, old["id"] if old else 0), "name": name,
                                  "until": time.monotonic() + RING_S + 1, "timer": timer}
            timer.start()

    def ended(self, phone):
        with self.lock:
            popup = self.popups.pop(phone, None)
        if popup:
            popup["timer"].cancel()
            self._close(popup["id"])

    def _over(self, phone, timer):
        with self.lock:
            if self.popups.get(phone, {}).get("timer") is timer:    # not one rung again since
                self.ended(phone)

    def active(self, phone):
        with self.lock:
            return phone in self.popups

    def _on_action(self, _conn, _sender, _path, _iface, _signal, params):
        nid, action = params.unpack()
        if action not in (STOP, "default"):
            return
        with self.lock:
            phone = next((key for key, popup in self.popups.items() if popup["id"] == nid), None)
            name = self.popups[phone]["name"] if phone is not None else ""
        if phone is None:
            return
        try:
            self.stop(phone)
        except RuntimeError as error:
            self.log(f"Stop ringing: {error}")
            self.ended(phone)
            self._show(name, 0, f"Couldn't stop it from here ({error}). It stops by itself after {RING_S} seconds.")

    def _show(self, name, replaces, problem=None):
        hints = {"urgency": GLib.Variant("y", 1 if problem else 2),     # critical: stays, buttons shown
                 "desktop-entry": GLib.Variant("s", "com.notifybridge.PhoneNotify")}
        actions = [] if problem else ["default", "Stop ringing", STOP, "Stop ringing"]
        body = problem or "Found it? Stop it here or on the phone."
        try:
            (nid,) = self.bus.call_sync(
                *NOTIFY, "Notify",
                GLib.Variant("(susssasa{sv}i)", ("PhoneLink", replaces, "phone", f"{name} is ringing",
                                                 body, actions, hints, -1 if problem else 0)),
                GLib.VariantType("(u)"), 0, 3000, None).unpack()
            return nid
        except GLib.Error as error:
            self.log(f"Ringing notification: {error.message}")
            return replaces

    def _close(self, nid):
        if not nid:
            return
        try:
            self.bus.call_sync(*NOTIFY, "CloseNotification", GLib.Variant("(u)", (nid,)), None, 0, 3000, None)
        except GLib.Error:
            pass
