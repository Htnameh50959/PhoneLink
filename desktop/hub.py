"""Read-only view over the PhoneLink receiver and its local state.

The desktop UI never talks to Bluetooth itself: it asks the running receiver
over its control socket and reads the files the receiver already writes. Keeping
that in one place means every page shows the same real values, and anything the
receiver cannot report is reported as unknown instead of being invented.

Deliberately free of GTK imports so it can be unit-tested without a display.
"""

import datetime
import json
import os
import shutil
import socket
import subprocess
import time

import session as sessions

DATA_DIR = os.path.expanduser("~/.local/share/phone-notify")
LOG_PATH = os.path.join(DATA_DIR, "notifications.jsonl")
STATE_PATH = os.path.join(DATA_DIR, "state.json")
TRUST_PATH = os.path.join(DATA_DIR, "trusted.json")
HISTORY_PATH = os.path.join(DATA_DIR, "session-history.json")
NAMES_PATH = os.path.join(DATA_DIR, "device-names.json")
WORKSPACE_DB = os.path.join(DATA_DIR, "workspaces.sqlite3")
CONFIG_DIR = os.path.expanduser("~/.config/phone-notify")
SETTINGS_PATH = os.path.join(CONFIG_DIR, "settings.json")
RECEIVED_DIR = os.path.expanduser("~/Downloads/Phone")


def socket_path():
    run_dir = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    return os.path.join(run_dir, "phone-notify.sock")


def control(payload, timeout=3):
    """One request to the receiver. Always returns a dict with an ``ok`` flag."""
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
            connection.settimeout(timeout)
            connection.connect(socket_path())
            connection.sendall((json.dumps(payload) + "\n").encode())
            raw = connection.makefile("rb").readline()
            data = json.loads(raw or b"{}")
            return data if isinstance(data, dict) else {"ok": False, "error": "Bad reply"}
    except (OSError, ValueError):
        return {"ok": False, "error": "The PhoneLink receiver is not running"}


def receiver_active():
    try:
        result = subprocess.run(
            ["systemctl", "--user", "is-active", "phone-notify.service"],
            capture_output=True, text=True, timeout=5,
        )
        return result.stdout.strip() == "active"
    except (OSError, subprocess.TimeoutExpired):
        return False


def status(timeout=0.8):
    """Live receiver status: phones, transfer progress, phone battery/signal.

    The short default timeout keeps a hung receiver from stalling the UI thread.
    """
    data = control({"cmd": "status"}, timeout=timeout)
    if not data.get("ok"):
        return {"ok": False, "error": data.get("error"), "phones": [], "progress": None}
    data.setdefault("phones", [])
    return data


def read_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return default if default is not None else {}


def phones(data=None):
    """Connected phones with their reported status, newest receiver view."""
    data = data if data is not None else status()
    result = []
    for phone in data.get("phones") or []:
        if not isinstance(phone, dict):
            continue
        session_info = phone.get("session") if isinstance(phone.get("session"), dict) else {}
        result.append({
            "id": str(phone.get("id") or ""),
            "name": phone.get("name") or phone.get("id") or "Phone",
            "status": phone.get("status") or {},
            "route": phone.get("route") or "bluetooth",
            "session": session_info,
            "address": phone.get("address") or session_info.get("address"),
            "app": session_info.get("app"),
            "capabilities": phone.get("capabilities") or session_info.get("capabilities") or [],
            "link": phone.get("link") if isinstance(phone.get("link"), dict) else {},
            "mirror": phone.get("mirror") if isinstance(phone.get("mirror"), dict) else None,
            "camera": phone.get("camera") if isinstance(phone.get("camera"), dict) else None,
        })
    return result


# ------------------------------------------------------------ device roster
def display_names():
    data = read_json(NAMES_PATH, {})
    return data if isinstance(data, dict) else {}


def display_name(address, fallback=""):
    """The name the user gave a phone on this computer, else the phone's own."""
    if address:
        name = display_names().get(str(address).upper())
        if isinstance(name, str) and name.strip():
            return name.strip()
    return fallback


