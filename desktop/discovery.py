"""Discovery helpers for the desktop side of PhoneLink.

Nothing here pretends a device is present. The functions ask BlueZ, Avahi and adb
what this computer can actually see, and return ``(value, error)`` so a caller can
show the real reason instead of an empty list.

* :func:`adapter_state` and :func:`set_discoverable` drive the Bluetooth adapter
  itself (so a phone that has not paired yet can find this computer).
* :class:`Advertiser` publishes ``_phonelink._tcp`` over mDNS/DNS-SD while the
  receiver runs, carrying the computer's Bluetooth address and protocol version.
  The Android app browses that record to offer nearby computers by name.
* :func:`usb_devices` reports USB-attached phones through adb. There is no adb
  *bridge* in this build, so the UI shows the list and says so.

Standard library only; the parsers are pure and unit-tested.
"""

import shutil
import socket
import subprocess
import time

SERVICE_TYPE = "_phonelink._tcp"


def _run(command, timeout=8):
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError:
        return 127, "", f"{command[0]} is not installed"
    except subprocess.TimeoutExpired:
        return 124, "", f"{command[0]} did not answer in time"
    return result.returncode, result.stdout or "", (result.stderr or "").strip()


# ------------------------------------------------------------------ adapter --
def parse_adapter(text):
    """Fields of ``bluetoothctl show`` that matter for pairing."""
    info = {}
    for raw in str(text or "").splitlines():
        line = raw.strip()
        if line.startswith("Controller "):
            parts = line.split()
            if len(parts) > 1 and parts[1].count(":") == 5:
                info["address"] = parts[1].upper()
            if "(" in line and line.endswith(")"):
                info["alias"] = line.rsplit("(", 1)[1][:-1].strip()
            continue
        if ":" not in line:
            continue
        key, _, value = line.partition(":")
        key = key.strip().lower().replace(" ", "_")
        value = value.strip()
        if key in ("powered", "discoverable", "pairable", "discovering"):
            info[key] = value.lower() == "yes"
        elif key in ("alias", "name", "class", "modalias", "uuid"):
            info[key] = value
    return info


def adapter_state(timeout=8):
    """(info, error): the controller's address, name and discoverable flags."""
    if not shutil.which("bluetoothctl"):
        return {}, "BlueZ is not installed (bluetoothctl is missing)"
    code, out, err = _run(["bluetoothctl", "show"], timeout=timeout)
    info = parse_adapter(out)
    if not info.get("address"):
        if code:
            return info, (err.splitlines()[-1] if err else "Bluetooth did not answer")[:200]
        return info, "No Bluetooth controller found"
    if info.get("powered") is False:
        return info, "Bluetooth is turned off"
    return info, ""


def set_discoverable(enabled, timeout=8):
    """Make this computer findable (or stop). Returns (ok, message)."""
    if not shutil.which("bluetoothctl"):
        return False, "BlueZ is not installed (bluetoothctl is missing)"
    state = "on" if enabled else "off"
    for setting in ("discoverable", "pairable"):
        code, out, err = _run(["bluetoothctl", setting, state], timeout=timeout)
        if code:
            reason = (err or out).strip().splitlines()
            return False, (reason[-1] if reason else f"bluetoothctl refused {setting} {state}")[:200]
    info, error = adapter_state(timeout=timeout)
    if error:
        return False, error
    if enabled and not info.get("discoverable"):
        return False, "BlueZ accepted the request but the adapter is not discoverable"
    return True, ("Discoverable while this dialog is open" if enabled else "Not discoverable")


# --------------------------------------------------------------------- mDNS --
def avahi_available():
    """(ok, reason). Avahi publishes the record; the daemon has to be running."""
    if not shutil.which("avahi-publish-service"):
        return False, "avahi-utils is not installed (avahi-publish-service is missing)"
    if not shutil.which("avahi-browse"):
        return False, "avahi-utils is not installed (avahi-browse is missing)"
    return True, ""


class Advertiser:
    """Publishes ``_phonelink._tcp`` for as long as the receiver runs."""

    def __init__(self, name, port, address, protocol=2):
        safe = "-".join(str(name or "PhoneLink").split()) or "PhoneLink"
        self.name = safe[:48]
        self.port = int(port)
        self.address = str(address or "").upper()
        self.protocol = int(protocol)
        self.process = None
        self.error = ""
        self.started_at = None

    def start(self):
        if self.process is not None and self.process.poll() is None:
            return True
        ok, reason = avahi_available()
        if not ok:
            self.error = reason
            return False
        if not self.address:
            self.error = "No Bluetooth address to advertise"
            return False
        command = ["avahi-publish-service", "--no-fail", self.name, SERVICE_TYPE,
                   str(self.port), f"bt={self.address}", f"v={self.protocol}"]
        try:
            self.process = subprocess.Popen(command, stdout=subprocess.PIPE,
                                            stderr=subprocess.PIPE, text=True)
        except OSError as error:
            self.error = f"Could not start avahi-publish-service: {error}"
            return False
        time.sleep(0.6)
        code = self.process.poll()
        if code is not None and code != 0:
            try:
                self.error = (self.process.stderr.read() or "").strip()[:200]
            except (OSError, ValueError):
                self.error = "avahi-publish-service exited"
            if not self.error:
                self.error = f"avahi-publish-service exited with code {code}"
            self.process = None
            return False
        self.error = ""
        self.started_at = time.time()
        return True

    def stop(self):
        process, self.process = self.process, None
        self.started_at = None
        if process is None:
            return
        try:
            process.terminate()
            process.wait(timeout=2)
        except (OSError, subprocess.TimeoutExpired):
            try:
                process.kill()
            except OSError:
                pass

    def status(self):
        running = self.process is not None and self.process.poll() is None
        return {"running": running, "name": self.name, "service": SERVICE_TYPE,
                "port": self.port, "address": self.address, "error": self.error,
                "since": (int(self.started_at) if running and self.started_at else None)}


