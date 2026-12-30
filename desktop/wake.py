"""Waking this computer from the phone (GTK-free).

A sleeping computer has no Bluetooth to be called on, but its network card can wait for a
"magic packet" with its own address in it. NetworkManager turns that on per network, and the
phone learns the card's address while both are connected (pc_hello). It wakes from sleep; from
fully off only some computers with a cable do."""
import os
import subprocess

from notification_policy import load_settings

NET = "/sys/class/net"
SETTING = {"802-11-wireless": ("802-11-wireless.wake-on-wlan", "magic", "default"),
           "802-3-ethernet": ("802-3-ethernet.wake-on-lan", "magic", "default")}


def _read(*path):
    try:
        with open(os.path.join(*path), encoding="ascii") as f:
            return f.read().strip()
    except (OSError, UnicodeDecodeError):
        return ""


def cards(net=NET):
    """[{"mac", "wifi", "on"}] of the network cards that can wake this computer."""
    found = []
    try:
        names = sorted(os.listdir(net))
    except OSError:
        return []
    for name in names:
        state = _read(net, name, "device/power/wakeup")     # "" when the card can't
        mac = _read(net, name, "address").lower()
        if state in ("enabled", "disabled") and len(mac) == 17 and mac != "00:00:00:00:00:00":
            found.append({"mac": mac, "wifi": os.path.isdir(os.path.join(net, name, "wireless")),
                          "on": state == "enabled"})
    return found


def for_phone():
    """The addresses that work now, for pc_hello. Turned off here: none, whatever the card would do."""
    if not load_settings().get("wake_from_phone"):
        return []
    return [card["mac"] for card in cards() if card["on"]]


def _nmcli(*args):
    return subprocess.run(["nmcli", *args], capture_output=True, text=True, timeout=10, check=False)


def networks():
    """[(kind, uuid, name)] of the networks this computer is on."""
    try:
        rows = _nmcli("-t", "-e", "no", "-f", "TYPE,UUID,NAME", "connection", "show", "--active").stdout
    except (OSError, subprocess.SubprocessError):
        return []
    return [tuple(row.split(":", 2)) for row in rows.splitlines() if row.split(":", 1)[0] in SETTING]


def is_magic(value, kind):
    """nmcli gives a number, "0x8 (magic)" in some versions, or the name."""
    word = value.split(" ")[0]
    try:
        return bool(int(word, 16) & (0x8 if kind == "802-11-wireless" else 0x40))
    except ValueError:
        return "magic" in value


def switch(on):
    """Ask NetworkManager for it on the networks in use. RuntimeError with the reason.

    Returns the names of networks where it changed: it counts from their next connection on."""
    changed = []
    for kind, uuid, name in networks():
        setting, yes, no = SETTING[kind]
        try:
            before = _nmcli("-g", setting, "connection", "show", uuid).stdout.strip()
            want = yes if on else no
            if is_magic(before, kind) == on:
                continue
            done = _nmcli("connection", "modify", uuid, setting, want)
        except (OSError, subprocess.SubprocessError) as error:
            raise RuntimeError(f"NetworkManager isn't here: {error}") from error
        if done.returncode != 0:
            raise RuntimeError((done.stderr.strip() or "NetworkManager refused")[:200])
        changed.append(name)
    return changed
