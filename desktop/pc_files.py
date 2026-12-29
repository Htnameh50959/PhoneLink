"""
This computer's files, browsed from the phone app ("Computer files").

The mirror of File EasyShare (where the computer browses the phone). Requests
and listings go over Bluetooth, like the rest of remote control, so browsing
works with or without a shared network. File contents never go over
Bluetooth: a download is an ordinary transfer to the phone (same Wi-Fi, else
Wi-Fi Direct), and an upload is the phone's ordinary send, steered into the
folder the phone is showing.

  phone -> computer  {"type": "pc_files", "id": 7, "action": "list",
                      "path": "/home/me/Documents", "hidden": false, "offset": 0}
                     {"type": "pc_files", "id": 8, "action": "get", "paths": [...]}
                     {"type": "pc_files", "id": 9, "action": "upload", "dir": "..."}
                     {"type": "pc_files", "id": 10, "action": "mkdir", "path": dir, "name": "x"}
                     {"type": "pc_files", "id": 11, "action": "rename", "path": p, "name": "y"}
                     {"type": "pc_files", "id": 12, "action": "trash", "paths": [...]}
  computer -> phone  {"type": "pc_files_reply", "id": 7, "action": "list", "ok": true,
                      "path": ..., "parent": ..., "home": ..., "offset": 0, "total": 812,
                      "more": true, "entries": [{"n": name, "d": is_dir, "s": size, "m": mtime_s}]}
                     {"type": "pc_files_reply", "id": 8, "action": "get", "ok": false,
                      "error": "..."}

The whole computer can be browsed and downloaded from (whatever this user can
read: the "system files"), starting in $HOME. Changes (upload, new folder,
rename, Trash) are allowed only inside $HOME, and Trash goes through
`gio trash`, so nothing is deleted for good from the phone.

Work runs on a small pool, never on the Bluetooth reader, so a slow folder
(a network mount, /proc) can't hold up the touchpad sharing the link.
"""

import os
import stat
import subprocess
from concurrent.futures import ThreadPoolExecutor

PAGE = 400          # entries per listing message (≈ 30 kB of JSON)
MAX_GET = 200       # files per download request
BAD_NAME = set('/\x00')
OFF = "Computer files is turned off on this computer (PhoneLink → Remote PC)"


def files_allowed(policy):
    return bool((policy or {}).get("files", True))


def home():
    return os.path.realpath(os.path.expanduser("~"))


def _abs(path):
    """An absolute, normalised path (no symlink resolution: the user sees their own names)."""
    path = str(path or "").strip()
    if not path:
        return home()
    if not path.startswith("/"):
        path = os.path.join(home(), path)
    return os.path.normpath(path)


def inside_home(path):
    """True if ``path`` (after resolving symlinks) is $HOME or below it."""
    real, h = os.path.realpath(path), home()
    return real == h or real.startswith(h + os.sep)


def valid_name(name):
    name = str(name or "").strip()
    if not name or name in (".", "..") or len(name) > 255 or any(c in BAD_NAME for c in name):
        return None
    return name


def listing(path, hidden=False, offset=0, page=PAGE):
    """One page of a folder: folders first, then files, by name. Raises OSError."""
    path = _abs(path)
    entries = []
    with os.scandir(path) as it:
        for e in it:
            if not hidden and e.name.startswith("."):
                continue
            try:
                st = e.stat()                      # follows symlinks
                is_dir = stat.S_ISDIR(st.st_mode)
                size, mtime = (0 if is_dir else st.st_size), int(st.st_mtime)
            except OSError:                        # broken link, no permission
                try:
                    is_dir = e.is_dir(follow_symlinks=False)
                except OSError:
                    is_dir = False
                size, mtime = 0, 0
            entries.append({"n": e.name, "d": is_dir, "s": size, "m": mtime})
    entries.sort(key=lambda x: (not x["d"], x["n"].casefold(), x["n"]))
    try:
        offset = max(0, int(offset or 0))
    except (TypeError, ValueError):
        offset = 0
    chunk = entries[offset:offset + page]
    parent = os.path.dirname(path) if path != "/" else ""
    return {"path": path, "parent": parent, "home": home(), "offset": offset,
            "total": len(entries), "more": offset + len(chunk) < len(entries),
            "entries": chunk, "writable": inside_home(path) and os.access(path, os.W_OK)}