def set_display_name(address, name):
    """Rename a phone locally (empty name restores the phone's own name)."""
    if not address:
        raise ValueError("This phone has no Bluetooth address to remember a name by")
    names = display_names()
    clean = " ".join(str(name or "").split())[:60]
    if clean:
        names[str(address).upper()] = clean
    else:
        names.pop(str(address).upper(), None)
    os.makedirs(DATA_DIR, exist_ok=True)
    temporary = NAMES_PATH + ".tmp"
    with open(temporary, "w", encoding="utf-8") as handle:
        json.dump(names, handle, indent=2, sort_keys=True)
    os.replace(temporary, NAMES_PATH)
    return clean


def device_key(phone):
    """Stable key for a phone across reconnects: its Bluetooth address when known."""
    address = (phone or {}).get("address")
    return str(address).upper() if address else "id:" + str((phone or {}).get("id") or "")


def known_devices(data=None, trust=None):
    """Every phone this computer knows: connected ones first, then trusted
    phones that are offline right now. Nothing here is invented: offline rows
    only carry what trusted.json and the reconnect ledger recorded."""
    data = data if data is not None else status()
    trust = trust if trust is not None else trusted()
    names = display_names()
    rows, seen = [], set()
    for phone in phones(data):
        key = device_key(phone)
        seen.add(key)
        address = phone.get("address")
        rows.append({
            "key": key, "id": phone["id"], "address": address, "online": True,
            "name": names.get(str(address or "").upper()) or phone["name"],
            "phone_name": phone["name"], "phone": phone,
            "trust": trust.get(str(address or "").upper()) or {},
        })
    for address, entry in sorted(trust.items()):
        key = str(address).upper()
        if key in seen or not isinstance(entry, dict):
            continue
        rows.append({
            "key": key, "id": None, "address": key, "online": False,
            "name": names.get(key) or entry.get("name") or key,
            "phone_name": entry.get("name") or key, "phone": None, "trust": entry,
        })
    return rows


def route_text(phone):
    """How a connected phone is connected right now."""
    return {"internet": "Connected over the internet", "wifi": "Connected over Wi-Fi"}.get(
        (phone or {}).get("route"), "Connected over Bluetooth")


def route_name(phone):
    return {"internet": "Internet", "wifi": "Wi-Fi"}.get((phone or {}).get("route"), "Bluetooth")


def phone_status(phone, data=None):
    """Battery/charging/signal as reported by the phone; {} when unknown."""
    if not phone:
        return {}
    if isinstance(phone, dict):
        return phone.get("status") or {}
    data = data if data is not None else status()
    for candidate in phones(data):
        if candidate["id"] == str(phone):
            return candidate["status"]
    return {}


def battery_text(report):
    value = report.get("battery")
    if value in (None, ""):
        return "Not reported"
    try:
        percent = int(float(value))
    except (TypeError, ValueError):
        return "Not reported"
    return f"{percent}%" + (" · charging" if report.get("charging") else "")


MICROSOFT_RESERVED = "e3c9e316-0b5c-4db8-817d-f92df00215ae"     # a partition every Windows setup makes


def has_windows():
    """Is Windows installed on this computer, next to this Linux?"""
    for command, sign in ((["lsblk", "-no", "PARTTYPE"], MICROSOFT_RESERVED),
                          (["efibootmgr"], "windows boot manager")):
        try:
            out = subprocess.run(command, capture_output=True, text=True, timeout=10, check=False).stdout
        except (OSError, subprocess.SubprocessError):
            continue
        if sign in out.lower():
            return True
    return False


def dualboot_ready():
    return os.path.exists("/etc/systemd/system/phonelink-dualboot.service")


def trusted():
    """Known phone addresses -> {name, added}; written by the receiver."""
    return sessions.phones_only(_records())


def _records():
    """The phones, and the code waiting for one (under this computer's address)."""
    data = read_json(TRUST_PATH, {})
    entries = data.get("phones") if isinstance(data, dict) else None
    return entries if isinstance(entries, dict) else {}


