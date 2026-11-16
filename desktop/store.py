"""Small on-disk helpers shared by the receiver.

Kept free of dbus/GI imports so the logic can be unit-tested without a session
bus or a Bluetooth adapter.
"""

import json
import os


def load_trusted(path):
    """Trusted phone addresses -> {name, added}. Empty when nothing is pinned."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    phones = data.get("phones")
    return phones if isinstance(phones, dict) else {}


def save_trusted(path, phones):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"phones": phones}, f, indent=2, sort_keys=True)
    os.replace(tmp, path)


def is_trusted(path, address):
    if not address:
        return False
    return address.upper() in {a.upper() for a in load_trusted(path)}


def rotate_log(path, max_bytes, backups):
    """Rotate `path` when it exceeds max_bytes. Returns True when it rotated."""
    try:
        if os.path.getsize(path) < max_bytes:
            return False
    except OSError:
        return False
    # Drop the oldest copy first, then shift the rest up.
    oldest = f"{path}.{backups}"
    if backups > 0 and os.path.exists(oldest):
        os.remove(oldest)
    for i in range(backups - 1, 0, -1):
        src = f"{path}.{i}"
        if os.path.exists(src):
            os.replace(src, f"{path}.{i + 1}")
    os.replace(path, path + ".1")
    return True
