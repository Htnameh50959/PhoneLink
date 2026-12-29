"""Background synchronisation run by the receiver (Phase 9).

* **Photo backup**: new phone photos (and optionally videos) are copied into a
  folder per phone and album, incrementally, with a ledger that skips anything
  already copied and detects duplicates by name and size.
* **Reminders** for events in the PC calendar.

GTK-free; the phone side is reached through :class:`phone_client.PhoneClient`.
Status for the UI goes to ``sync-status.json``.
"""

import datetime
import json
import os
import sqlite3
import subprocess
import threading
import time

import phone_client

DATA_DIR = os.path.expanduser("~/.local/share/phone-notify")
STATUS_PATH = os.path.join(DATA_DIR, "sync-status.json")
BACKUP_DB = os.path.join(DATA_DIR, "backup.sqlite3")

SYNC_SCHEMA = """
CREATE TABLE IF NOT EXISTS note_tombstones (
    uuid TEXT PRIMARY KEY,
    base INTEGER NOT NULL DEFAULT 0,
    deleted_at TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS notes_new_uuid AFTER INSERT ON notes WHEN NEW.uuid IS NULL
BEGIN
    UPDATE notes SET uuid = lower(hex(randomblob(4)) || '-' || hex(randomblob(2)) || '-' ||
        hex(randomblob(2)) || '-' || hex(randomblob(2)) || '-' || hex(randomblob(6)))
    WHERE id = NEW.id;
END;
-- An edit from the UI (which never touches "dirty") marks the note for upload.
-- The sync engine writes dirty = 2 in the same statement, so its writes don't count.
CREATE TRIGGER IF NOT EXISTS notes_mark_dirty
AFTER UPDATE OF title, body, category, favorite ON notes WHEN NEW.dirty = OLD.dirty
BEGIN
    UPDATE notes SET dirty = 1 WHERE id = NEW.id;
END;
-- A note deleted in the UI leaves a tombstone so the deletion reaches the phone.
-- The engine sets dirty = 3 before deleting what the phone deleted.
CREATE TRIGGER IF NOT EXISTS notes_tombstone AFTER DELETE ON notes
WHEN OLD.uuid IS NOT NULL AND OLD.dirty != 3
BEGIN
    INSERT OR REPLACE INTO note_tombstones(uuid, base, deleted_at)
    VALUES (OLD.uuid, OLD.base, datetime('now', 'localtime'));
END;
"""


def ensure_schema(database):
    """Add the sync columns, triggers and tombstones to the workspace database."""
    columns = {row[1] for row in database.execute("PRAGMA table_info(notes)")}
    if not columns:
        return False
    for name, ddl in (("uuid", "TEXT"), ("base", "INTEGER NOT NULL DEFAULT 0"),
                      ("dirty", "INTEGER NOT NULL DEFAULT 1")):
        if name not in columns:
            database.execute(f"ALTER TABLE notes ADD COLUMN {name} {ddl}")
    event_columns = {row[1] for row in database.execute("PRAGMA table_info(calendar_events)")}
    if event_columns:
        for name, ddl in (("reminder", "INTEGER NOT NULL DEFAULT -1"),
                          ("reminded", "INTEGER NOT NULL DEFAULT 0")):
            if name not in event_columns:
                database.execute(f"ALTER TABLE calendar_events ADD COLUMN {name} {ddl}")
    database.executescript(SYNC_SCHEMA)
    database.execute(
        "UPDATE notes SET uuid = lower(hex(randomblob(16))) WHERE uuid IS NULL")
    database.commit()
    return True


def to_ms(iso):
    try:
        return int(datetime.datetime.fromisoformat(str(iso)).timestamp() * 1000)
    except (TypeError, ValueError):
        return int(time.time() * 1000)


def from_ms(ms):
    try:
        return datetime.datetime.fromtimestamp(int(ms) / 1000).isoformat(timespec="seconds")
    except (TypeError, ValueError, OSError):
        return datetime.datetime.now().isoformat(timespec="seconds")


# ------------------------------------------------------------ photo backup
BACKUP_SCHEMA = """
CREATE TABLE IF NOT EXISTS backed_up (
    phone TEXT NOT NULL,
    media_key TEXT NOT NULL,
    name TEXT NOT NULL,
    album TEXT NOT NULL DEFAULT '',
    size INTEGER NOT NULL,
    modified INTEGER NOT NULL DEFAULT 0,
    path TEXT NOT NULL,
    duplicate_of TEXT,
    at TEXT NOT NULL,
    PRIMARY KEY (phone, media_key)
);
CREATE TABLE IF NOT EXISTS backup_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    phone TEXT NOT NULL,
    started TEXT NOT NULL,
    finished TEXT,
    copied INTEGER NOT NULL DEFAULT 0,
    duplicates INTEGER NOT NULL DEFAULT 0,
    failed INTEGER NOT NULL DEFAULT 0,
    bytes INTEGER NOT NULL DEFAULT 0,
    error TEXT
);
"""


