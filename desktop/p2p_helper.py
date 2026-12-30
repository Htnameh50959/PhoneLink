#!/usr/bin/env python3
"""
PhoneLink Wi-Fi Direct helper (runs as root).

Creates a private Wi-Fi Direct group on this computer when asked, so the phone
can join it directly (no router, no shared network) for fast file transfers.
The computer stays on its normal Wi-Fi: Intel cards run Wi-Fi Direct alongside.

What it does on "up":
  1. asks wpa_supplicant (over D-Bus) to start an autonomous Wi-Fi Direct group
     with this computer as the group owner
  2. gives the group interface 192.168.49.1/24
  3. runs a small DHCP server (dnsmasq, DHCP only) so the phone gets an address
  4. opens the firewall for that interface if ufw is on
and returns the group's name, password and address. "down" undoes all of it.

Only the user given with --user may talk to it: it listens on a Unix socket
in /run owned by that user. Requests and replies are one JSON object per line.
"""

import argparse
import json
import os
import pwd
import re
import signal
import socket
import subprocess
import sys
import threading
import time

import dbus

SOCKET_PATH = "/run/notifybridge-p2p.sock"
GO_ADDR = "192.168.49.1"
PREFIX = 24
DHCP_RANGE = ("192.168.49.10", "192.168.49.60")
DNSMASQ_PID = "/run/notifybridge-dnsmasq.pid"
DNSMASQ_LEASES = "/run/notifybridge-dnsmasq.leases"

WPAS = "fi.w1.wpa_supplicant1"
WPAS_PATH = "/fi/w1/wpa_supplicant1"
IFACE = WPAS + ".Interface"
P2P = WPAS + ".Interface.P2PDevice"
GROUP = WPAS + ".Group"
PROPS = "org.freedesktop.DBus.Properties"

lock = threading.Lock()
state = {}  # iface, ssid, passphrase, freq, dnsmasq (Popen), ufw (bool)


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def run(*cmd, check=False):
    return subprocess.run(cmd, capture_output=True, text=True, check=check)


def bus():
    return dbus.SystemBus()


def prop(b, path, iface, name):
    return b.get_object(WPAS, path).Get(iface, name, dbus_interface=PROPS)


def interfaces(b):
    """[(object path, ifname)] of wpa_supplicant's interfaces."""
    out = []
    for path in prop(b, WPAS_PATH, WPAS, "Interfaces"):
        try:
            out.append((path, str(prop(b, path, IFACE, "Ifname"))))
        except dbus.DBusException as e:
            out.append((path, f"?({e.get_dbus_name()})"))
    return out


def supports_p2p(b, path):
    try:
        prop(b, path, P2P, "Role")
        return True
    except dbus.DBusException:
        return False


def p2p_device(b):
    """
    The object to drive Wi-Fi Direct through. wpa_supplicant exposes it either
    as its own "p2p-dev-<wlan>" interface or on the Wi-Fi interface itself
    (it then uses the P2P device behind the scenes) — this computer does the latter.
    """
    seen = interfaces(b)
    for path, name in seen:
        if name.startswith("p2p-dev-") and supports_p2p(b, path):
            return path, name
    for path, name in seen:
        if not name.startswith("p2p-") and supports_p2p(b, path):
            return path, name
    raise RuntimeError("This computer's Wi-Fi has no Wi-Fi Direct device. wpa_supplicant has: " +
                       (", ".join(n for _, n in seen) or "no interfaces"))


def station_freq(p2p_dev_name):
    """Frequency (MHz) of the normal Wi-Fi connection, to put the group on the same channel."""
    wlan = p2p_dev_name[len("p2p-dev-"):] if p2p_dev_name.startswith("p2p-dev-") else p2p_dev_name
    for line in run("iw", "dev", wlan, "link").stdout.splitlines():
        line = line.strip()
        if line.startswith("freq:"):
            try:
                return int(float(line.split()[1]))
            except (IndexError, ValueError):
                return None
    return None


def usable_channels():
    """Frequencies (MHz) this Wi-Fi may start a network on: not off, not "no IR", no radar check."""
    out = set()
    for line in run("iw", "list").stdout.splitlines():
        match = re.match(r"\s*\* (\d+)(?:\.\d+)? MHz \[\d+\](.*)", line)
        if match and not re.search(r"disabled|no IR|radar", match.group(2)):
            out.add(int(match.group(1)))
    return out