def parse_browse(text):
    r"""Services from ``avahi-browse -rtp`` (parsable, resolved) output.

    One resolved line per interface looks like::

        =;wlp0s20f3;IPv4;PhoneLink;\_phonelink._tcp;local;host.local;192.168.1.8;4711;"v=2" "bt=AA:BB:CC:DD:EE:FF"
    """
    found = []
    for raw in str(text or "").splitlines():
        if not raw.startswith("="):
            continue
        # avahi escapes ';' inside fields, so split on unescaped separators only.
        fields, current, escaped = [], [], False
        for char in raw[2:]:
            if escaped:
                current.append(char)
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == ";":
                fields.append("".join(current))
                current = []
            else:
                current.append(char)
        fields.append("".join(current))
        if len(fields) < 8:
            continue
        txt = {}
        for chunk in _quoted_words(fields[8] if len(fields) > 8 else ""):
            key, separator, value = chunk.partition("=")
            if separator and key.strip():
                txt[key.strip()] = value.strip()
        address = fields[6].strip()
        found.append({
            "interface": fields[0],
            "protocol": fields[1],
            "name": fields[2].replace("\\032", " "),
            "type": fields[3],
            "host": fields[5],
            "address": address,
            "port": int(fields[7]) if fields[7].strip().isdigit() else None,
            "txt": txt,
            "bt": (txt.get("bt") or "").upper() or None,
        })
    return found


def _quoted_words(text):
    """Split a DNS-SD TXT field: ``"v=2" "bt=AA:BB"`` -> two words."""
    words, current, quoted = [], [], False
    for char in str(text or ""):
        if char == '"':
            quoted = not quoted
            if not quoted:
                words.append("".join(current))
                current = []
        elif quoted:
            current.append(char)
    if current:
        words.append("".join(current))
    return [word for word in words if word]


def merge_services(services):
    """One row per advertised computer, preferring a routable IPv4 address."""
    merged = {}
    for service in services or []:
        key = (service.get("name"), service.get("port"), service.get("bt"))
        current = merged.get(key)
        if current is None:
            merged[key] = dict(service)
            continue
        preferred = (service.get("protocol") == "IPv4"
                     and not str(service.get("address")).startswith("127.")
                     and not str(service.get("interface")).startswith(("lo", "docker", "br-")))
        if preferred:
            merged[key] = dict(service)
    return sorted(merged.values(), key=lambda item: str(item.get("name")))


def browse(timeout=8):
    """(services, error): computers advertising PhoneLink on this network."""
    if not shutil.which("avahi-browse"):
        return [], "avahi-utils is not installed (avahi-browse is missing)"
    code, out, err = _run(["avahi-browse", "-rtp", SERVICE_TYPE], timeout=timeout)
    services = parse_browse(out)
    if code and not services:
        reason = (err or out).strip().splitlines()
        return [], (reason[-1] if reason else "The Avahi daemon is not running")[:200]
    return services, ""


def lan_address():
    """This computer's LAN IPv4 address, using a connectionless UDP probe."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("192.0.2.1", 9))
            return probe.getsockname()[0]
    except OSError:
        return None


# ---------------------------------------------------------------------- USB --
def parse_adb(text):
    """Devices from ``adb devices -l``."""
    devices = []
    for raw in str(text or "").splitlines():
        line = raw.strip()
        if not line or line.startswith("List of devices") or line.startswith("*"):
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        model = next((part.split(":", 1)[1] for part in parts[2:]
                      if part.startswith("model:")), "")
        devices.append({"serial": parts[0], "state": parts[1], "model": model})
    return devices


def usb_devices(timeout=8):
    if not shutil.which("adb"):
        return [], "adb is not installed (android-tools-adb)"
    code, out, err = _run(["adb", "devices", "-l"], timeout=timeout)
    if code:
        reason = (err or out).strip().splitlines()
        return [], (reason[-1] if reason else "adb could not list devices")[:200]
    return parse_adb(out), ""
