"""Photo backup and reminders against the protocol-faithful fake phone."""

import datetime
import sqlite3

import pytest

import phone_client as pc
import sync_engine as se
from fake_phone import FakePhone

NOTES_DDL = """
CREATE TABLE notes (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL,
  body TEXT NOT NULL DEFAULT '', category TEXT NOT NULL DEFAULT 'General',
  favorite INTEGER NOT NULL DEFAULT 0, updated_at TEXT NOT NULL);
CREATE TABLE note_versions (id INTEGER PRIMARY KEY AUTOINCREMENT, note_id INTEGER NOT NULL,
  title TEXT NOT NULL, body TEXT NOT NULL, saved_at TEXT NOT NULL);
CREATE TABLE calendar_events (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL,
  starts_at TEXT NOT NULL, ends_at TEXT, location TEXT NOT NULL DEFAULT '',
  notes TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL);
"""


@pytest.fixture
def env(tmp_path):
    db = tmp_path / "w.sqlite3"
    con = sqlite3.connect(db)
    con.executescript(NOTES_DDL)
    con.commit()
    con.close()
    (tmp_path / "phone").mkdir()
    fake = FakePhone(str(tmp_path / "phone"))
    client = pc.PhoneClient(endpoint=fake.endpoint, control=lambda *_a, **_k: {"ok": False})
    yield db, fake, client
    fake.close()


def ui(db):
    """The workspace database as the UI opens it: plain SQL."""
    con = sqlite3.connect(db)
    con.row_factory = sqlite3.Row
    return con


def now():
    return datetime.datetime.now().isoformat(timespec="seconds")


def test_photo_backup_is_incremental_and_skips_duplicates(env, tmp_path):
    _db, fake, client = env
    for index in range(3):
        fake.media.append({"id": index, "kind": "image", "name": f"IMG_{index}.jpg",
                           "album": "Camera", "size": 1000 + index, "taken": 1_700_000_000,
                           "modified": 1_700_000_000, "data": bytes([index]) * (1000 + index)})
    fake.media.append({"id": 9, "kind": "image", "name": "IMG_0.jpg", "album": "Camera",
                       "size": 1000, "taken": 1, "modified": 1, "data": b"\0" * 1000})  # same file again
    folder = tmp_path / "backup"
    ledger = str(tmp_path / "backup.sqlite3")
    first = se.backup_photos(client, "vivo", str(folder), db_path=ledger)
    assert first["copied"] == 3 and first["duplicates"] == 1 and first["failed"] == 0
    assert (folder / "vivo" / "Camera" / "IMG_2.jpg").stat().st_size == 1002
    fake.media.append({"id": 4, "kind": "image", "name": "IMG_4.jpg", "album": "Screenshots",
                       "size": 10, "taken": 1, "modified": 1, "data": b"s" * 10})
    second = se.backup_photos(client, "vivo", str(folder), db_path=ledger)
    assert second["copied"] == 1 and second["duplicates"] == 0
    summary = se.backup_summary(ledger, str(folder))
    assert summary["items"] == 4 and len(summary["runs"]) == 2
    assert summary["folder_bytes"] == 1000 + 1001 + 1002 + 10


def test_reminders_fire_once(env):
    db, _fake, _client = env
    con = ui(db)
    se.ensure_schema(con)
    soon = (datetime.datetime.now() + datetime.timedelta(minutes=5)).strftime("%Y-%m-%d %H:%M")
    later = (datetime.datetime.now() + datetime.timedelta(hours=5)).strftime("%Y-%m-%d %H:%M")
    con.execute("INSERT INTO calendar_events(title, starts_at, created_at, reminder) "
                "VALUES ('Standup', ?, ?, 10)", (soon, now()))
    con.execute("INSERT INTO calendar_events(title, starts_at, created_at, reminder) "
                "VALUES ('Dinner', ?, ?, 10)", (later, now()))
    con.commit()
    assert [e["title"] for e in se.due_reminders(db)] == ["Standup"]
    assert se.due_reminders(db) == []