def safe_part(text, fallback):
    clean = "".join(ch if ch.isalnum() or ch in " ._-()" else "_" for ch in str(text or ""))
    return clean.strip(" .") or fallback


def backup_photos(client, phone_name, folder, include_videos=False, db_path=BACKUP_DB,
                  interrupt=None, limit=None):
    """Copy phone media not yet backed up. Returns the run's counters."""
    folder = os.path.expanduser(folder)
    os.makedirs(folder, exist_ok=True)
    database = sqlite3.connect(db_path, timeout=10)
    database.row_factory = sqlite3.Row
    database.executescript(BACKUP_SCHEMA)
    started = datetime.datetime.now().isoformat(timespec="seconds")
    run = database.execute("INSERT INTO backup_runs(phone, started) VALUES (?, ?)",
                           (phone_name, started)).lastrowid
    database.commit()
    counts = {"copied": 0, "duplicates": 0, "failed": 0, "bytes": 0, "error": None}
    try:
        kinds = ["image"] + (["video"] if include_videos else [])
        for kind in kinds:
            offset = 0
            while True:
                page = client.media_list(kind, offset=offset, limit=200)
                items = page.get("items") or []
                if not items:
                    break
                offset += len(items)
                for item in items:
                    if interrupt and interrupt():
                        raise phone_client.Interrupted()
                    if limit is not None and counts["copied"] >= limit:
                        raise phone_client.Interrupted()
                    key = f"{kind}:{item['id']}"
                    if database.execute("SELECT 1 FROM backed_up WHERE phone = ? AND media_key = ?",
                                        (phone_name, key)).fetchone():
                        continue
                    name = safe_part(item.get("name"), f"{key}.bin")
                    album = safe_part(item.get("album"), "Camera")
                    twin = database.execute(
                        "SELECT path FROM backed_up WHERE phone = ? AND name = ? AND size = ?",
                        (phone_name, name, int(item.get("size") or 0))).fetchone()
                    target_dir = os.path.join(folder, safe_part(phone_name, "Phone"), album)
                    target = os.path.join(target_dir, name)
                    if twin is not None or (os.path.exists(target)
                                            and os.path.getsize(target) == int(item.get("size") or -1)):
                        database.execute(
                            "INSERT INTO backed_up(phone, media_key, name, album, size, modified, path,"
                            " duplicate_of, at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                            (phone_name, key, name, album, int(item.get("size") or 0),
                             int(item.get("modified") or 0), twin["path"] if twin else target,
                             twin["path"] if twin else target,
                             datetime.datetime.now().isoformat(timespec="seconds")))
                        counts["duplicates"] += 1
                        database.commit()
                        continue
                    os.makedirs(target_dir, exist_ok=True)
                    target = phone_client.unique_path(target)
                    try:
                        size = client.download("media/file", {"kind": kind, "id": item["id"]},
                                               target, interrupt=interrupt)
                    except phone_client.PhoneError as error:
                        counts["failed"] += 1
                        counts["error"] = str(error)
                        continue
                    if item.get("size") and size != int(item["size"]):
                        counts["failed"] += 1
                        counts["error"] = f"{name}: size differs from the phone's"
                        continue
                    if item.get("taken"):
                        try:
                            os.utime(target, (int(item["taken"]), int(item["taken"])))
                        except (OSError, ValueError):
                            pass
                    database.execute(
                        "INSERT INTO backed_up(phone, media_key, name, album, size, modified, path, at)"
                        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                        (phone_name, key, name, album, size, int(item.get("modified") or 0), target,
                         datetime.datetime.now().isoformat(timespec="seconds")))
                    database.commit()
                    counts["copied"] += 1
                    counts["bytes"] += size
    except phone_client.Interrupted:
        counts["error"] = counts["error"] or "stopped"
    except phone_client.PhoneError as error:
        counts["error"] = str(error)
    finally:
        database.execute(
            "UPDATE backup_runs SET finished = ?, copied = ?, duplicates = ?, failed = ?, bytes = ?,"
            " error = ? WHERE id = ?",
            (datetime.datetime.now().isoformat(timespec="seconds"), counts["copied"],
             counts["duplicates"], counts["failed"], counts["bytes"], counts["error"], run))
        database.commit()
        database.close()
    return counts


def backup_summary(db_path=BACKUP_DB, folder=None):
    """What the Gallery page shows: totals, last runs, and the folder's size."""
    summary = {"items": 0, "bytes": 0, "runs": [], "folder_bytes": 0}
    try:
        database = sqlite3.connect(db_path, timeout=5)
        database.row_factory = sqlite3.Row
        database.executescript(BACKUP_SCHEMA)
        row = database.execute("SELECT COUNT(*) AS n, COALESCE(SUM(size), 0) AS b FROM backed_up "
                               "WHERE duplicate_of IS NULL").fetchone()
        summary["items"], summary["bytes"] = row["n"], row["b"]
        summary["runs"] = [dict(r) for r in database.execute(
            "SELECT * FROM backup_runs ORDER BY id DESC LIMIT 10")]
        database.close()
    except sqlite3.Error:
        pass
    if folder:
        for dirpath, _dirs, files in os.walk(os.path.expanduser(folder)):
            for name in files:
                try:
                    summary["folder_bytes"] += os.path.getsize(os.path.join(dirpath, name))
                except OSError:
                    pass
    return summary