def save_trusted(entries):
    os.makedirs(DATA_DIR, exist_ok=True)
    temporary = TRUST_PATH + ".tmp"
    with open(temporary, "w", encoding="utf-8") as handle:
        json.dump({"phones": entries}, handle, indent=2, sort_keys=True)
    os.replace(temporary, TRUST_PATH)


def trusted_entry(address):
    """One phone's pairing record ({} when it was never paired here)."""
    entry = _records().get(str(address or "").upper()) or {}
    return entry if isinstance(entry, dict) else {}


def save_trusted_entry(address, entry):
    entries = _records()
    entries[str(address).upper()] = entry
    save_trusted(entries)
    return entry


def remove_trusted(address):
    import remote_access
    remote_access.Store().forget(address=address)   # its internet key too
    entries = _records()
    removed = entries.pop(str(address or "").upper(), None)
    save_trusted(entries)
    return removed


def pairing_state(address):
    """What the pairing dialog should say about one phone right now."""
    entry = trusted_entry(address)
    if not entry:
        return {"state": "none", "entry": {}}
    problem = sessions.entry_problem(entry)
    if entry.get("pending"):
        return {"state": "expired" if problem else "pending", "entry": entry,
                "problem": problem}
    if entry.get("secret"):
        return {"state": "verified", "entry": entry, "problem": ""}
    return {"state": "address", "entry": entry, "problem": ""}


def code_state(code):
    """What became of a code shown here (session.PairingCode): like pairing_state, and
    ``address`` in it is the phone's once one used the code."""
    for address, entry in trusted().items():
        if isinstance(entry, dict) and entry.get("secret") == code.secret:
            return {"state": "verified", "entry": entry, "problem": "", "address": address}
    entry = trusted_entry(code.address)
    if not entry.get("pending") or entry.get("secret") != code.secret:
        return {"state": "none", "entry": {}}
    return pairing_state(code.address)


def session_history(limit=100, address=None):
    """Link events recorded by the receiver, newest first."""
    return sessions.ReconnectLedger(HISTORY_PATH).events(limit=limit, address=address)


def session_summary(address):
    return sessions.ReconnectLedger(HISTORY_PATH).summary(address)


def activity(limit=200):
    """Recent received notifications, newest first (reads the tail of the log)."""
    try:
        with open(LOG_PATH, "rb") as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            handle.seek(max(0, size - 2 * 1024 * 1024))
            lines = handle.read().splitlines()
    except OSError:
        return []
    items = []
    for raw in reversed(lines):
        try:
            entry = json.loads(raw)
        except ValueError:
            continue
        if isinstance(entry, dict):
            items.append(entry)
        if len(items) >= limit:
            break
    return items


def settings():
    data = read_json(SETTINGS_PATH, {})
    return data if isinstance(data, dict) else {}


def last_sync_text(items=None):
    items = activity(1) if items is None else items
    if not items:
        return "Never"
    return when(items[0].get("received"))


def when(iso):
    """Compact relative time for lists."""
    try:
        moment = datetime.datetime.fromisoformat(str(iso))
    except (TypeError, ValueError):
        return ""
    now = datetime.datetime.now()
    seconds = (now - moment).total_seconds()
    if seconds < 0:
        return moment.strftime("%H:%M")
    if seconds < 60:
        return "now"
    if seconds < 3600:
        return f"{int(seconds // 60)} min ago"
    if moment.date() == now.date():
        return moment.strftime("%H:%M")
    if (now.date() - moment.date()).days == 1:
        return "Yesterday"
    return moment.strftime("%d %b")


def human_size(size):
    try:
        size = float(size)
    except (TypeError, ValueError):
        return "—"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return "—"


MEDIA_SUFFIXES = {
    "photo": (".jpg", ".jpeg", ".png", ".webp", ".gif", ".heic", ".bmp"),
    "video": (".mp4", ".mov", ".mkv", ".webm", ".3gp", ".avi"),
    "audio": (".mp3", ".m4a", ".ogg", ".opus", ".flac", ".wav", ".aac"),
}