class PcFiles:
    def __init__(self, log, send, policy, send_files, expect_upload, trash=None):
        self.log = log
        self.send = send                     # send(obj, phone) over Bluetooth
        self.policy = policy                 # () -> remote policy dict
        self.send_files = send_files         # send_files(paths, phone) -> count
        self.expect_upload = expect_upload   # expect_upload(phone, folder) -> bool
        self.trash = trash or self._gio_trash
        self.pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="pc-files")

    def handle(self, msg, phone):
        self.pool.submit(self._run, msg, phone)

    def _run(self, msg, phone):
        action = str(msg.get("action") or "")
        reply = {"type": "pc_files_reply", "id": msg.get("id"), "action": action}
        try:
            if not files_allowed(self.policy()):
                raise PermissionError(OFF)
            handler = getattr(self, "_do_" + action, None)
            if handler is None:
                raise ValueError(f"Unknown request: {action}")
            reply.update(handler(msg, phone) or {})
            reply["ok"] = True
        except (OSError, ValueError, RuntimeError) as error:
            reply["ok"] = False
            reply["error"] = self._reason(error)
        self.send(reply, phone)

    @staticmethod
    def _reason(error):
        if isinstance(error, OSError) and error.errno is None and error.args \
                and not isinstance(error, (FileNotFoundError, NotADirectoryError, FileExistsError)):
            return str(error.args[0])            # our own refusal, already in words
        if isinstance(error, PermissionError):
            return "Permission denied"
        if isinstance(error, FileNotFoundError):
            return "Not found"
        if isinstance(error, NotADirectoryError):
            return "Not a folder"
        if isinstance(error, FileExistsError):
            return "Something with that name is already there"
        if isinstance(error, OSError) and error.strerror:
            return error.strerror
        return str(error) or error.__class__.__name__

    # ---------------------------------------------------------------- read --

    def _do_list(self, msg, _phone):
        return listing(msg.get("path"), bool(msg.get("hidden")), msg.get("offset"))

    def _do_get(self, msg, phone):
        paths = [_abs(p) for p in (msg.get("paths") or [])[:MAX_GET]]
        files = [p for p in paths if os.path.isfile(p) and os.access(p, os.R_OK)]
        skipped = len(paths) - len(files)
        if not files:
            raise ValueError("Pick files to download: folders can't be sent")
        count = self.send_files(files, phone)
        self.log(f"Computer files: sending {count} file(s) the phone asked for")
        return {"count": count, "skipped": skipped}

    # --------------------------------------------------------------- write --

    def _home_dir(self, path):
        path = _abs(path)
        if not inside_home(path):
            raise PermissionError("Changes are allowed only inside your home folder")
        return path

    def _home_item(self, path):
        """Something to rename or move away: the folder it is in must be inside home too.
        A link elsewhere that points into home isn't ours to change."""
        path = self._home_dir(path)
        if os.path.realpath(path) != home() and not inside_home(os.path.dirname(path)):
            raise PermissionError("Changes are allowed only inside your home folder")
        return path

    def _do_upload(self, msg, phone):
        folder = self._home_dir(msg.get("dir"))
        if not os.path.isdir(folder):
            raise NotADirectoryError(folder)
        if not os.access(folder, os.W_OK):
            raise PermissionError(folder)
        if not self.expect_upload(phone, folder):
            raise RuntimeError("This phone isn't set up for file transfer yet")
        return {"dir": folder}

    def _do_mkdir(self, msg, _phone):
        parent = self._home_dir(msg.get("path"))
        name = valid_name(msg.get("name"))
        if not name:
            raise ValueError("That isn't a valid folder name")
        os.mkdir(os.path.join(parent, name))
        return {"path": parent}

    def _do_rename(self, msg, _phone):
        path = self._home_item(msg.get("path"))
        name = valid_name(msg.get("name"))
        if not name:
            raise ValueError("That isn't a valid name")
        if os.path.realpath(path) == home():
            raise PermissionError("Your home folder can't be renamed")
        if not os.path.lexists(path):
            raise FileNotFoundError(path)
        target = os.path.join(os.path.dirname(path), name)
        if os.path.lexists(target):
            raise FileExistsError(target)
        os.rename(path, target)
        return {"path": os.path.dirname(path)}

    def _do_trash(self, msg, _phone):
        paths = [self._home_item(p) for p in (msg.get("paths") or [])[:MAX_GET]]
        if any(os.path.realpath(p) == home() for p in paths):
            raise PermissionError("Your home folder can't be moved to Trash")
        if not paths:
            raise ValueError("Nothing to move to Trash")
        self.trash(paths)
        self.log(f"Computer files: moved {len(paths)} item(s) to Trash from the phone")
        return {"count": len(paths), "path": os.path.dirname(paths[0])}

    @staticmethod
    def _gio_trash(paths):
        try:
            r = subprocess.run(["gio", "trash", "--", *paths], capture_output=True, text=True,
                               timeout=30)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise RuntimeError(f"Couldn't move to Trash: {error}") from error
        if r.returncode != 0:
            raise RuntimeError((r.stderr.strip().splitlines() or ["Couldn't move to Trash"])[-1])
