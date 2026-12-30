"""Calls paired phones that aren't connected, the way headphones call a phone when switched on.

The phone app rests while no computer is near and starts again when this computer's Bluetooth
link comes up (Android tells it: ACL_CONNECTED). The link is a plain one to the phone's service
directory: no sound or other profile is connected. The phone then opens PhoneLink's own connection.
"""
import socket
import threading
import time

PHONE_ANSWERS_S = 3.0       # looking for a phone longer disturbs music on Bluetooth headphones
PHONE_COMES_S = 15.0        # after it was reached: time to start the app and connect
SOON_S, LATER_S = 30.0, 120.0
SOON_FOR_S = 300.0          # after the start, waking up, or a phone leaving
NOT_WANTED_S = 600.0        # it was reached but didn't come: "Disconnect" there, or PhoneLink isn't on it
TICK_S = 2.0
SDP = 1                     # L2CAP channel every phone answers without pairing questions


def ring(address, wanted):
    """Bring the link to a phone up, and keep it while ``wanted()``. True when it was reached."""
    with socket.socket(socket.AF_BLUETOOTH, socket.SOCK_SEQPACKET, socket.BTPROTO_L2CAP) as s:
        s.settimeout(PHONE_ANSWERS_S)
        try:
            s.connect((address, SDP))
        except OSError:
            return False        # away, off, or Bluetooth is off here
        end = time.monotonic() + PHONE_COMES_S
        while time.monotonic() < end and wanted():
            time.sleep(0.3)
        return True


class PhoneCaller:
    def __init__(self, phones, connected, log, ring=ring):
        """``phones()``: addresses of trusted phones. ``connected()``: those here over Bluetooth."""
        self.phones, self.connected, self.log, self.ring = phones, connected, log, ring
        self.soon_until = 0.0
        self.next = {}          # address -> when to call it again
        self.here = set()

    def start(self):
        threading.Thread(target=self._run, name="phone-caller", daemon=True).start()

    def hurry(self, now):
        """The computer just started or woke up: call at once, and often for a while."""
        self.soon_until = now + SOON_FOR_S
        self.next.clear()

    def tick(self, now):
        here = {a.upper() for a in self.connected()}
        if self.here - here:
            self.soon_until = now + SOON_FOR_S
            for address in self.here - here:
                self.next[address] = now + SOON_S       # it tries by itself first
        self.here = here
        for address in sorted({a.upper() for a in self.phones()} - here):
            if now < self.next.get(address, 0.0):
                continue
            reached = self.ring(address, lambda a=address: a not in {c.upper() for c in self.connected()})
            came = address in {c.upper() for c in self.connected()}
            if came:
                self.log("A phone was called and connected")
            self.next[address] = now + (NOT_WANTED_S if reached and not came
                                        else SOON_S if now < self.soon_until else LATER_S)

    def _run(self):
        asleep = None
        while True:
            # The difference grows only while the computer sleeps
            slept = time.clock_gettime(time.CLOCK_BOOTTIME) - time.monotonic()
            if asleep is None or slept - asleep > 5:
                self.hurry(time.monotonic())
            asleep = slept
            try:
                self.tick(time.monotonic())
            except Exception as error:  # noqa: BLE001 - calling is optional, receiving isn't
                self.log(f"Calling the phone: {error}")
                time.sleep(LATER_S)
            time.sleep(TICK_S)
