"""
Join the phone's own Wi-Fi Direct group, the way ShareMe connects two devices
that share no network.

The phone starts a private group (FastLink.host on Android) and sends its name
and password over Bluetooth ("p2p_hosted"). This computer joins it through
NetworkManager as an in-memory connection (nothing is saved), and goes back to
its previous Wi-Fi when the transfer is over.

Why not the other way round (p2p_helper.py, the computer hosting the group)?
NetworkManager removes any Wi-Fi Direct group it didn't start itself: it calls
wpa_supplicant's RemoveInterface on the new group interface a few milliseconds
after it comes up, so the phone never sees it. Joining as an ordinary Wi-Fi
client is something NetworkManager supports, so nothing tears it down.

The trade-off: this computer's Wi-Fi card can only be on one network at a time
(one "managed" interface), so it leaves the router while the transfer runs.
"""

import subprocess
import threading

CON_NAME = "PhoneLink Direct"


def _nmcli(*args, timeout=20):
    return subprocess.run(["nmcli", *args], capture_output=True, text=True, timeout=timeout, check=False)


class PhoneGroup:
    def __init__(self, log, run=_nmcli):
        self.log = log
        self.run = run
        self.lock = threading.Lock()
        self.device = None       # the Wi-Fi device we joined with
        self.previous = None     # (uuid, name) of the connection it had before
        self.ssid = None

    @property
    def joined(self):
        return self.ssid is not None

    def wifi_device(self):
        out = self.run("-t", "-f", "DEVICE,TYPE,STATE", "device").stdout
        for line in out.splitlines():
            parts = line.replace("\\:", "\0").split(":")
            if len(parts) >= 3 and parts[1] == "wifi" and parts[2] != "unavailable":
                return parts[0].replace("\0", ":")
        return None

    def _active_on(self, device):
        out = self.run("-t", "-f", "UUID,NAME,DEVICE", "connection", "show", "--active").stdout
        for line in out.splitlines():
            parts = line.replace("\\:", "\0").split(":")
            if len(parts) >= 3 and parts[2].replace("\0", ":") == device:
                return parts[0], parts[1].replace("\0", ":")
        return None

    def has_5ghz(self):
        """Whether this computer's Wi-Fi knows 5 GHz; True when NetworkManager doesn't say."""
        device = self.wifi_device()
        said = self.run("-g", "WIFI-PROPERTIES.5GHZ", "device", "show", device) if device else None
        return said is None or (said.stdout or "").strip() != "no"

    def join(self, ssid, passphrase, timeout=25):
        """Connect to the phone's group; returns this computer's address on it."""
        if not ssid or not passphrase:
            raise RuntimeError("The phone sent an incomplete Wi-Fi Direct invitation")
        with self.lock:
            device = self.wifi_device()
            if not device:
                raise RuntimeError("This computer's Wi-Fi is off")
            # A retry (another band) keeps the network we had before the first attempt.
            previous = self.previous if self.device else self._active_on(device)
            if previous and previous[1] == CON_NAME:
                previous = None
            self.run("connection", "delete", "id", CON_NAME)
            # Look for the new network first, or NetworkManager may not know it's there yet.
            self.run("device", "wifi", "rescan", "ifname", device, "ssid", ssid)
            added = self.run("connection", "add", "save", "no", "type", "wifi", "ifname", device,
                             "con-name", CON_NAME, "ssid", ssid,
                             "wifi-sec.key-mgmt", "wpa-psk", "wifi-sec.psk", passphrase,
                             "connection.autoconnect", "no",
                             "ipv4.method", "auto", "ipv4.never-default", "yes",
                             "ipv4.ignore-auto-dns", "yes", "ipv6.method", "disabled")
            if added.returncode != 0:
                raise RuntimeError(_error(added, "NetworkManager couldn't set up the connection"))
            self.device, self.previous = device, previous
            if previous:
                self.log(f"Leaving '{previous[1]}' to join the phone's Wi-Fi Direct '{ssid}'")
            up = None
            for _attempt in range(2):
                up = self.run("--wait", str(timeout), "connection", "up", "id", CON_NAME,
                              timeout=timeout + 10)
                reason = _error(up, "").lower()
                if up.returncode == 0 or not ("no network" in reason or "not found" in reason):
                    break
                # Not in the scan results yet: look again and retry once.
                self.run("device", "wifi", "rescan", "ifname", device, "ssid", ssid)
            if up is None or up.returncode != 0:
                # Stay off the router for now: the caller may try another band, then leave().
                self.run("connection", "delete", "id", CON_NAME)
                raise RuntimeError(_error(up, "Couldn't join the phone's Wi-Fi Direct"))
            address = self.run("-g", "IP4.ADDRESS", "device", "show", device).stdout.strip()
            address = address.split("|")[0].strip().split("/")[0]
            if not address:
                self.run("connection", "delete", "id", CON_NAME)
                raise RuntimeError("Joined the phone's Wi-Fi Direct but got no address")
            self.ssid = ssid
            self.log(f"Joined the phone's Wi-Fi Direct '{ssid}' as {address}")
            return address

    def leave(self):
        """Disconnect and go back to the previous network."""
        with self.lock:
            self._leave_locked()

    def _leave_locked(self):
        if not self.device:
            self.run("connection", "delete", "id", CON_NAME)
            return
        device, previous, was_joined = self.device, self.previous, self.ssid is not None
        self.device = self.previous = self.ssid = None
        self.run("connection", "delete", "id", CON_NAME)
        if previous:
            result = self.run("--wait", "30", "connection", "up", "uuid", previous[0], timeout=40)
            if result.returncode == 0:
                self.log(f"Back on '{previous[1]}'")
            else:
                self.log(f"Couldn't rejoin '{previous[1]}' on {device}: {_error(result, 'unknown error')}")
        elif was_joined:
            self.log("Left the phone's Wi-Fi Direct")


def _error(result, fallback):
    if result is None:
        return fallback
    text = (result.stderr or result.stdout or "").strip().splitlines()
    return text[-1].removeprefix("Error: ").strip() if text else fallback