def group_freqs(station, usable):
    """The channels to try, best first: 5 GHz where this computer may use it, as it is several times
    faster. The normal Wi-Fi's own channel leads in its band: many cards can only be on one at a time."""
    five = [f for f in (5180, 5745) if f in usable]
    two = [2437, 2412, 2462]
    if station and station < 3000:
        two = [station] + [f for f in two if f != station]
    elif station and station < 5900:
        if station in usable:
            five = [station] + [f for f in five if f != station]
        else:
            two.append(station)     # the driver may still allow it next to the normal Wi-Fi
    return five + two


def allow_fast_modes(b, dev_path):
    """Wide 5 GHz channels for the group. Older versions of wpa_supplicant don't have all of these."""
    for name in ("P2pGoHt40", "P2pGoVht", "P2pGoHe"):
        try:
            b.get_object(WPAS, dev_path).Set(IFACE, name, dbus.String("1"), dbus_interface=PROPS)
        except dbus.DBusException:
            pass


def find_group(b):
    """(object path, ifname) of a group interface where we are the owner, if one is up."""
    for path, name in interfaces(b):
        if not name.startswith("p2p-") or name.startswith("p2p-dev-"):
            continue  # group interfaces are p2p-<wlan>-<n>
        try:
            if str(prop(b, path, P2P, "Role")) == "GO":
                return path, name
        except dbus.DBusException:
            pass
    return None


def group_info(b, iface_path):
    gpath = prop(b, iface_path, P2P, "Group")
    ssid = bytes(bytearray(prop(b, gpath, GROUP, "SSID"))).decode("utf-8", "replace")
    passphrase = str(prop(b, gpath, GROUP, "Passphrase"))
    freq = int(prop(b, gpath, GROUP, "Frequency"))
    return ssid, passphrase, freq


def start_group(b):
    dev_path, dev_name = p2p_device(b)
    dev = dbus.Interface(b.get_object(WPAS, dev_path), P2P)
    # A friendly name in the phone's Wi-Fi Direct list.
    try:
        b.get_object(WPAS, dev_path).Set(
            P2P, "P2PDeviceConfig",
            dbus.Dictionary({"DeviceName": dbus.String(socket.gethostname()[:32])}, signature="sv"),
            dbus_interface=PROPS)
    except dbus.DBusException:
        pass

    allow_fast_modes(b, dev_path)
    freqs = group_freqs(station_freq(dev_name), usable_channels())
    attempts = [{"persistent": dbus.Boolean(False), "frequency": dbus.Int32(f)} for f in freqs]
    last_error = None
    for args in attempts:
        try:
            dev.GroupAdd(dbus.Dictionary(args, signature="sv"))
        except dbus.DBusException as e:
            last_error = e.get_dbus_message()
            log(f"{args['frequency']} MHz refused: {last_error}")
            continue
        deadline = time.time() + 10
        while time.time() < deadline:
            g = find_group(b)
            if g:
                time.sleep(1.0)  # a group the radio can't keep is torn down within a moment
                if find_group(b) == g and iface_up(g[1]):
                    return g
                break
            time.sleep(0.25)
        log(f"Group on {args.get('frequency', 'auto')} MHz didn't stay up")
        remove_stale_groups()
        last_error = "Wi-Fi Direct group did not start"
    raise RuntimeError(last_error or "Could not start Wi-Fi Direct")


def iface_up(ifname):
    try:
        with open(f"/sys/class/net/{ifname}/operstate") as f:
            return f.read().strip() in ("up", "unknown", "dormant")
    except OSError:
        return False


def remove_stale_groups():
    """Delete leftover group interfaces (p2p-<wlan>-N) that wpa_supplicant no longer runs."""
    try:
        live = {n for _, n in interfaces(bus())}
    except dbus.DBusException:
        live = set()
    for name in os.listdir("/sys/class/net"):
        if name.startswith("p2p-") and not name.startswith("p2p-dev-") and name not in live:
            run("iw", "dev", name, "del")


def configure_ip(ifname):
    run("nmcli", "device", "set", ifname, "managed", "no")  # keep NetworkManager off it
    run("ip", "link", "set", ifname, "up")
    run("ip", "addr", "flush", "dev", ifname)
    run("ip", "addr", "add", f"{GO_ADDR}/{PREFIX}", "dev", ifname, check=True)


