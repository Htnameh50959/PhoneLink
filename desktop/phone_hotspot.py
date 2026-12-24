"""
Join the phone's mobile hotspot after the computer asked the phone to turn it on.

NetworkManager only joins a known network by itself when the computer isn't on
another one, so with the router's Wi-Fi in range the hotspot would come on and
nothing would happen. Here the saved connection is brought up explicitly.

Which saved connection is the phone's? The one remembered from an earlier time
on it (its gateway answered as this phone), else the one whose network name is
the phone's Bluetooth name, which is how Android names a hotspot at first.
The password is NetworkManager's: the hotspot must have been joined once by hand.
"""

import json
import os
import subprocess
import threading
import time

from phone_group import _error, _nmcli

WAIT_S = 120      # the phone may first ask its owner to press the switch
LOOK_EVERY_S = 3
TRIES = 3
STORE = os.path.expanduser("~/.local/share/phone-notify/hotspots.json")


def bluetooth_name(address):
    """The phone's own Bluetooth name, or None."""
    if not address:
        return None
    try:
        out = subprocess.run(["bluetoothctl", "info", address], capture_output=True, text=True,
                             timeout=5, check=False).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    return next((line.split("Name:", 1)[1].strip() for line in out.splitlines()
                 if line.strip().startswith("Name:")), None)


class PhoneHotspot:
    def __init__(self, log, notify, busy=lambda: False, changed=lambda _phone, _on: None, run=_nmcli, store=STORE, wait=WAIT_S, every=LOOK_EVERY_S):
        self.log, self.notify, self.busy, self.run = log, notify, busy, run
        self.changed = changed   # told when this computer can see it's on or off before the phone says so
        self.store, self.wait, self.every = store, wait, every
        self.lock = threading.Lock()
        self.pending = None      # {"phone", "cancel", "on"} while waiting for the hotspot

    # ------------------------------------------------------------ requests --
    def expect(self, phone, name=lambda: None):
        """The phone is being asked to turn its hotspot on: join it once it's there."""
        return self._begin(phone, name, self._join)

    def expect_off(self, phone, name=lambda: None):
        """The phone is being asked to turn its hotspot off: notice when this computer drops off it."""
        return self._begin(phone, name, self._drop)

    def _begin(self, phone, name, work):
        job = {"phone": phone, "cancel": threading.Event(), "on": threading.Event()}
        with self.lock:
            if self.pending:
                self.pending["cancel"].set()
            self.pending = job
        thread = threading.Thread(target=self._run, args=(job, name, work), name="hotspot-join", daemon=True)
        thread.start()
        return thread

    def cancel(self):
        with self.lock:
            if self.pending:
                self.pending["cancel"].set()
            self.pending = None

    def is_on(self, phone):
        """The phone says its hotspot is on. Means nothing unless this computer asked."""
        with self.lock:
            if self.pending and self.pending["phone"] == phone:
                self.pending["on"].set()

    def _run(self, job, name, work):
        try:
            work(job, name())
        except (OSError, subprocess.SubprocessError) as error:
            self.log(f"The phone's hotspot: {error}")
        finally:
            with self.lock:
                if self.pending is job:
                    self.pending = None

    def _drop(self, job, name):
        found = self.connection(job["phone"], name)
        if not found or self._active() != found[0]:
            return                       # not on it, so nothing to see from here: the phone will say
        until = time.monotonic() + self.wait
        while time.monotonic() < until and not job["cancel"].wait(min(self.every, 1)):
            if self._active() != found[0]:
                self.changed(job["phone"], False)
                return

    def _join(self, job, name):
        until, tries, error = time.monotonic() + self.wait, 0, None
        cancel = job["cancel"]
        found = self.connection(job["phone"], name)
        if not found:
            while time.monotonic() < until and not cancel.is_set():
                if job["on"].wait(min(self.every, 1)):
                    self.notify("Phone hotspot is on", "Connect this computer to it once from the Wi-Fi menu. "
                                                       "After that PhoneLink does it for you.")
                    return
            return
        uuid, ssid = found
        while tries < TRIES and time.monotonic() < until and not cancel.is_set():
            if self._active() == uuid:
                return
            if not self.busy() and self._visible(ssid) and not cancel.is_set():
                tries += 1
                up = self.run("--wait", "20", "connection", "up", "uuid", uuid, timeout=30)
                if up.returncode == 0:
                    self.log(f"Joined the phone's hotspot '{ssid}'")
                    self.changed(job["phone"], True)
                    return
                error = _error(up, "unknown error")
                self.log(f"Couldn't join the phone's hotspot '{ssid}': {error}")
            cancel.wait(self.every)
        if not cancel.is_set() and (error or job["on"].is_set()):
            self.notify("Couldn't join the phone's hotspot", error or f"'{ssid}' isn't in range of this computer")

    # ------------------------------------------------------ NetworkManager --
    def _lines(self, *args):
        return self.run("-e", "no", *args).stdout.splitlines()

    def _active(self):
        """UUID of the Wi-Fi connection in use, or None."""
        for line in self._lines("-t", "-f", "UUID,TYPE,STATE", "connection", "show", "--active"):
            if line.endswith(":802-11-wireless:activated"):
                return line.split(":", 1)[0]
        return None

    def _visible(self, ssid):
        self.run("device", "wifi", "rescan")      # refused when the last one was just now: fine
        return ssid in self._lines("-g", "SSID", "device", "wifi", "list", "--rescan", "no")

    def _ssid(self, uuid):
        """The network's name, or None when it's gone or is this computer's own hotspot."""
        lines = self._lines("-g", "802-11-wireless.mode,802-11-wireless.ssid", "connection", "show", "uuid", uuid)
        return lines[1] if len(lines) >= 2 and lines[0] in ("", "infrastructure") else None

    def connection(self, phone, name=None):
        """(uuid, ssid) of the saved connection for this phone's hotspot, or None."""
        known = self._load().get(phone)
        ssid = self._ssid(known) if known else None
        if ssid:
            return known, ssid
        if not name:
            return None
        saved = []
        for line in self._lines("-t", "-f", "UUID,TYPE,TIMESTAMP", "connection", "show"):
            uuid, kind, used = (line.split(":") + ["", ""])[:3]
            if kind == "802-11-wireless":
                saved.append((int(used) if used.isdigit() else 0, uuid))
        for _used, uuid in sorted(saved, reverse=True):      # the last one used first
            if self._ssid(uuid) == name:
                return uuid, name
        return None

    # ------------------------------------------------------------- learning --
    def _load(self):
        try:
            with open(self.store, encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def learn(self, phones, answers):
        """Remember the Wi-Fi in use if its gateway is one of the phones ({id: device})."""
        if self.busy():      # on the phone's temporary Wi-Fi Direct network, where it answers too
            return
        uuid = self._active()
        if not uuid:
            return
        gateway = next((g for g in self._lines("-g", "IP4.GATEWAY", "connection", "show", "uuid", uuid) if g), None)
        if not gateway:
            return
        known = self._load()
        for phone, device in phones.items():
            if known.get(phone) != uuid and answers(device, gateway):
                known[phone] = uuid
                os.makedirs(os.path.dirname(self.store), exist_ok=True)
                with open(self.store + ".tmp", "w", encoding="utf-8") as f:
                    json.dump(known, f)
                os.replace(self.store + ".tmp", self.store)
                self.log("This Wi-Fi is the phone's hotspot: remembered")
                return
