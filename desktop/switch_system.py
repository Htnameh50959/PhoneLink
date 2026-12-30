#!/usr/bin/env python3
"""Two systems on one computer: restart in Windows, from the phone.

The computer's firmware keeps a list of what it can start. Its "BootNext" says what to start
once, the next time only; the usual order stays. Setting it needs root, so that one step is a
systemd unit (install-dualboot.sh, or the .deb) that a polkit rule lets the person at this
computer start. It takes no name from anyone: it looks for Windows itself.

  python3 switch_system.py            what is there
  switch_system.py --set | --cancel   (root) start Windows next time | don't
"""
import os
import re
import shutil
import subprocess
import sys

UNIT = "phonelink-switch@{}.service"
UNIT_PLACES = ("/etc/systemd/system", "/usr/lib/systemd/system", "/lib/systemd/system")
_known = None


def windows_entry(text):
    """The number of Windows' entry in what efibootmgr prints, like "0003", or None."""
    for line in text.splitlines():
        entry = re.match(r"Boot([0-9A-Fa-f]{4})(\*?)\s+(.*)", line)
        if entry and entry[2] and (re.search(r"\\EFI\\Microsoft\\Boot\\bootmgfw\.efi", entry[3], re.I)
                                   or entry[3].startswith("Windows Boot Manager")):
            return entry[1].upper()
    return None


def _tool():
    return shutil.which("efibootmgr", path="/usr/sbin:/usr/bin:/sbin:/bin")


def _efibootmgr(*args):
    tool = _tool()
    if not tool or not os.path.isdir("/sys/firmware/efi"):
        return None
    try:
        done = subprocess.run([tool, *args], capture_output=True, text=True, timeout=10, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout if done.returncode == 0 else None


def allowed():
    """Is the root part here, and what it needs?"""
    return bool(_tool()) and any(os.path.exists(os.path.join(place, UNIT.format(""))) for place in UNIT_PLACES)


def other():
    """For the phone: {"to": "Windows", "ready": bool}, or None on a computer without Windows."""
    global _known
    if _known is None and _tool():      # the list changes only when a system is installed
        _known = bool(windows_entry(_efibootmgr() or ""))
    return {"to": "Windows", "ready": allowed()} if _known else None


def choose(cancel=False):
    """Ask the root part to do it. RuntimeError with the reason when it doesn't."""
    if not allowed():
        raise RuntimeError("it isn't set up on the computer yet. Install PhoneLink's newest .deb package there, "
                           "or run sudo desktop/install-dualboot.sh")
    done = subprocess.run(["systemctl", "--no-ask-password", "start", UNIT.format("cancel" if cancel else "set")],
                          capture_output=True, text=True, timeout=30, check=False)
    if done.returncode != 0:
        raise RuntimeError((done.stderr.strip().splitlines() or ["the computer refused"])[0][:200])


def main(args):
    if args == ["--cancel"]:
        return 0 if "BootNext" not in (_efibootmgr() or "") or _efibootmgr("--delete-bootnext") is not None else 1
    entry = windows_entry(_efibootmgr() or "")
    if entry is None:
        print("The firmware's list has no Windows", file=sys.stderr)
        return 1
    if args == ["--set"]:
        if _efibootmgr("--bootnext", entry) is None:
            print("The firmware didn't accept it", file=sys.stderr)
            return 1
        return 0
    if args:
        print(__doc__, file=sys.stderr)
        return 2
    print(f"Windows is entry {entry}. " + ("The phone can restart in it." if allowed() else "Set it up: sudo install-dualboot.sh"))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