def start_dhcp(ifname):
    stop_dhcp()
    return subprocess.Popen([
        "dnsmasq", "--keep-in-foreground", "--conf-file=/dev/null",
        f"--interface={ifname}", "--bind-interfaces", "--except-interface=lo",
        "--port=0",                       # DHCP only, no DNS
        f"--dhcp-range={DHCP_RANGE[0]},{DHCP_RANGE[1]},255.255.255.0,1h",
        "--dhcp-option=3",                # no gateway: the phone keeps its own internet
        "--dhcp-option=6",                # no DNS server
        "--dhcp-authoritative",
        f"--dhcp-leasefile={DNSMASQ_LEASES}", f"--pid-file={DNSMASQ_PID}",
    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def stop_dhcp():
    p = state.pop("dnsmasq", None)
    if p and p.poll() is None:
        p.terminate()
        try:
            p.wait(3)
        except subprocess.TimeoutExpired:
            p.kill()


def ufw_active():
    return "Status: active" in run("ufw", "status").stdout


def open_firewall(ifname):
    if ufw_active():
        run("ufw", "insert", "1", "allow", "in", "on", ifname)
        return True
    return False


def close_firewall(ifname):
    run("ufw", "delete", "allow", "in", "on", ifname)


def up():
    with lock:
        b = bus()
        g = find_group(b)
        if g and state.get("iface") == g[1] and state.get("dnsmasq") and state["dnsmasq"].poll() is None:
            ssid, pw, freq = group_info(b, g[0])
        else:
            if not g:
                g = start_group(b)
            path, ifname = g
            ssid, pw, freq = group_info(b, path)
            configure_ip(ifname)
            state["dnsmasq"] = start_dhcp(ifname)
            state["ufw"] = open_firewall(ifname)
            state["iface"] = ifname
            log(f"Wi-Fi Direct up: {ifname} '{ssid}' on {freq} MHz")
        return {"ok": True, "ssid": ssid, "passphrase": pw, "freq": freq,
                "ip": GO_ADDR, "iface": state["iface"]}


def down():
    with lock:
        ifname = state.pop("iface", None)
        stop_dhcp()
        if state.pop("ufw", False) and ifname:
            close_firewall(ifname)
        try:
            b = bus()
            g = find_group(b)
            if g:
                dbus.Interface(b.get_object(WPAS, g[0]), P2P).Disconnect()
                log(f"Wi-Fi Direct down: {g[1]}")
        except dbus.DBusException as e:
            log(f"down: {e.get_dbus_message()}")
        remove_stale_groups()
        return {"ok": True}


def status():
    with lock:
        return {"ok": True, "up": bool(state.get("iface")), "iface": state.get("iface")}


def handle(conn):
    with conn:
        f = conn.makefile("rwb")
        for raw in f:
            try:
                req = json.loads(raw)
                cmd = req.get("cmd")
                if cmd == "up":
                    resp = up()
                elif cmd == "down":
                    resp = down()
                elif cmd == "status":
                    resp = status()
                elif cmd == "interfaces":  # for troubleshooting
                    b = bus()
                    resp = {"ok": True, "interfaces": [
                        {"path": str(p), "ifname": n, "p2p": supports_p2p(b, p)} for p, n in interfaces(b)]}
                else:
                    resp = {"ok": False, "error": f"unknown command {cmd!r}"}
            except (RuntimeError, subprocess.CalledProcessError, dbus.DBusException, ValueError) as e:
                msg = e.get_dbus_message() if isinstance(e, dbus.DBusException) else str(e)
                log(f"error: {msg}")
                resp = {"ok": False, "error": msg}
            f.write((json.dumps(resp) + "\n").encode())
            f.flush()


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--user", required=True, help="the desktop user allowed to use the helper")
    args = p.parse_args()
    if os.geteuid() != 0:
        sys.exit("p2p_helper must run as root")
    user = pwd.getpwnam(args.user)

    if os.path.exists(SOCKET_PATH):
        os.unlink(SOCKET_PATH)
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(SOCKET_PATH)
    os.chown(SOCKET_PATH, user.pw_uid, user.pw_gid)
    os.chmod(SOCKET_PATH, 0o600)
    srv.listen(4)

    def stop(*_):
        down()
        try:
            os.unlink(SOCKET_PATH)
        except OSError:
            pass
        sys.exit(0)

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    log(f"Ready on {SOCKET_PATH} for {args.user}")
    while True:
        conn, _ = srv.accept()
        threading.Thread(target=handle, args=(conn,), daemon=True).start()


if __name__ == "__main__":
    main()
