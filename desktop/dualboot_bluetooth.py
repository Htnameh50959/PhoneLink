#!/usr/bin/env python3
"""Linux and Windows on one computer: make them share the Bluetooth pairing.

Both systems use the same Bluetooth chip, so a phone sees one computer and keeps only
the newest pairing key: pairing in one system breaks the other. This copies Windows'
keys into Linux. Windows itself is only read.

  1. In Linux: pair the phone (Bluetooth settings).
  2. Start Windows: remove the computer on the phone, pair again, then choose *Restart*
     (not Shut down, which can leave the new key unsaved).
  3. In Linux:  sudo python3 dualboot_bluetooth.py

install-dualboot.sh (PhoneLink offers it) makes step 3 happen at every start of Linux. That
takes a key only when Windows has a new one, so pairing again in Linux isn't undone.
"""
import argparse
import contextlib
import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

BLUEZ = Path("/var/lib/bluetooth")
BACKUPS = Path("/var/backups/phonelink-bluetooth")
SEEN = Path("/var/lib/phonelink/dualboot.json")     # fingerprints of the Windows keys already dealt with


def windows_keys(hive_file):
    """{adapter: {device: key}} from Windows' SYSTEM registry file; addresses as AA:BB:..."""
    import hivex
    hive = hivex.Hivex(str(hive_file))

    def child(node, *path):
        for name in path:
            node = node and hive.node_get_child(node, name)
        return node

    def address(text):
        text = text.upper()
        return ":".join(text[i:i + 2] for i in range(0, 12, 2)) if re.fullmatch("[0-9A-F]{12}", text) else None

    root = hive.root()
    select = child(root, "Select")
    current = hive.value_dword(hive.node_get_value(select, "Current")) if select else 1
    top = child(root, f"ControlSet{current:03d}", "Services", "BTHPORT", "Parameters", "Keys")
    found = {}
    for adapter in hive.node_children(top) if top else []:
        name = address(hive.node_name(adapter))
        if not name:
            continue
        found[name] = {}
        for value in hive.node_values(adapter):
            device, (_kind, data) = address(hive.value_key(value)), hive.value_value(value)
            if device and len(data) == 16:
                found[name][device] = data.hex().upper()
    return found


def with_key(text, key):
    """BlueZ's info file with this link key, or None when it has no classic pairing to replace."""
    section = re.search(r"(?ms)^\[LinkKey\]\n.*?(?=^\[|\Z)", text)
    if not section or not re.search(r"(?m)^Key=", section[0]):
        return None
    changed = re.sub(r"(?m)^Key=.*$", f"Key={key}", section[0])
    return text[:section.start()] + changed + text[section.end():]


def plan(keys, bluez=BLUEZ):
    """(files to change: {path: new text}, lines to tell)"""
    changes, said = {}, []
    for adapter, devices in keys.items():
        if not (bluez / adapter).is_dir():
            continue
        for device, key in devices.items():
            info = bluez / adapter / device / "info"
            old = info.read_text() if info.exists() else ""
            name = re.search(r"(?m)^Name=(.*)$", old)
            name = name[1] if name else device
            new = with_key(old, key)
            if new is None:
                said.append(f"- {name}: paired in Windows only. Pair it in Linux, then again in Windows, and run this again")
            elif new == old:
                said.append(f"✓ {name}: the same key already")
            else:
                changes[info] = new
                said.append(f"✓ {name}: takes the key from Windows")
    return changes, said


def fingerprints(keys):
    return {f"{adapter}/{device}": hashlib.sha256(key.encode()).hexdigest()
            for adapter, devices in keys.items() for device, key in devices.items()}


def load_seen(path=SEEN):
    try:
        seen = json.loads(path.read_text())
        return seen if isinstance(seen, dict) else {}
    except (OSError, ValueError):
        return {}


def save_seen(keys, path=SEEN):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({**load_seen(path), **fingerprints(keys)}, indent=1))
    path.chmod(0o600)