def media_kind(name):
    lowered = str(name).lower()
    for kind, suffixes in MEDIA_SUFFIXES.items():
        if lowered.endswith(suffixes):
            return kind
    return "document"


def clip_tool():
    """How this session can read and write the desktop clipboard."""
    # xclip first: wl-copy/wl-paste flash a window in the GNOME dock on every call.
    import desktop_session
    if desktop_session.x11_clipboard():
        return "xclip"
    return "wl" if desktop_session.wayland_clipboard() else None


def clip_write(text):
    tool = clip_tool()
    if tool is None:
        return False, "No clipboard tool: install wl-clipboard or xclip"
    command = ["wl-copy"] if tool == "wl" else ["xclip", "-selection", "clipboard"]
    try:
        subprocess.run(command, input=str(text).encode(), timeout=4, check=True)
        return True, ""
    except (OSError, subprocess.SubprocessError):
        return False, "The desktop clipboard refused the write"


def clip_read():
    tool = clip_tool()
    if tool is None:
        return "", "No clipboard tool: install wl-clipboard or xclip"
    command = ["wl-paste", "--no-newline"] if tool == "wl" else ["xclip", "-selection", "clipboard", "-o"]
    try:
        result = subprocess.run(command, capture_output=True, timeout=4)
        return result.stdout.decode("utf-8", "replace"), ""
    except (OSError, subprocess.TimeoutExpired):
        return "", "Could not read the desktop clipboard"


def paired_bluetooth_devices():
    """Phones already paired with this computer, from BlueZ."""
    if not shutil.which("bluetoothctl"):
        return [], "BlueZ is not installed"
    try:
        result = subprocess.run(
            ["bluetoothctl", "devices", "Paired"], capture_output=True, text=True, timeout=8,
        )
    except (OSError, subprocess.TimeoutExpired):
        return [], "Bluetooth did not answer in time"
    devices = []
    for line in result.stdout.splitlines():
        parts = line.split(maxsplit=2)
        if len(parts) == 3 and parts[1].count(":") == 5:
            devices.append({"address": parts[1].upper(), "name": parts[2].strip()})
    if not devices and result.returncode != 0:
        return [], "Bluetooth is off or unavailable"
    return devices, ""


