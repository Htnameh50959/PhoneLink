#!/usr/bin/python3 -I
"""
pam_exec helper for /etc/pam.d/gdm-password (PhoneLink login unlock):

    auth sufficient pam_exec.so quiet /usr/local/lib/phonelink-login/pam-check

Exits 0 only when the phone approved a login for PAM_USER in the last minute
(phonelink_login.py wrote /run/phonelink-login/approval.json). The approval is
used once, and deleted either way. It never waits, so the password box shows
as usual whenever there's no approval. Any failure falls through to the
password ("sufficient"). Self-contained, root-owned: no project imports.
"""
import json
import os
import stat
import sys
import time

RUN_DIR = "/run/phonelink-login"


def check(env, run_dir=RUN_DIR, now=None, require_root=True):
    if env.get("PAM_TYPE") != "auth":
        return False
    user = env.get("PAM_USER") or ""
    if not user or user == "root":
        return False
    path = os.path.join(run_dir, "approval.json")
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError:
        return False
    try:
        info = os.fstat(fd)
        with os.fdopen(fd, encoding="utf-8") as f:
            fd = None
            raw = f.read(4096)
    finally:
        if fd is not None:
            os.close(fd)
        try:
            os.unlink(path)       # single use, whatever happens next
        except OSError:
            pass
    if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077:
        return False
    if require_root and info.st_uid != 0:
        return False
    try:
        data = json.loads(raw)
        return (isinstance(data, dict) and data.get("user") == user
                and float(data.get("expires", 0)) > (now or time.time()))
    except (ValueError, TypeError):
        return False


if __name__ == "__main__":
    try:
        sys.exit(0 if check(os.environ) else 1)
    except Exception:  # noqa: BLE001 - never break login: fall through to the password
        sys.exit(1)