# --------------------------------------------------------------- reminders
def due_reminders(db_path, now=None):
    """Local calendar events whose reminder time has come (marks them reminded)."""
    now = now or datetime.datetime.now()
    database = sqlite3.connect(db_path, timeout=10)
    database.row_factory = sqlite3.Row
    due = []
    try:
        if not ensure_schema(database):
            return []
        for event in database.execute(
                "SELECT id, title, starts_at, location, reminder FROM calendar_events "
                "WHERE reminder >= 0 AND reminded = 0"):
            try:
                starts = datetime.datetime.strptime(event["starts_at"], "%Y-%m-%d %H:%M")
            except (TypeError, ValueError):
                continue
            if starts - datetime.timedelta(minutes=event["reminder"]) <= now < starts + \
                    datetime.timedelta(minutes=30):
                due.append(dict(event))
        for event in due:
            database.execute("UPDATE calendar_events SET reminded = 1 WHERE id = ?", (event["id"],))
        database.commit()
    finally:
        database.close()
    return due


# ------------------------------------------------------------------ status
def write_status(update, path=STATUS_PATH):
    try:
        with open(path, encoding="utf-8") as handle:
            status = json.load(handle)
    except (OSError, ValueError):
        status = {}
    for key, value in update.items():
        status[key] = {**(status.get(key) or {}), **value}
    os.makedirs(os.path.dirname(path), exist_ok=True)
    temporary = path + ".tmp"
    with open(temporary, "w", encoding="utf-8") as handle:
        json.dump(status, handle, indent=1)
    os.replace(temporary, path)
    return status


def read_status(path=STATUS_PATH):
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return {}


class SyncWorker:
    """The receiver's background loop: photo backup every 30 minutes,
    reminders every minute, and on demand (``sync_now``)."""

    PHOTOS_EVERY = 1800

    def __init__(self, bridge, log, db_path, load_settings):
        self.bridge = bridge
        self.log = log
        self.db_path = db_path
        self.load_settings = load_settings
        self.wake = threading.Event()
        self.wanted = set()
        self.last = {}
        self.busy = set()
        threading.Thread(target=self._loop, name="sync", daemon=True).start()

    def request(self, what):
        self.wanted.add(what)
        self.wake.set()

    def _phones(self):
        with self.bridge.lock:
            return [(d["id"], d.get("model") or d.get("alias") or "Phone") for d in self.bridge.phone_devices.values()]

    def _loop(self):
        while True:
            self.wake.wait(30)
            self.wake.clear()
            try:
                self._round()
            except Exception as error:  # noqa: BLE001 - the loop must survive anything
                self.log(f"Sync: {error}")

    def _due(self, what, every):
        forced = what in self.wanted
        self.wanted.discard(what)
        return forced or time.time() - self.last.get(what, 0) >= every

    def _round(self):
        settings = self.load_settings()
        for event in due_reminders(self.db_path):
            if settings.get("calendar_reminders", True):
                where = f" · {event['location']}" if event.get("location") else ""
                subprocess.run(["notify-send", "--app-name", "PhoneLink Calendar",
                                "--icon", "x-office-calendar", event["title"],
                                f"{event['starts_at']}{where}"], check=False, timeout=5)
        phones = self._phones()
        if not phones:
            return
        backup = settings.get("photo_backup") or {}
        if (backup.get("enabled") or "photos" in self.wanted) and self._due("photos", self.PHOTOS_EVERY):
            self.last["photos"] = time.time()
            for phone_id, name in phones:
                threading.Thread(target=self._photos, args=(phone_id, name, backup),
                                 daemon=True).start()

    def _client(self, phone_id):
        return phone_client.PhoneClient(phone_id, control=self._control)

    def _control(self, request, timeout=60):
        try:
            return {"ok": True, **self.bridge.phone_api(request.get("phone"),
                                                        bool(request.get("refresh")))}
        except (RuntimeError, OSError) as error:
            return {"ok": False, "error": str(error)}

    def _photos(self, phone_id, name, backup):
        key = f"photos:{phone_id}"
        if key in self.busy:
            return
        self.busy.add(key)
        stamp = datetime.datetime.now().isoformat(timespec="seconds")
        write_status({"photos": {"running": True, "phone": name, "started": stamp}})
        try:
            counts = backup_photos(self._client(phone_id), name,
                                   backup.get("folder") or "~/Pictures/PhoneLink Backup",
                                   bool(backup.get("videos")))
            write_status({"photos": {"running": False, "at": stamp, **counts}})
            if counts["copied"]:
                self.log(f"Photo backup from {name}: {counts['copied']} new")
        finally:
            self.busy.discard(key)