def news(keys, seen, working=()):
    """The keys Windows made since last time; not those of devices connected right now: they work."""
    marks = fingerprints(keys)
    return {adapter: {device: key for device, key in devices.items()
                      if device not in working and seen.get(f"{adapter}/{device}") != marks[f"{adapter}/{device}"]}
            for adapter, devices in keys.items()}


def connected():
    out = subprocess.run(["bluetoothctl", "devices", "Connected"], capture_output=True, text=True, check=False, timeout=10)
    return set(re.findall(r"(?m)^Device (\S+)", out.stdout.upper().replace("DEVICE", "Device")))


def write(changes, backups=BACKUPS):
    """Replace the files, keeping the old ones where only root can read them."""
    kept = backups / datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    for path, text in changes.items():
        old = kept / path.parent.parent.name / path.parent.name
        old.mkdir(parents=True, mode=0o700)
        shutil.copy2(path, old / "info")
        new = path.with_name("info.new")
        with open(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as out:
            out.write(text)
        os.replace(new, path)
    os.chmod(backups, 0o700)
    return kept


def find_hive(folder):
    """Windows/System32/config/SYSTEM in any capitals."""
    here = Path(folder)
    for name in ("windows", "system32", "config", "system"):
        here = next((p for p in here.iterdir() if p.name.lower() == name), None) if here.is_dir() else None
        if here is None:
            return None
    return here


@contextlib.contextmanager
def opened(part):
    """The partition's folder; mounted read-only for the moment when it isn't open yet."""
    mounted = [m for m in part.get("mountpoints") or [] if m]
    if mounted:
        yield mounted[0]
        return
    with tempfile.TemporaryDirectory(prefix="phonelink-windows-") as folder:
        done = subprocess.run(["mount", "-o", "ro", part["path"], folder], capture_output=True, text=True)
        if done.returncode:
            print(f"Couldn't open {part['path']}: {done.stderr.strip()}")
            yield None
            return
        try:
            yield folder
        finally:
            subprocess.run(["umount", folder], check=False)


def read_windows():
    out = subprocess.run(["lsblk", "-J", "-p", "-o", "PATH,FSTYPE,MOUNTPOINTS"], capture_output=True, text=True, check=True)

    def flat(items):
        for item in items:
            yield item
            yield from flat(item.get("children", []))

    parts = list(flat(json.loads(out.stdout)["blockdevices"]))
    keys = {}
    for part in parts:
        if part.get("fstype") != "ntfs":
            continue
        with opened(part) as folder, tempfile.TemporaryDirectory() as private:
            hive = folder and find_hive(folder)
            if hive:
                copy = shutil.copy(hive, private)     # only root can read this folder
                for adapter, devices in windows_keys(copy).items():
                    keys.setdefault(adapter, {}).update(devices)
    if not keys and any(p.get("fstype") == "BitLocker" for p in parts):
        sys.exit("Windows is encrypted with BitLocker: unlock that drive in the file manager first, then run this again.")
    return keys


def main():
    ask = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ask.add_argument("--check", action="store_true", help="only show what would change")
    ask.add_argument("--auto", action="store_true", help="only keys that are new in Windows since the last time")
    args = ask.parse_args()
    if os.geteuid():
        sys.exit(f"Run it with sudo:  sudo python3 {sys.argv[0]}")
    try:
        import hivex  # noqa: F401
    except ImportError:
        sys.exit("Needed first:  sudo apt install python3-hivex")
    keys = read_windows()
    if not keys and args.auto:
        print("Windows has no Bluetooth pairings yet.")
        return
    if not keys:
        sys.exit("Found no Bluetooth pairings of a Windows on this computer.")
    all_keys = keys
    if args.auto:
        keys = news(keys, load_seen(), connected())
    changes, said = plan(keys)
    print("\n".join(said) or "Nothing new from Windows.")
    if args.check:
        return
    if not changes:
        save_seen(all_keys)
        return
    subprocess.run(["systemctl", "stop", "bluetooth"], check=True)     # it would write its own copy back
    try:
        kept = write(changes)
        save_seen(all_keys)
    finally:
        subprocess.run(["systemctl", "start", "bluetooth"], check=False)
    print(f"Done. The old keys are in {kept}")


if __name__ == "__main__":
    main()