def receiver_command(*args):
    """Run the receiver's command-line mode (trust management, QR tools)."""
    script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "phone_notify_receiver.py")
    try:
        return subprocess.run(
            [os.sys.executable, script, *args], capture_output=True, text=True, timeout=20,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        return subprocess.CompletedProcess(args, 1, "", str(error))


def received_files(root=None, limit=400):
    """Files the phone sent, newest first."""
    root = root or RECEIVED_DIR
    found = []
    for dirpath, _dirs, names in os.walk(root):
        for name in names:
            if name.startswith("."):
                continue
            path = os.path.join(dirpath, name)
            try:
                info = os.stat(path)
            except OSError:
                continue
            found.append({"path": path, "name": name, "size": info.st_size, "mtime": info.st_mtime})
    found.sort(key=lambda item: item["mtime"], reverse=True)
    return found[:limit]


# ------------------------------------------------------- clipboard history
CLIPBOARD_SCHEMA = """CREATE TABLE IF NOT EXISTS clipboard_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL DEFAULT 'text',
    content TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'PC',
    created_at TEXT NOT NULL,
    pinned INTEGER NOT NULL DEFAULT 0,
    expires_at REAL,
    sealed INTEGER NOT NULL DEFAULT 0
)"""
CLIPBOARD_KEEP = 500
# What the phone's "Clipboard history" page gets at most: it travels over Bluetooth.
CLIP_PAGE_ITEMS, CLIP_PAGE_TEXT, CLIP_PAGE_TOTAL = 60, 20_000, 150_000


def ensure_clipboard_schema(database):
    """The history table, with the columns added in 1.3 (the app and the receiver may both get here).

    ``sealed`` rows are encrypted (vault.py). Rows from before are encrypted here as soon
    as the desktop's key store gives the key."""
    import sqlite3

    sealed_now = False
    database.execute("PRAGMA secure_delete=ON")     # deleted text is overwritten, not just unlinked
    database.execute(CLIPBOARD_SCHEMA)
    for table, columns in (("clipboard_history", (("pinned", "INTEGER NOT NULL DEFAULT 0"), ("expires_at", "REAL"),
                                                  ("sealed", "INTEGER NOT NULL DEFAULT 0"))),
                           ("handoffs", (("sealed", "INTEGER NOT NULL DEFAULT 0"),))):
        have = {row[1] for row in database.execute(f"PRAGMA table_info({table})")}
        for name, kind in columns if have else ():
            if name not in have:
                try:
                    database.execute(f"ALTER TABLE {table} ADD COLUMN {name} {kind}")
                except sqlite3.OperationalError as error:
                    if "duplicate column" not in str(error):
                        raise
        if have and _seal_old_rows(database, table):
            sealed_now = True
    if sealed_now:      # what was deleted before still lay in the file's unused pages
        database.commit()
        try:
            database.execute("VACUUM")
        except sqlite3.OperationalError:
            pass        # the other process is using it; secure_delete covers the rest


def _seal_old_rows(database, table):
    import vault

    old = database.execute(f"SELECT id, content FROM {table} WHERE sealed=0").fetchall()
    if not old or vault.key() is None:
        return False
    for row_id, content in old:
        database.execute(f"UPDATE {table} SET content=?, sealed=1 WHERE id=? AND sealed=0",
                         (vault.seal(str(content)), row_id))
    if table == "handoffs" and database.execute(
            "SELECT 1 FROM sqlite_master WHERE name='activity'").fetchone():
        database.execute("UPDATE activity SET detail='' WHERE kind='handoff'")    # held the same text until 1.2.7
    return True


def _opened(content, sealed):
    if not sealed:
        return str(content)
    import vault
    return vault.unseal(content)


def clipboard_rows(database, limit=100):
    """The readable history: pinned first, then newest."""
    rows = []
    for row_id, kind, content, sealed, source, created, pinned, expires in database.execute(
            "SELECT id, kind, content, sealed, source, created_at, pinned, expires_at FROM clipboard_history "
            "ORDER BY pinned DESC, created_at DESC, id DESC LIMIT ?", (limit,)):
        text = _opened(content, sealed)
        if text is not None:
            rows.append({"id": row_id, "kind": kind, "content": text, "source": source,
                         "created_at": created, "pinned": bool(pinned), "expires": expires})
    return rows


def handoff_rows(database, limit=40):
    rows = []
    for row_id, kind, content, sealed, created in database.execute(
            "SELECT id, kind, content, sealed, created_at FROM handoffs ORDER BY created_at DESC, id DESC LIMIT ?",
            (limit,)):
        text = _opened(content, sealed)
        if text is not None:
            rows.append({"id": row_id, "kind": kind, "content": text, "created_at": created})
    return rows


def purge_clipboard(database, now=None):
    """Forget what has expired. Pinned items stay."""
    return database.execute("DELETE FROM clipboard_history WHERE pinned=0 AND expires_at IS NOT NULL "
                            "AND expires_at <= ?", (time.time() if now is None else now,)).rowcount


def clipboard_expiry(text, sensitive=False, minutes=None, now=None):
    """When ``text`` should leave the history, or None to keep it."""
    import clipboard_filter

    if minutes is None:
        from notification_policy import load_settings
        minutes = load_settings().get("clipboard_expire_minutes", 10)
    if not isinstance(minutes, (int, float)) or isinstance(minutes, bool) or minutes <= 0:
        return None
    if not (sensitive or clipboard_filter.short_lived(text) or clipboard_filter.sensitive_reason(text)):
        return None
    return (time.time() if now is None else now) + minutes * 60


def pin_clipboard(database, row_id, pinned):
    """Pin (and never expire) or unpin one item. An unpinned one may expire again."""
    row = database.execute("SELECT content, sealed FROM clipboard_history WHERE id=?", (row_id,)).fetchone()
    if row is None:
        return False
    database.execute("UPDATE clipboard_history SET pinned=?, expires_at=? WHERE id=?",
                     (int(bool(pinned)), None if pinned else clipboard_expiry(_opened(*row) or ""), row_id))
    database.commit()
    return True


def clipboard_page(path=None, now=None):
    """The history as the phone may see it: pinned first, then newest, without anything
    expired or that looks like a secret (entries typed in by hand are stored as they are)."""
    import sqlite3
    import clipboard_filter

    path = path or WORKSPACE_DB
    if not os.path.exists(path):
        return []
    database = sqlite3.connect(path, timeout=5)
    try:
        ensure_clipboard_schema(database)
        purge_clipboard(database, now)
        database.commit()
        rows = clipboard_rows(database, CLIP_PAGE_ITEMS * 3)
    finally:
        database.close()
    items, total = [], 0
    for row in rows:
        content, created = row["content"], row["created_at"]
        if content.startswith("Hidden: looked like") or clipboard_filter.sensitive_reason(content):
            continue
        text = content[:CLIP_PAGE_TEXT]
        if len(items) >= CLIP_PAGE_ITEMS or total + len(text) > CLIP_PAGE_TOTAL:
            break
        total += len(text)
        try:
            at = int(datetime.datetime.fromisoformat(created).timestamp())
        except (TypeError, ValueError):
            at = 0
        items.append({"id": row["id"], "text": text, "from": str(row["source"])[:80], "at": at,
                      "pinned": row["pinned"], "soon": row["expires"] is not None and not row["pinned"],
                      "cut": len(content) > len(text)})
    return items


def record_handoff(kind, content, path=None):
    """Remember something continued on the phone."""
    import sqlite3
    import clipboard_filter
    import vault

    path = path or WORKSPACE_DB
    if clipboard_filter.sensitive_reason(content) or not os.path.exists(path) or vault.key() is None:
        return
    database = sqlite3.connect(path, timeout=5)
    try:
        ensure_clipboard_schema(database)
        database.execute("INSERT INTO handoffs(kind, content, target, created_at, sealed) VALUES (?, ?, 'phone', ?, 1)",
                         (kind, vault.seal(content), datetime.datetime.now().isoformat(timespec="seconds")))
        database.commit()
    finally:
        database.close()


def record_clipboard(text, source, kind="text", path=None, sensitive=False):
    """Add a clipboard item to the shared history, encrypted (secrets are masked).
    Raises vault.NoKey when there is no key: then nothing is kept."""
    import sqlite3
    import clipboard_filter
    import vault

    text = str(text or "")
    if not text.strip():
        return None
    shown = clipboard_filter.mask(text)
    path = path or WORKSPACE_DB
    os.makedirs(os.path.dirname(path), exist_ok=True)
    database = sqlite3.connect(path, timeout=5)
    try:
        ensure_clipboard_schema(database)
        purge_clipboard(database)
        stored = vault.seal(shown)
        last = database.execute(
            "SELECT content, sealed, source FROM clipboard_history ORDER BY id DESC LIMIT 1").fetchone()
        if last and last[2] == source and _opened(last[0], last[1]) == shown:
            return None     # the same copy reported twice
        database.execute(
            "INSERT INTO clipboard_history(kind, content, source, created_at, expires_at, sealed) "
            "VALUES (?, ?, ?, ?, ?, 1)",
            (kind, stored, source,
             datetime.datetime.now().isoformat(timespec="seconds"), clipboard_expiry(text, sensitive)))
        database.execute(
            "DELETE FROM clipboard_history WHERE pinned=0 AND id NOT IN "
            "(SELECT id FROM clipboard_history WHERE pinned=0 ORDER BY id DESC LIMIT ?)", (CLIPBOARD_KEEP,))
        database.commit()
        return shown
    finally:
        database.close()
